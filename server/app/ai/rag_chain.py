"""Answering one question from a workspace's knowledge base.

1. Embed the question.  2. Find the closest Ready sections in this workspace,
above the similarity threshold.  3. If none, say so without calling the model.
4. Otherwise ask Gemini to answer from those sections only, citing them.
5. Save the question, the answer, every section it was given (and which it
cited), and the usage.

No database transaction is held open while Gemini is working.
"""

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.gemini import AIRejected, AIUnavailable, GeminiClient
from app.ai.prompts import NOT_IN_SOURCES, SYSTEM_PROMPT, PromptSource, build_prompt, describe_location
from app.ai.retriever import RetrievedSection, search_sections
from app.models.ai import AIConversation, AIMessage, AIMessageSource, AIUsageLog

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


def _check_pace(db: Session, workspace_id: UUID, user_id: UUID) -> None:
    recent = db.scalar(
        select(func.count())
        .select_from(AIMessage)
        .join(
            AIConversation,
            (AIConversation.id == AIMessage.conversation_id) & (AIConversation.workspace_id == AIMessage.workspace_id),
        )
        .where(
            AIMessage.workspace_id == workspace_id,
            AIMessage.role == "USER",
            AIConversation.created_by == user_id,
            AIMessage.created_at > _now() - timedelta(minutes=1),
        )
    )
    if recent >= QUESTIONS_PER_MINUTE:
        raise AssistantError("You're asking questions very quickly. Wait a minute and try again.", 429)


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


def answer_question(
    db: Session,
    gemini: GeminiClient,
    rag: RagSettings,
    *,
    workspace_id: UUID,
    user_id: UUID,
    question: str,
    conversation_id: UUID | None = None,
) -> tuple[AIConversation, AIMessage, AIMessage, list[AIMessageSource]]:
    existing = _conversation(db, workspace_id, user_id, conversation_id) if conversation_id else None
    _check_pace(db, workspace_id, user_id)
    db.rollback()  # end the read-only transaction before waiting on Gemini

    try:
        question_vector = gemini.embed_query(question)
        sections: list[RetrievedSection] = search_sections(
            db, workspace_id, question_vector,
            model=gemini.embedding_model, top_k=rag.top_k, min_similarity=rag.min_similarity,
        )
        db.rollback()
        generation = None
        if sections:
            prompt = build_prompt(
                question,
                [PromptSource(s.document_title, describe_location(s.metadata), s.content) for s in sections],
            )
            generation = gemini.generate(SYSTEM_PROMPT, prompt)
    except (AIUnavailable, AIRejected) as error:
        # The reason goes to the server log for whoever runs it; people get a plain message.
        logger.warning("Assistant could not answer: %s", error)
        raise AssistantError("The assistant is unavailable right now. Try again in a moment.", 503) from None

    cited: set[int] = set()
    if generation is None:
        text, grounded, model = NOT_FOUND_ANSWER, False, None
    elif not generation.text or generation.text.strip().strip(".") == NOT_IN_SOURCES:
        text, grounded, model = NOT_FOUND_ANSWER, False, generation.model
    else:
        text, cited = clean_citations(generation.text.replace(NOT_IN_SOURCES, "").strip(), len(sections))
        # Grounded only when the answer actually points at the sources it used.
        grounded, model = bool(cited), generation.model
        if not text:
            text, grounded = NOT_FOUND_ANSWER, False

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
    usage = [AIUsageLog(
        id=uuid4(), workspace_id=workspace_id, user_id=user_id, operation="EMBED_QUERY",
        model=gemini.embedding_model, item_count=1,
    )]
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
