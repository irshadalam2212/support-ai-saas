"""Replies, internal notes, and history of one ticket.

Customers see and write only public replies. Internal notes never leave the team.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceAccess
from app.api.v1.endpoints.tickets import any_member, set_status, staff_access
from app.db.session import get_db
from app.models.profile import Profile
from app.models.support import TicketEvent, TicketMessage
from app.schemas.ticket import TicketEventResponse, TicketMessageCreateRequest, TicketMessageResponse
from app.services.tickets import Viewer, find_ticket, get_viewer

router = APIRouter(prefix="/workspaces/{workspace_id}/tickets/{ticket_number}", tags=["tickets"])

TicketNumber = Path(ge=1, le=2_147_483_647)
_REOPENED_BY_CUSTOMER = ("WAITING_FOR_CUSTOMER", "RESOLVED")


def _profiles(db: Session, ids: set[UUID]) -> dict[UUID, Profile]:
    if not ids:
        return {}
    return {profile.id: profile for profile in db.scalars(select(Profile).where(Profile.id.in_(ids)))}


def _message(viewer: Viewer, message: TicketMessage, people: dict[UUID, Profile]) -> TicketMessageResponse:
    return TicketMessageResponse(
        id=message.id,
        sender_type=message.sender_type,
        sender=viewer.person(people.get(message.sender_user_id)),
        visibility=message.visibility,
        body=message.body,
        created_at=message.created_at,
    )


@router.get("/messages", response_model=list[TicketMessageResponse], summary="A ticket's conversation")
def list_messages(
    ticket_number: int = TicketNumber,
    access: WorkspaceAccess = Depends(any_member),
    db: Session = Depends(get_db),
) -> list[TicketMessageResponse]:
    viewer = get_viewer(db, access)
    ticket = find_ticket(db, viewer, ticket_number)
    query = select(TicketMessage).where(
        TicketMessage.workspace_id == viewer.workspace_id, TicketMessage.ticket_id == ticket.id
    )
    if not viewer.is_staff:
        query = query.where(TicketMessage.visibility == "PUBLIC")
    messages = db.scalars(query.order_by(TicketMessage.created_at, TicketMessage.id)).all()
    people = _profiles(db, {m.sender_user_id for m in messages if m.sender_user_id})
    return [_message(viewer, message, people) for message in messages]


@router.post(
    "/messages",
    response_model=TicketMessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Reply to the customer, or add an internal note (staff)",
)
def create_message(
    payload: TicketMessageCreateRequest,
    ticket_number: int = TicketNumber,
    access: WorkspaceAccess = Depends(any_member),
    db: Session = Depends(get_db),
) -> TicketMessageResponse:
    viewer = get_viewer(db, access)
    if viewer.is_staff and payload.visibility is None:
        raise HTTPException(status_code=422, detail="Choose PUBLIC for a reply or INTERNAL for a note")
    if not viewer.is_staff and payload.visibility == "INTERNAL":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Customers cannot add internal notes")
    visibility = payload.visibility or "PUBLIC"

    ticket = find_ticket(db, viewer, ticket_number, lock=True)
    if ticket.status == "CLOSED" and visibility == "PUBLIC":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This ticket is closed. Reopen it to reply." if viewer.is_staff else "This request is closed.",
        )

    message = TicketMessage(
        id=uuid4(),
        workspace_id=viewer.workspace_id,
        ticket_id=ticket.id,
        sender_type="AGENT" if viewer.is_staff else "CUSTOMER",
        sender_user_id=viewer.user_id,
        visibility=visibility,
        body=payload.body,
        created_at=datetime.now(UTC),
    )
    db.add(message)
    if visibility == "PUBLIC":
        ticket.last_message_at = datetime.now(UTC)
    else:
        # A note still counts as activity on the ticket.
        ticket.updated_at = datetime.now(UTC)
    if not viewer.is_staff and ticket.status in _REOPENED_BY_CUSTOMER:
        # The customer answered or came back, so the ticket needs attention again.
        set_status(db, viewer, ticket, "OPEN")
    db.commit()
    db.refresh(message)
    return _message(viewer, message, _profiles(db, {viewer.user_id}))


@router.get("/events", response_model=list[TicketEventResponse], summary="A ticket's history (staff)")
def list_events(
    ticket_number: int = TicketNumber,
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> list[TicketEventResponse]:
    viewer = get_viewer(db, access)
    ticket = find_ticket(db, viewer, ticket_number)
    events = db.scalars(
        select(TicketEvent)
        .where(TicketEvent.workspace_id == viewer.workspace_id, TicketEvent.ticket_id == ticket.id)
        .order_by(TicketEvent.created_at, TicketEvent.id)
    ).all()

    def assignee_ids(event: TicketEvent):
        if event.event_type != "ASSIGNEE_CHANGED":
            return []
        return [UUID(value) for value in (event.old_value, event.new_value) if value]

    people = _profiles(db, {e.actor_id for e in events if e.actor_id} | {i for e in events for i in assignee_ids(e)})

    def assignee(value: str | None):
        return viewer.person(people.get(UUID(value))) if value else None

    return [
        TicketEventResponse(
            id=event.id,
            event_type=event.event_type,
            actor=viewer.person(people.get(event.actor_id)),
            old_value=event.old_value,
            new_value=event.new_value,
            old_assignee=assignee(event.old_value) if event.event_type == "ASSIGNEE_CHANGED" else None,
            new_assignee=assignee(event.new_value) if event.event_type == "ASSIGNEE_CHANGED" else None,
            created_at=event.created_at,
        )
        for event in events
    ]
