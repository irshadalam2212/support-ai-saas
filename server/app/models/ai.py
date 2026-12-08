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
USAGE_OPERATIONS = ("EMBED_DOCUMENT", "EMBED_QUERY", "GENERATE_ANSWER")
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
        UniqueConstraint("workspace_id", "id", name="uq_ai_conversations_workspace_id"),
        Index("ix_ai_conversations_workspace_creator", "workspace_id", "created_by", "updated_at"),
        {"schema": "public"},
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("public.workspaces.id", ondelete="CASCADE"), nullable=False
    )
    created_by: Mapped[UUID | None] = _profile_column()
    title: Mapped[str] = mapped_column(String(200), nullable=False)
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
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()
