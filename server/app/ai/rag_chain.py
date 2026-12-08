"""Answering one message from a workspace's knowledge base, and saving the exchange.

answer_question checks the limits and counts the question (in one locked step,
see _reserve), then runs the agent (app/ai/agent.py: understand, search, answer,
check), then saves the question, the reply with its outcome and steps, every
section the reply was based on (and which it cited), and the usage of every
model call.

compose_answer is the single-step search-and-answer, without the agent, used by
the evaluation command.

No database transaction is held open while Gemini is working.
"""

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.ai.agent import NOT_FOUND, AgentTools, Audience, Call, run_agent
from app.ai.gemini import AIRejected, AIUnavailable, GeminiClient, Generation
from app.ai.prompts import (
    NOT_IN_SOURCES,
    SYSTEM_PROMPT,
    PromptSource,
    Turn,
    build_prompt,
    clean_citations,
    describe_location,
)
from app.ai.retriever import RetrievedSection, search_sections
from app.models.ai import AIConversation, AIMessage, AIMessageSource, AIUsageLog
from app.models.knowledge import KnowledgeSource

logger = logging.getLogger(__name__)

NOT_FOUND_ANSWER = NOT_FOUND["STAFF"]
EXCERPT_CHARS = 1200
QUESTIONS_PER_MINUTE = 20
# Earlier messages given to the agent, so follow-up questions make sense.
HISTORY_MESSAGES = 6
HISTORY_CHARS = 1000

__all__ = [
    "AssistantError", "ComposedAnswer", "NOT_FOUND_ANSWER", "QUESTIONS_PER_MINUTE", "RagSettings",
    "answer_question", "clean_citations", "compose_answer",
]


@dataclass(frozen=True)
class RagSettings:
    top_k: int
    min_similarity: float
    # Questions per workspace in any 24 hours, across the support team.
    daily_limit: int = 500
    # Questions per workspace in any 24 hours, across its customers (counted apart).
    customer_daily_limit: int = 500


class AssistantError(Exception):
    """The question could not be answered. The message is safe to show; `status` is the HTTP code."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(UTC)


def _conversation(
    db: Session, workspace_id: UUID, user_id: UUID, conversation_id: UUID, audience: Audience,
) -> AIConversation:
    conversation = db.scalar(
        select(AIConversation).where(
            AIConversation.workspace_id == workspace_id,
            AIConversation.id == conversation_id,
            # People see only their own conversations, and only where they started them.
            AIConversation.created_by == user_id,
            AIConversation.audience == audience,
        )
    )
    if conversation is None:
        raise AssistantError("Conversation not found", 404)
    return conversation


def _history(db: Session, workspace_id: UUID, conversation_id: UUID) -> list[Turn]:
    """The last few messages of the conversation, oldest first, each cut to a sensible length."""
    rows = db.scalars(
        select(AIMessage)
        .where(AIMessage.workspace_id == workspace_id, AIMessage.conversation_id == conversation_id)
        .order_by(AIMessage.created_at.desc(), AIMessage.id.desc())
        .limit(HISTORY_MESSAGES)
    ).all()
    return [Turn(m.role, m.content[:HISTORY_CHARS]) for m in reversed(rows)]


def _reserve(
    db: Session, workspace_id: UUID, user_id: UUID, model: str, daily_limit: int, user_daily_limit: int | None = None,
    audience: Audience = "STAFF",
) -> None:
    """Check the limits and record the question's embedding call, as one step, before calling Gemini.

    The count and the new row are committed together while holding a lock for the
    workspace, so questions sent at the same moment cannot all see room under the
    limit. The row stays even if Gemini then fails: the attempt still counts.
    daily_limit is for the workspace's questions from this audience: customers and
    the team are counted apart.
    """
    if db.get_bind().dialect.name == "postgresql":
        # Released at commit; only this short count-and-insert waits on it.
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"assistant:{workspace_id}"})

    def asked_since(since: datetime, *, by_user: bool) -> int:
        query = select(func.count()).select_from(AIUsageLog).where(
            AIUsageLog.workspace_id == workspace_id,
            AIUsageLog.operation == "EMBED_QUERY",
            AIUsageLog.created_at > since,
        )
        if by_user:
            query = query.where(AIUsageLog.user_id == user_id)
        elif audience == "CUSTOMER":
            query = query.where(AIUsageLog.audience == "CUSTOMER")
        else:
            # Older rows have no audience; they were all the team's.
            query = query.where(or_(AIUsageLog.audience.is_(None), AIUsageLog.audience != "CUSTOMER"))
        return db.scalar(query)

    now = _now()
    if asked_since(now - timedelta(minutes=1), by_user=True) >= QUESTIONS_PER_MINUTE:
        db.rollback()
        raise AssistantError("You're asking questions very quickly. Wait a minute and try again.", 429)
    if user_daily_limit is not None and asked_since(now - timedelta(days=1), by_user=True) >= user_daily_limit:
        db.rollback()
        raise AssistantError(
            "You've reached today's limit for questions. Try again tomorrow, or open a ticket for the support team.",
            429,
        )
    if asked_since(now - timedelta(days=1), by_user=False) >= daily_limit:
        db.rollback()
        raise AssistantError(
            "This workspace has reached its daily limit for the AI assistant. Try again tomorrow, "
            "or ask the workspace owner to raise the limit.",
            429,
        )
    db.add(AIUsageLog(
        id=uuid4(), workspace_id=workspace_id, user_id=user_id, operation="EMBED_QUERY", model=model, item_count=1,
        audience=audience, created_at=now,
    ))
    db.commit()


def _check_sources(db: Session, workspace_id: UUID, source_ids: Sequence[UUID]) -> None:
    """Every chosen document must be a Ready document in this workspace."""
    found = db.scalar(
        select(func.count())
        .select_from(KnowledgeSource)
        .where(
            KnowledgeSource.workspace_id == workspace_id,
            KnowledgeSource.id.in_(list(source_ids)),
            KnowledgeSource.status == "READY",
        )
    )
    if found != len(set(source_ids)):
        raise AssistantError("Some of the chosen documents aren't available. Choose again.", 422)


def _usage(workspace_id: UUID, user_id: UUID, calls: Sequence[Call], audience: Audience) -> list[AIUsageLog]:
    return [
        AIUsageLog(
            id=uuid4(), workspace_id=workspace_id, user_id=user_id, operation=call.operation, model=call.model,
            audience=audience,
            item_count=1, input_tokens=call.input_tokens, output_tokens=call.output_tokens,
        )
        for call in calls
    ]


@dataclass(frozen=True)
class ComposedAnswer:
    """An answer before it is saved."""

    text: str
    grounded: bool
    cited: frozenset[int]
    sections: list[RetrievedSection]
    generation: Generation | None

    @property
    def found(self) -> bool:
        return self.text != NOT_FOUND_ANSWER


def compose_answer(
    db: Session, gemini: GeminiClient, rag: RagSettings, *, workspace_id: UUID, question: str,
    source_ids: Sequence[UUID] | None = None,
) -> ComposedAnswer:
    """Search and answer in one step, without the agent, saving nothing. Gemini errors propagate.

    Ends any open transaction first, so none is held while Gemini works.
    """
    db.rollback()
    question_vector = gemini.embed_query(question)
    sections: list[RetrievedSection] = search_sections(
        db, workspace_id, question_vector,
        model=gemini.embedding_model, top_k=rag.top_k, min_similarity=rag.min_similarity, source_ids=source_ids,
    )
    db.rollback()
    if not sections:
        return ComposedAnswer(NOT_FOUND_ANSWER, False, frozenset(), sections, None)

    prompt = build_prompt(
        question,
        [PromptSource(s.document_title, describe_location(s.metadata), s.content) for s in sections],
    )
    generation = gemini.generate(SYSTEM_PROMPT, prompt)
    if not generation.text or generation.text.strip().strip(".") == NOT_IN_SOURCES:
        return ComposedAnswer(NOT_FOUND_ANSWER, False, frozenset(), sections, generation)
    text, cited = clean_citations(generation.text.replace(NOT_IN_SOURCES, "").strip(), len(sections))
    if not text:
        return ComposedAnswer(NOT_FOUND_ANSWER, False, frozenset(), sections, generation)
    # Grounded only when the answer actually points at the sources it used.
    return ComposedAnswer(text, bool(cited), frozenset(cited), sections, generation)


def answer_question(
    db: Session,
    gemini: GeminiClient,
    rag: RagSettings,
    *,
    workspace_id: UUID,
    user_id: UUID,
    question: str,
    conversation_id: UUID | None = None,
    source_ids: Sequence[UUID] | None = None,
    audience: Audience = "STAFF",
    ticket_status: Callable[[int | None], str] | None = None,
    user_daily_limit: int | None = None,
) -> tuple[AIConversation, AIMessage, AIMessage, list[AIMessageSource]]:
    """Customers search only documents shared with them, and may have a ticket_status tool."""
    customer = audience == "CUSTOMER"
    if customer and source_ids:
        raise ValueError("Customers cannot choose documents")
    existing = _conversation(db, workspace_id, user_id, conversation_id, audience) if conversation_id else None
    if source_ids:
        _check_sources(db, workspace_id, source_ids)
    history = _history(db, workspace_id, existing.id) if existing else []
    _reserve(
        db, workspace_id, user_id, gemini.embedding_model,
        rag.customer_daily_limit if customer else rag.daily_limit, user_daily_limit, audience,
    )

    def search(vector: list[float]) -> list[RetrievedSection]:
        sections = search_sections(
            db, workspace_id, vector,
            model=gemini.embedding_model, top_k=rag.top_k, min_similarity=rag.min_similarity, source_ids=source_ids,
            visibility="CUSTOMERS" if customer else None,
        )
        # No transaction stays open while Gemini works.
        db.rollback()
        return sections

    calls: list[Call] = []
    try:
        db.rollback()
        reply = run_agent(
            gemini, AgentTools(search=search, ticket_status=ticket_status if customer else None),
            audience=audience, message=question, history=history, calls=calls,
        )
    except (AIUnavailable, AIRejected) as error:
        # The reason goes to the server log for whoever runs it; people get a plain message.
        logger.warning("Assistant could not answer: %s", error)
        # The calls that did happen are still logged.
        db.rollback()
        db.add_all(_usage(workspace_id, user_id, calls, audience))
        db.commit()
        raise AssistantError("The assistant is unavailable right now. Try again in a moment.", 503) from None

    conversation = existing
    if conversation is None:
        title = re.sub(r"\s+", " ", question).strip()
        conversation = AIConversation(
            id=uuid4(), workspace_id=workspace_id, created_by=user_id, audience=audience,
            title=title if len(title) <= 80 else title[:79].rstrip() + "…",
        )
        db.add(conversation)
    else:
        conversation.updated_at = _now()

    asked_at = _now()
    question_message = AIMessage(
        id=uuid4(), workspace_id=workspace_id, conversation_id=conversation.id, role="USER",
        content=question, created_at=asked_at,
    )
    answer_message = AIMessage(
        id=uuid4(), workspace_id=workspace_id, conversation_id=conversation.id, role="ASSISTANT",
        content=reply.text, grounded=reply.grounded, model=reply.model, outcome=reply.outcome, steps=reply.steps,
        created_at=asked_at + timedelta(microseconds=1),
    )
    sources = [
        AIMessageSource(
            id=uuid4(), workspace_id=workspace_id, message_id=answer_message.id, chunk_id=s.chunk_id,
            source_id=s.source_id, rank=rank, similarity=s.similarity, cited=rank in reply.cited,
            document_title=s.document_title[:200], excerpt=s.content[:EXCERPT_CHARS], location=s.metadata,
        )
        for rank, s in enumerate(reply.sections, start=1)
    ]
    db.add(question_message)
    db.flush()
    # The EMBED_QUERY row was saved by _reserve.
    db.add_all([answer_message, *_usage(workspace_id, user_id, calls, audience)])
    db.flush()
    db.add_all(sources)
    db.commit()
    return conversation, question_message, answer_message, sources
