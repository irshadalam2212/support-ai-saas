"""Assistant conversations, the sources behind each answer, and AI usage.

Every table belongs to one workspace. Feedback on answers comes in Phase 8.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

MESSAGE_ROLES = ("USER", "ASSISTANT")
# Who a conversation or AI call was for: the support team, or a customer on Get help.
AUDIENCES = ("STAFF", "CUSTOMER")
# EMBED_QUERY is one per question (the limits count it); EMBED_REWRITE is the extra
# search after the agent rewrites a question.
# TOOL_REQUEST is the one row per ticket-tool request (summary, suggested reply,
# classification) that the tool limits count; the other new ones are its model calls.
USAGE_OPERATIONS = (
    "EMBED_DOCUMENT", "EMBED_QUERY", "GENERATE_ANSWER", "UNDERSTAND", "REWRITE", "EMBED_REWRITE", "VERIFY",
    "TOOL_REQUEST", "SUMMARIZE", "SUGGEST_REPLY", "CLASSIFY", "EMBED_TOOL",
)
FEEDBACK_RATINGS = ("UP", "DOWN")
FEEDBACK_REASONS = ("INCORRECT", "INCOMPLETE", "NOT_RELEVANT", "OTHER")
# What kind of reply an answer is (set by the agent; older answers have none).
#   ANSWERED       an answer checked against its sources
#   CLARIFY        a question back, because the request was unclear
#   NOT_FOUND      the knowledge base does not cover it
#   UNVERIFIED     an answer was written but failed the check, so it was not shown
#   TICKET_STATUS  the status of one of the customer's own tickets
#   HANDOVER       the person asked for a human
#   CHAT           a greeting or thanks, answered without searching
REPLY_OUTCOMES = ("ANSWERED", "CLARIFY", "NOT_FOUND", "UNVERIFIED", "TICKET_STATUS", "HANDOVER", "CHAT")
MAX_QUESTION_CHARS = 2000
# Documents a question can be limited to.
MAX_SEARCH_SOURCES = 20


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _profile_column() -> Mapped[UUID | None]:
    return mapped_column(Uuid(as_uuid=True), ForeignKey("public.profiles.id", ondelete="SET NULL"))


class AIConversation(Base):
    __tablename__ = "ai_conversations"
    __table_args__ = (
        CheckConstraint("length(btrim(title)) > 0", name="ck_ai_conversations_title_nonempty"),
        CheckConstraint(_one_of("audience", AUDIENCES), name="ck_ai_conversations_audience"),
        UniqueConstraint("workspace_id", "id", name="uq_ai_conversations_workspace_id"),
        # The ticket a customer's conversation was handed over to (migration 0011).
        ForeignKeyConstraint(
            ["workspace_id", "ticket_id"],
            ["public.tickets.workspace_id", "public.tickets.id"],
            name="fk_ai_conversations_ticket",
            ondelete="SET NULL (ticket_id)",
        ),
        Index("ix_ai_conversations_workspace_creator", "workspace_id", "created_by", "updated_at"),
        {"schema": "public"},
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("public.workspaces.id", ondelete="CASCADE"), nullable=False
    )
    created_by: Mapped[UUID | None] = _profile_column()
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # A conversation is only ever shown and continued in the place it was started, so
    # someone whose role changes cannot read staff answers on Get help (migration 0011).
    audience: Mapped[str] = mapped_column(String(10), nullable=False, server_default="STAFF")
    ticket_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class AIMessage(Base):
    """A question or an answer. Never edited."""

    __tablename__ = "ai_messages"
    __table_args__ = (
        CheckConstraint(_one_of("role", MESSAGE_ROLES), name="ck_ai_messages_role"),
        CheckConstraint("length(btrim(content)) > 0 AND length(content) <= 20000", name="ck_ai_messages_content_length"),
        # Only answers say whether they were based on the knowledge base.
        CheckConstraint("(role = 'ASSISTANT') = (grounded IS NOT NULL)", name="ck_ai_messages_grounded_on_answers"),
        CheckConstraint(
            f"outcome IS NULL OR (role = 'ASSISTANT' AND {_one_of('outcome', REPLY_OUTCOMES)})",
            name="ck_ai_messages_outcome",
        ),
        CheckConstraint("steps IS NULL OR role = 'ASSISTANT'", name="ck_ai_messages_steps_on_answers"),
        ForeignKeyConstraint(
            ["workspace_id", "conversation_id"],
            ["public.ai_conversations.workspace_id", "public.ai_conversations.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("workspace_id", "id", name="uq_ai_messages_workspace_id"),
        Index("ix_ai_messages_conversation", "workspace_id", "conversation_id", "created_at"),
        {"schema": "public"},
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    conversation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    grounded: Mapped[bool | None] = mapped_column(Boolean)
    model: Mapped[str | None] = mapped_column(String(100))
    outcome: Mapped[str | None] = mapped_column(String(20))
    # How the reply was reached: intent, retries, whether it was checked. Never text.
    steps: Mapped[dict[str, Any] | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    created_at: Mapped[datetime] = _created_at()


class AIMessageSource(Base):
    """A section given to the model for an answer, kept so citations can be checked.

    The title, excerpt, and location are copies, so an old answer still shows
    what it was based on after the document is deleted.
    """

    __tablename__ = "ai_message_sources"
    __table_args__ = (
        CheckConstraint("rank >= 1", name="ck_ai_message_sources_rank"),
        CheckConstraint("similarity >= -1 AND similarity <= 1", name="ck_ai_message_sources_similarity"),
        ForeignKeyConstraint(
            ["workspace_id", "message_id"],
            ["public.ai_messages.workspace_id", "public.ai_messages.id"],
            ondelete="CASCADE",
        ),
        # Only the link is cleared when a document is deleted (PostgreSQL 15 or newer).
        ForeignKeyConstraint(
            ["workspace_id", "chunk_id"],
            ["public.document_chunks.workspace_id", "public.document_chunks.id"],
            name="fk_ai_message_sources_chunk",
            ondelete="SET NULL (chunk_id)",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["public.knowledge_sources.workspace_id", "public.knowledge_sources.id"],
            name="fk_ai_message_sources_source",
            ondelete="SET NULL (source_id)",
        ),
        UniqueConstraint("message_id", "rank", name="uq_ai_message_sources_message_rank"),
        Index("ix_ai_message_sources_message", "workspace_id", "message_id"),
        {"schema": "public"},
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    message_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    chunk_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    source_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    similarity: Mapped[float] = mapped_column(Float, nullable=False)
    # Whether the answer actually referred to this source as [rank].
    cited: Mapped[bool] = mapped_column(Boolean, nullable=False)
    document_title: Mapped[str] = mapped_column(String(200), nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    location: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False, server_default="{}"
    )


class AIUsageLog(Base):
    """One call to the AI service. No text is stored, only sizes and token counts."""

    __tablename__ = "ai_usage_logs"
    __table_args__ = (
        CheckConstraint(_one_of("operation", USAGE_OPERATIONS), name="ck_ai_usage_logs_operation"),
        CheckConstraint("item_count >= 0", name="ck_ai_usage_logs_item_count"),
        CheckConstraint(f"audience IS NULL OR {_one_of('audience', AUDIENCES)}", name="ck_ai_usage_logs_audience"),
        Index("ix_ai_usage_logs_workspace_created", "workspace_id", "created_at"),
        {"schema": "public"},
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("public.workspaces.id", ondelete="CASCADE"), nullable=False
    )
    # Null for work done by the background worker.
    user_id: Mapped[UUID | None] = _profile_column()
    operation: Mapped[str] = mapped_column(String(30), nullable=False)
    # Who the call answered; null for the background worker and calls before migration 0011.
    # Customer questions count against their own workspace limit.
    audience: Mapped[str | None] = mapped_column(String(10))
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()


class AIFeedback(Base):
    """A person's rating of one answer. One per person per answer; they can change or remove it."""

    __tablename__ = "ai_feedback"
    __table_args__ = (
        CheckConstraint(_one_of("rating", FEEDBACK_RATINGS), name="ck_ai_feedback_rating"),
        CheckConstraint(_one_of("audience", AUDIENCES), name="ck_ai_feedback_audience"),
        CheckConstraint(
            f"reason IS NULL OR (rating = 'DOWN' AND {_one_of('reason', FEEDBACK_REASONS)})", name="ck_ai_feedback_reason"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "message_id"],
            ["public.ai_messages.workspace_id", "public.ai_messages.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("workspace_id", "message_id", "user_id", name="uq_ai_feedback_message_user"),
        Index("ix_ai_feedback_workspace_created", "workspace_id", "created_at"),
        {"schema": "public"},
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("public.workspaces.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    user_id: Mapped[UUID | None] = _profile_column()
    audience: Mapped[str] = mapped_column(String(10), nullable=False)
    rating: Mapped[str] = mapped_column(String(4), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
