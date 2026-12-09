"""AI help for the support team on one ticket: a summary, a draft reply, and a suggested priority and category.

Nothing here changes a ticket's status, priority, category or assignee, and nothing is sent to a
customer. The summary and the latest suggestion are saved on the ticket for the team to see.
Each request counts against the workspace's tool limit before Gemini is called, like questions do.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, select, text
from sqlalchemy.orm import Session

from app.ai.agent_prompts import parse_json
from app.ai.gemini import AIRejected, AIUnavailable, GeminiClient, Generation
from app.ai.prompts import PromptSource, describe_location
from app.ai.rag_chain import AssistantError
from app.ai.retriever import RetrievedSection, search_sections
from app.ai.ticket_prompts import (
    CATEGORIES,
    CLASSIFY_SYSTEM,
    MAX_DRAFT_CHARS,
    MAX_SUMMARY_CHARS,
    PRIORITIES,
    REPLY_SYSTEM,
    SUMMARY_SYSTEM,
    ThreadMessage,
    reply_prompt,
    ticket_block,
)
from app.models.ai import AIUsageLog
from app.models.profile import Profile
from app.models.support import Ticket, TicketMessage
from app.models.workspace import WorkspaceMember
from app.schemas.ticket_ai import (
    ClassificationResponse,
    ReplySuggestionResponse,
    SuggestedAssignee,
    SuggestedSource,
    TicketSummaryResponse,
)
from app.services.tickets import STAFF_ROLES, Viewer, find_ticket

logger = logging.getLogger(__name__)

REQUESTS_PER_MINUTE = 10
# The newest messages read from the database for one request.
LOAD_MESSAGES = 100
# The question used to search the documents for a draft: the customer's latest message.
SEARCH_CHARS = 800
OPEN_STATUSES = ("OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER")
UNAVAILABLE = "The assistant is unavailable right now. Try again in a moment."


@dataclass(frozen=True)
class ToolSettings:
    top_k: int
    min_similarity: float
    # Requests per workspace in any 24 hours.
    daily_limit: int = 200


def _now() -> datetime:
    return datetime.now(UTC)


def _reserve(db: Session, workspace_id: UUID, user_id: UUID, model: str, settings: ToolSettings) -> None:
    """Check the limits and record the request, as one step, before calling Gemini.

    Same pattern as questions: counted and saved under a lock for the workspace, so a burst
    cannot all get under the limit, and the attempt counts even if Gemini then fails.
    """
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"tools:{workspace_id}"})

    def requests_since(since: datetime, *, by_user: bool) -> int:
        query = select(func.count()).select_from(AIUsageLog).where(
            AIUsageLog.workspace_id == workspace_id,
            AIUsageLog.operation == "TOOL_REQUEST",
            AIUsageLog.created_at > since,
        )
        if by_user:
            query = query.where(AIUsageLog.user_id == user_id)
        return db.scalar(query)

    now = _now()
    if requests_since(now - timedelta(minutes=1), by_user=True) >= REQUESTS_PER_MINUTE:
        db.rollback()
        raise AssistantError("You're using the AI tools very quickly. Wait a minute and try again.", 429)
    if requests_since(now - timedelta(days=1), by_user=False) >= settings.daily_limit:
        db.rollback()
        raise AssistantError(
            "This workspace has reached its daily limit for AI ticket tools. Try again tomorrow, "
            "or ask the workspace owner to raise the limit.",
            429,
        )
    db.add(AIUsageLog(
        id=uuid4(), workspace_id=workspace_id, user_id=user_id, operation="TOOL_REQUEST", model=model, item_count=1,
        audience="STAFF", created_at=now,
    ))
    db.commit()


def _usage(workspace_id: UUID, user_id: UUID, operation: str, generation: Generation) -> AIUsageLog:
    return AIUsageLog(
        id=uuid4(), workspace_id=workspace_id, user_id=user_id, operation=operation, model=generation.model,
        item_count=1, input_tokens=generation.input_tokens, output_tokens=generation.output_tokens, audience="STAFF",
    )


def _thread(db: Session, workspace_id: UUID, ticket_id: UUID) -> list[TicketMessage]:
    """The newest messages of the ticket, oldest first. Staff see every message, notes included."""
    rows = db.scalars(
        select(TicketMessage)
        .where(TicketMessage.workspace_id == workspace_id, TicketMessage.ticket_id == ticket_id)
        .order_by(TicketMessage.created_at.desc(), TicketMessage.id.desc())
        .limit(LOAD_MESSAGES)
    ).all()
    return list(reversed(rows))


def _as_prompt(messages: Sequence[TicketMessage]) -> list[ThreadMessage]:
    return [ThreadMessage(m.sender_type, m.visibility, m.body) for m in messages]


def _fail(error: Exception) -> AssistantError:
    # The reason goes to the server log; people get a plain message.
    logger.warning("Ticket AI tool could not run: %s", error)
    return AssistantError(UNAVAILABLE, 503)


def _generate(
    db: Session, gemini: GeminiClient, system: str, prompt: str, *, model: str | None, json_output: bool,
    max_output_tokens: int,
) -> Generation:
    """One model call with no transaction open. Failures become a plain AssistantError."""
    db.rollback()
    try:
        generation = gemini.generate(
            system, prompt, max_output_tokens=max_output_tokens, model=model, json_output=json_output
        )
    except (AIUnavailable, AIRejected) as error:
        raise _fail(error) from None
    if not generation.text.strip():
        raise _fail(ValueError("empty reply"))
    return generation


# Summary


def summary_state(db: Session, viewer: Viewer, ticket: Ticket) -> TicketSummaryResponse:
    if ticket.ai_summary is None:
        return TicketSummaryResponse(summary=None, generated_at=None, stale=False)
    newest = db.scalar(
        select(func.max(TicketMessage.created_at)).where(
            TicketMessage.workspace_id == viewer.workspace_id, TicketMessage.ticket_id == ticket.id
        )
    )
    through = ticket.ai_summary_through
    stale = newest is not None and through is not None and _naive(newest) > _naive(through)
    return TicketSummaryResponse(summary=ticket.ai_summary, generated_at=ticket.ai_summary_at, stale=stale)


def _naive(moment: datetime) -> datetime:
    """SQLite returns times without a zone; they are all UTC."""
    return moment.replace(tzinfo=None) if moment.tzinfo else moment


def summarize(
    db: Session, gemini: GeminiClient, settings: ToolSettings, viewer: Viewer, ticket_number: int,
) -> TicketSummaryResponse:
    ticket = find_ticket(db, viewer, ticket_number)
    messages = _thread(db, viewer.workspace_id, ticket.id)
    if not messages:
        raise AssistantError("This ticket has no messages to summarise yet.", 422)
    ticket_id, subject = ticket.id, ticket.subject
    through = max(m.created_at for m in messages)
    prompt = ticket_block(subject, _as_prompt(messages))
    _reserve(db, viewer.workspace_id, viewer.user_id, gemini.chat_model or "", settings)
    generation = _generate(
        db, gemini, SUMMARY_SYSTEM, prompt, model=None, json_output=False, max_output_tokens=500,
    )
    summary = generation.text.strip()[:MAX_SUMMARY_CHARS]

    saved = find_ticket(db, viewer, ticket_number, lock=True)
    if saved.id != ticket_id:  # pragma: no cover - the number cannot move to another ticket
        raise AssistantError(UNAVAILABLE, 503)
    saved.ai_summary, saved.ai_summary_at, saved.ai_summary_through = summary, _now(), through
    db.add(_usage(viewer.workspace_id, viewer.user_id, "SUMMARIZE", generation))
    db.commit()
    db.refresh(saved)
    return summary_state(db, viewer, saved)


# Suggested reply


def suggest_reply(
    db: Session, gemini: GeminiClient, settings: ToolSettings, viewer: Viewer, ticket_number: int,
) -> ReplySuggestionResponse:
    ticket = find_ticket(db, viewer, ticket_number)
    messages = _thread(db, viewer.workspace_id, ticket.id)
    latest = next((m for m in reversed(messages) if m.sender_type == "CUSTOMER"), None)
    if latest is None:
        raise AssistantError("There is no customer message to reply to yet.", 422)
    subject = ticket.subject
    thread = _as_prompt(messages)
    query = f"{subject}\n{latest.body}"[:SEARCH_CHARS]
    _reserve(db, viewer.workspace_id, viewer.user_id, gemini.chat_model or "", settings)

    db.rollback()
    try:
        vector = gemini.embed_query(query)
    except (AIUnavailable, AIRejected) as error:
        raise _fail(error) from None
    sections: list[RetrievedSection] = search_sections(
        db, viewer.workspace_id, vector,
        model=gemini.embedding_model, top_k=settings.top_k, min_similarity=settings.min_similarity,
    )
    prompt = reply_prompt(
        subject, thread, [PromptSource(s.document_title, describe_location(s.metadata), s.content) for s in sections]
    )
    generation = _generate(db, gemini, REPLY_SYSTEM, prompt, model=None, json_output=True, max_output_tokens=1024)
    reply = parse_json(generation.text)
    draft = reply.get("draft") if reply else None
    if not isinstance(draft, str) or not draft.strip():
        raise _fail(ValueError("no draft in the reply"))
    used_raw = reply.get("sources_used")
    used = {n for n in used_raw if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= len(sections)} \
        if isinstance(used_raw, list) else set()

    db.add_all([
        AIUsageLog(
            id=uuid4(), workspace_id=viewer.workspace_id, user_id=viewer.user_id, operation="EMBED_TOOL",
            model=gemini.embedding_model, item_count=1, audience="STAFF",
        ),
        _usage(viewer.workspace_id, viewer.user_id, "SUGGEST_REPLY", generation),
    ])
    db.commit()
    return ReplySuggestionResponse(
        draft=draft.strip()[:MAX_DRAFT_CHARS],
        grounded=bool(used),
        sources=[
            SuggestedSource(rank=rank, document_title=s.document_title, location=s.metadata or {}, used=rank in used)
            for rank, s in enumerate(sections, start=1)
        ],
    )


# Classification and routing


def suggest_assignee(db: Session, viewer: Viewer) -> SuggestedAssignee | None:
    """The team member with the fewest open tickets. Plain counting, no AI."""
    open_tickets = func.count(Ticket.id)
    row = db.execute(
        select(Profile, open_tickets)
        .select_from(WorkspaceMember)
        .join(Profile, Profile.id == WorkspaceMember.user_id)
        .outerjoin(
            Ticket,
            and_(
                Ticket.workspace_id == WorkspaceMember.workspace_id,
                Ticket.assignee_id == WorkspaceMember.user_id,
                Ticket.status.in_(OPEN_STATUSES),
            ),
        )
        .where(WorkspaceMember.workspace_id == viewer.workspace_id, WorkspaceMember.role.in_(STAFF_ROLES))
        .group_by(Profile.id)
        .order_by(open_tickets, func.lower(func.coalesce(Profile.full_name, Profile.email)), Profile.id)
        .limit(1)
    ).first()
    if row is None:
        return None
    profile, count = row
    return SuggestedAssignee(
        id=profile.id, name=profile.full_name, email=profile.email, open_tickets=count,
        can_assign=viewer.is_manager or profile.id == viewer.user_id,
    )


def classification_state(db: Session, viewer: Viewer, ticket: Ticket) -> ClassificationResponse:
    return ClassificationResponse(
        priority=ticket.ai_suggested_priority,
        category=ticket.ai_suggested_category,
        suggested_at=ticket.ai_suggested_at,
        current_priority=ticket.priority,
        current_category=ticket.category,
        assignee=suggest_assignee(db, viewer) if ticket.assignee_id is None else None,
    )


def classify(
    db: Session, gemini: GeminiClient, settings: ToolSettings, viewer: Viewer, ticket_number: int,
) -> ClassificationResponse:
    ticket = find_ticket(db, viewer, ticket_number)
    prompt = ticket_block(ticket.subject, _as_prompt(_thread(db, viewer.workspace_id, ticket.id)))
    _reserve(db, viewer.workspace_id, viewer.user_id, gemini.fast_model or gemini.chat_model or "", settings)
    generation = _generate(
        db, gemini, CLASSIFY_SYSTEM, prompt, model=gemini.fast_model, json_output=True, max_output_tokens=100,
    )
    answer = parse_json(generation.text) or {}
    priority, category = answer.get("priority"), answer.get("category")
    if priority not in PRIORITIES or category not in CATEGORIES:
        raise _fail(ValueError("not a valid priority and category"))

    saved = find_ticket(db, viewer, ticket_number, lock=True)
    saved.ai_suggested_priority, saved.ai_suggested_category, saved.ai_suggested_at = priority, category, _now()
    db.add(_usage(viewer.workspace_id, viewer.user_id, "CLASSIFY", generation))
    db.commit()
    db.refresh(saved)
    return classification_state(db, viewer, saved)
