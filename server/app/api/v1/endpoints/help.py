"""Get help: the assistant for signed-in customers, and handing a conversation over to the team.

Customers only. Answers come from documents shared with customers (visibility
CUSTOMERS), never from staff-only ones. The agent may also look up the status of
the customer's own tickets. A conversation becomes a ticket only when the
customer confirms it here (POST .../handover); the assistant never opens one by
itself.

Each customer sees only their own conversations, and may ask
AI_CUSTOMER_DAILY_LIMIT questions in any 24 hours (on top of the per-minute and
workspace limits that staff have too).
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.gemini import GeminiClient, get_gemini
from app.ai.rag_chain import AssistantError, RagSettings, answer_question
from app.api.deps import WorkspaceAccess, require_workspace_scope
from app.api.v1.endpoints.assistant import get_rag_settings
from app.api.v1.endpoints.tickets import open_ticket
from app.core.config import get_settings
from app.db.session import get_db
from app.models.ai import AIConversation, AIFeedback, AIMessage, AIMessageSource
from app.models.support import Ticket, TicketMessage
from app.schemas.assistant import FeedbackRequest, FeedbackResponse
from app.schemas.help import (
    HandoverRequest,
    HandoverResponse,
    HelpAskRequest,
    HelpAskResponse,
    HelpConversationDetail,
    HelpConversationList,
    HelpConversationSummary,
    HelpMessage,
    HelpSource,
)
from app.schemas.ticket import MAX_MESSAGE_LENGTH
from app.services.conversations import (
    delete_own_conversation,
    messages_with_sources,
    own_conversation,
    recent_conversations,
    ticket_numbers,
)
from app.services.feedback import feedback_by_message, remove_feedback, save_feedback
from app.services.tickets import get_viewer

router = APIRouter(prefix="/workspaces/{workspace_id}/help", tags=["help"])

customer_access = require_workspace_scope("CUSTOMER")

# Replies after which the customer is offered to pass the conversation to the team.
OFFER_HANDOVER = ("HANDOVER", "NOT_FOUND", "UNVERIFIED")
OPEN_STATUSES = ("OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER")
STATUS_WORDS = {
    "OPEN": "open and waiting for the support team",
    "IN_PROGRESS": "being worked on",
    "WAITING_FOR_CUSTOMER": "waiting for your reply",
    "RESOLVED": "resolved",
    "CLOSED": "closed",
}
RECENT_TICKETS = 3


def get_customer_daily_limit() -> int:
    return get_settings().ai_customer_daily_limit


def _day(moment: datetime) -> str:
    return f"{moment.day} {moment:%b %Y}"


def ticket_status_reply(db: Session, workspace_id: UUID, customer_id: UUID | None, number: int | None) -> str:
    """What the assistant says about the customer's own tickets. Ends the transaction it reads in."""
    try:
        if customer_id is None:
            tickets = []
        else:
            query = select(Ticket).where(Ticket.workspace_id == workspace_id, Ticket.customer_id == customer_id)
            if number is not None:
                query = query.where(Ticket.number == number)
            else:
                query = query.where(Ticket.status.in_(OPEN_STATUSES)).order_by(Ticket.updated_at.desc()).limit(RECENT_TICKETS)
            tickets = db.scalars(query).all()
        if number is not None:
            if not tickets:
                return (
                    f"I couldn't find ticket #{number} among your tickets. "
                    "You can see all your tickets on the Tickets page."
                )
            ticket = tickets[0]
            return (
                f"Ticket #{ticket.number} “{ticket.subject}” is {STATUS_WORDS[ticket.status]}. "
                f"It was last updated on {_day(ticket.updated_at)}."
            )
        if not tickets:
            return "You don't have any open tickets. You can see all your tickets on the Tickets page."
        lines = [
            f"- #{t.number} “{t.subject}”: {STATUS_WORDS[t.status]}, last updated {_day(t.updated_at)}" for t in tickets
        ]
        return "Your open tickets:\n\n" + "\n".join(lines)
    finally:
        # No transaction stays open while the assistant works.
        db.rollback()


def _message(message: AIMessage, sources: list[AIMessageSource], feedback: AIFeedback | None = None) -> HelpMessage:
    return HelpMessage(
        id=message.id,
        role=message.role,
        content=message.content,
        outcome=message.outcome,
        created_at=message.created_at,
        feedback=FeedbackResponse(rating=feedback.rating, reason=feedback.reason) if feedback else None,
        sources=[
            HelpSource(rank=s.rank, document_title=s.document_title, location=s.location or {})
            for s in sorted(sources, key=lambda s: s.rank)
            if s.cited
        ],
    )


def _offers_handover(messages: list[AIMessage], ticket_number: int | None) -> bool:
    answers = [m for m in messages if m.role == "ASSISTANT"]
    return ticket_number is None and bool(answers) and answers[-1].outcome in OFFER_HANDOVER


@router.post("/ask", response_model=HelpAskResponse, summary="Ask the help assistant")
def ask(
    payload: HelpAskRequest,
    access: WorkspaceAccess = Depends(customer_access),
    gemini: GeminiClient = Depends(get_gemini),
    rag: RagSettings = Depends(get_rag_settings),
    daily_limit: int = Depends(get_customer_daily_limit),
    db: Session = Depends(get_db),
) -> HelpAskResponse:
    workspace_id = access.workspace.id
    customer_id = get_viewer(db, access).customer_id
    try:
        conversation, question, answer, sources = answer_question(
            db, gemini, rag,
            workspace_id=workspace_id,
            user_id=access.membership.user_id,
            question=payload.question,
            conversation_id=payload.conversation_id,
            audience="CUSTOMER",
            ticket_status=lambda number: ticket_status_reply(db, workspace_id, customer_id, number),
            user_daily_limit=daily_limit,
        )
    except AssistantError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from None
    ticket_number = ticket_numbers(db, workspace_id, [conversation]).get(conversation.ticket_id)
    return HelpAskResponse(
        conversation_id=conversation.id,
        question=_message(question, []),
        answer=_message(answer, sources),
        handover_offered=_offers_handover([answer], ticket_number),
        ticket_number=ticket_number,
    )


@router.get("/conversations", response_model=HelpConversationList, summary="Your recent conversations")
def list_conversations(
    access: WorkspaceAccess = Depends(customer_access),
    db: Session = Depends(get_db),
) -> HelpConversationList:
    rows = recent_conversations(db, access.workspace.id, access.membership.user_id, "CUSTOMER")
    numbers = ticket_numbers(db, access.workspace.id, rows)
    return HelpConversationList(items=[
        HelpConversationSummary(
            id=c.id, title=c.title, created_at=c.created_at, updated_at=c.updated_at,
            ticket_number=numbers.get(c.ticket_id),
        )
        for c in rows
    ])


def _own(db: Session, access: WorkspaceAccess, conversation_id: UUID) -> AIConversation:
    conversation = own_conversation(db, access.workspace.id, access.membership.user_id, conversation_id, "CUSTOMER")
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conversation


@router.get("/conversations/{conversation_id}", response_model=HelpConversationDetail, summary="One of your conversations")
def get_conversation(
    conversation_id: UUID,
    access: WorkspaceAccess = Depends(customer_access),
    db: Session = Depends(get_db),
) -> HelpConversationDetail:
    conversation = _own(db, access, conversation_id)
    messages, by_message = messages_with_sources(db, access.workspace.id, conversation.id)
    ticket_number = ticket_numbers(db, access.workspace.id, [conversation]).get(conversation.ticket_id)
    ratings = feedback_by_message(db, access.workspace.id, access.membership.user_id, [m.id for m in messages])
    return HelpConversationDetail(
        id=conversation.id,
        title=conversation.title,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        ticket_number=ticket_number,
        messages=[_message(m, by_message.get(m.id, []), ratings.get(m.id)) for m in messages],
        handover_offered=_offers_handover(messages, ticket_number),
    )


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete one of your conversations (a ticket made from it stays)",
)
def delete_conversation(
    conversation_id: UUID,
    access: WorkspaceAccess = Depends(customer_access),
    db: Session = Depends(get_db),
) -> None:
    if not delete_own_conversation(db, access.workspace.id, access.membership.user_id, conversation_id, "CUSTOMER"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")


@router.put(
    "/messages/{message_id}/feedback",
    response_model=FeedbackResponse,
    summary="Rate one of the answers you were given (replaces an earlier rating)",
)
def rate_answer(
    message_id: UUID,
    payload: FeedbackRequest,
    access: WorkspaceAccess = Depends(customer_access),
    db: Session = Depends(get_db),
) -> FeedbackResponse:
    row = save_feedback(
        db, access.workspace.id, access.membership.user_id, "CUSTOMER", message_id, payload.rating, payload.reason
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Answer not found")
    return FeedbackResponse(rating=row.rating, reason=row.reason)


@router.delete(
    "/messages/{message_id}/feedback", status_code=status.HTTP_204_NO_CONTENT, summary="Take back your rating",
)
def take_back_rating(
    message_id: UUID,
    access: WorkspaceAccess = Depends(customer_access),
    db: Session = Depends(get_db),
) -> None:
    if not remove_feedback(db, access.workspace.id, access.membership.user_id, "CUSTOMER", message_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Answer not found")


TRANSCRIPT_HEADING = "Conversation with the AI assistant before this ticket was opened:"
TRANSCRIPT_CUT = "(Earlier messages are left out.)"


def transcript(messages: list[AIMessage]) -> str:
    """The conversation for the support team, newest messages kept when it is too long for one note."""
    room = MAX_MESSAGE_LENGTH - len(TRANSCRIPT_HEADING) - len(TRANSCRIPT_CUT) - 10
    kept: list[str] = []
    for message in reversed(messages):
        who = "Customer" if message.role == "USER" else "Assistant"
        entry = f"{who}: {message.content.strip()}"
        if len(entry) + 2 > room:
            if not kept:
                kept.append(entry[: room - 1] + "…")
            break
        kept.append(entry)
        room -= len(entry) + 2
    parts = [TRANSCRIPT_HEADING]
    if len(kept) < len(messages):
        parts.append(TRANSCRIPT_CUT)
    parts.extend(reversed(kept))
    return "\n\n".join(parts)


@router.post(
    "/conversations/{conversation_id}/handover",
    response_model=HandoverResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Pass the conversation to the support team as a new ticket",
)
def handover(
    conversation_id: UUID,
    payload: HandoverRequest,
    access: WorkspaceAccess = Depends(customer_access),
    db: Session = Depends(get_db),
) -> HandoverResponse:
    # May create the customer's own record, and commits if it does; done before any lock is taken.
    viewer = get_viewer(db, access, create_customer=True)
    if viewer.customer_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="We couldn't find your customer record. Contact the support team.",
        )
    conversation = db.scalar(
        select(AIConversation)
        .where(
            AIConversation.workspace_id == viewer.workspace_id,
            AIConversation.id == conversation_id,
            AIConversation.created_by == viewer.user_id,
            AIConversation.audience == "CUSTOMER",
        )
        # Two confirmations at the same moment make one ticket: the second waits here, then sees it.
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if conversation.ticket_id is not None:
        number = ticket_numbers(db, viewer.workspace_id, [conversation]).get(conversation.ticket_id)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This conversation was already passed to the support team as ticket #{number}.",
        )
    messages, _sources = messages_with_sources(db, viewer.workspace_id, conversation.id)

    ticket = open_ticket(db, viewer, viewer.customer_id, conversation.title[:200], "MEDIUM", payload.message)
    db.add(TicketMessage(
        id=uuid4(),
        workspace_id=viewer.workspace_id,
        ticket_id=ticket.id,
        sender_type="SYSTEM",
        sender_user_id=None,
        # Staff only: the customer already has the conversation.
        visibility="INTERNAL",
        body=transcript(messages),
        created_at=datetime.now(UTC) + timedelta(microseconds=1),
    ))
    conversation.ticket_id = ticket.id
    number = ticket.number
    db.commit()
    return HandoverResponse(conversation_id=conversation_id, ticket_number=number)
