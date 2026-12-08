"""Answering one question from a workspace's knowledge base.

1. Embed the question.  2. Find the closest Ready sections in this workspace,
above the similarity threshold.  3. If none, say so without calling the model.
4. Otherwise ask Gemini to answer from those sections only, citing them.
5. Save the question, the answer, every section it was given (and which it
cited), and the usage.

Before any of that, the per-person and per-workspace limits are checked and the
question is counted, in one locked step (see _reserve).

No database transaction is held open while Gemini is working.
"""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.ai.gemini import AIRejected, AIUnavailable, GeminiClient, Generation
from app.ai.prompts import NOT_IN_SOURCES, SYSTEM_PROMPT, PromptSource, build_prompt, describe_location
from app.ai.retriever import RetrievedSection, search_sections
from app.models.ai import AIConversation, AIMessage, AIMessageSource, AIUsageLog
from app.models.knowledge import KnowledgeSource

logger = logging.getLogger(__name__)

NOT_FOUND_ANSWER = (
    "I couldn't find this in the knowledge base. Try rephrasing the question, "
    "or add a document that covers it."
)
EXCERPT_CHARS = 1200
QUESTIONS_PER_MINUTE = 20
_CITATION = re.compile(r"\[(\d{1,2})\]")


@dataclass(frozen=True)
class RagSettings:
    top_k: int
    min_similarity: float
    # Questions per workspace in any 24 hours, across everyone in it.
    daily_limit: int = 500


class AssistantError(Exception):
    """The question could not be answered. The message is safe to show; `status` is the HTTP code."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(UTC)


def _conversation(db: Session, workspace_id: UUID, user_id: UUID, conversation_id: UUID) -> AIConversation:
    conversation = db.scalar(
        select(AIConversation).where(
            AIConversation.workspace_id == workspace_id,
            AIConversation.id == conversation_id,
            # People see only their own conversations.
            AIConversation.created_by == user_id,
        )
    )
    if conversation is None:
        raise AssistantError("Conversation not found", 404)
    return conversation


def _reserve(db: Session, workspace_id: UUID, user_id: UUID, model: str, daily_limit: int) -> None:
    """Check the limits and record the question's embedding call, as one step, before calling Gemini.

    The count and the new row are committed together while holding a lock for the
    workspace, so questions sent at the same moment cannot all see room under the
    limit. The row stays even if Gemini then fails: the attempt still counts.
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
        return db.scalar(query)

    now = _now()
    if asked_since(now - timedelta(minutes=1), by_user=True) >= QUESTIONS_PER_MINUTE:
        db.rollback()
        raise AssistantError("You're asking questions very quickly. Wait a minute and try again.", 429)
    if asked_since(now - timedelta(days=1), by_user=False) >= daily_limit:
        db.rollback()
        raise AssistantError(
            "This workspace has reached its daily limit for the AI assistant. Try again tomorrow, "
            "or ask the workspace owner to raise the limit.",
            429,
        )
    db.add(AIUsageLog(
        id=uuid4(), workspace_id=workspace_id, user_id=user_id, operation="EMBED_QUERY", model=model, item_count=1,
        created_at=now,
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


def clean_citations(answer: str, source_count: int) -> tuple[str, set[int]]:
    """Keep citations that point at a provided source; drop any the model made up."""
    cited: set[int] = set()

    def keep(match: re.Match) -> str:
        number = int(match.group(1))
        if 1 <= number <= source_count:
            cited.add(number)
            return match.group(0)
        return ""

    return _CITATION.sub(keep, answer).strip(), cited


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
    """Search and answer without saving anything. Gemini errors propagate.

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
) -> tuple[AIConversation, AIMessage, AIMessage, list[AIMessageSource]]:
    existing = _conversation(db, workspace_id, user_id, conversation_id) if conversation_id else None
    if source_ids:
        _check_sources(db, workspace_id, source_ids)
    _reserve(db, workspace_id, user_id, gemini.embedding_model, rag.daily_limit)

    try:
        composed = compose_answer(
            db, gemini, rag, workspace_id=workspace_id, question=question, source_ids=source_ids
        )
    except (AIUnavailable, AIRejected) as error:
        # The reason goes to the server log for whoever runs it; people get a plain message.
        logger.warning("Assistant could not answer: %s", error)
        raise AssistantError("The assistant is unavailable right now. Try again in a moment.", 503) from None

    text, grounded, cited = composed.text, composed.grounded, composed.cited
    sections, generation = composed.sections, composed.generation
    model = generation.model if generation else None

    conversation = existing
    if conversation is None:
        title = re.sub(r"\s+", " ", question).strip()
        conversation = AIConversation(
            id=uuid4(), workspace_id=workspace_id, created_by=user_id,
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
        content=text, grounded=grounded, model=model, created_at=asked_at + timedelta(microseconds=1),
    )
    sources = [
        AIMessageSource(
            id=uuid4(), workspace_id=workspace_id, message_id=answer_message.id, chunk_id=s.chunk_id,
            source_id=s.source_id, rank=rank, similarity=s.similarity, cited=rank in cited,
            document_title=s.document_title[:200], excerpt=s.content[:EXCERPT_CHARS], location=s.metadata,
        )
        for rank, s in enumerate(sections, start=1)
    ]
    # The EMBED_QUERY row was saved by _reserve.
    usage = []
    if generation is not None:
        usage.append(AIUsageLog(
            id=uuid4(), workspace_id=workspace_id, user_id=user_id, operation="GENERATE_ANSWER",
            model=generation.model, item_count=1,
            input_tokens=generation.input_tokens, output_tokens=generation.output_tokens,
        ))
    db.add(question_message)
    db.flush()
    db.add_all([answer_message, *usage])
    db.flush()
    db.add_all(sources)
    db.commit()
    return conversation, question_message, answer_message, sources
