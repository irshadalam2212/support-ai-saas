"""Support tickets: listing, creating, and viewing. Replies and changes come later."""

import re
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy import and_, case, column, func, or_, select, table, update
from sqlalchemy.orm import Session, aliased

from app.api.deps import WorkspaceAccess, require_workspace_scope
from app.db.session import get_db
from app.models.profile import Profile
from app.models.support import Customer, Ticket, TicketEvent
from app.schemas.customer import CustomerResponse
from app.schemas.ticket import (
    TicketCreateRequest,
    TicketCustomer,
    TicketDetailResponse,
    TicketListResponse,
    TicketPerson,
    TicketPriority,
    TicketResponse,
    TicketStatus,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/tickets", tags=["tickets"])

# Customers get their own view of their tickets in a later step.
staff_access = require_workspace_scope("OWNER", "ADMIN", "AGENT")

# The counter is not mapped on the Workspace model; only ticket numbering uses it.
_workspace_counter = table(
    "workspaces", column("id"), column("last_ticket_number"), schema="public"
)

Assignee = aliased(Profile, name="assignee")
_PRIORITY_RANK = case(
    {"URGENT": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}, value=Ticket.priority, else_=4
)

TicketSort = Literal["-updated_at", "-created_at", "created_at", "priority"]
SORT_ORDERS = {
    "-updated_at": (Ticket.updated_at.desc(), Ticket.number.desc()),
    "-created_at": (Ticket.number.desc(),),
    "created_at": (Ticket.number.asc(),),
    "priority": (_PRIORITY_RANK, Ticket.updated_at.desc(), Ticket.number.desc()),
}
_ASSIGNEE_FILTER = re.compile(r"me|unassigned|[0-9a-fA-F-]{36}")


def _person(profile: Profile | None) -> TicketPerson | None:
    if profile is None:
        return None
    return TicketPerson(id=profile.id, name=profile.full_name, email=profile.email)


def _summary(ticket: Ticket, customer: Customer, assignee: Profile | None) -> TicketResponse:
    return TicketResponse(
        id=ticket.id,
        number=ticket.number,
        subject=ticket.subject,
        status=ticket.status,
        priority=ticket.priority,
        customer=TicketCustomer(id=customer.id, name=customer.name, email=customer.email),
        assignee=_person(assignee),
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        last_message_at=ticket.last_message_at,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
    )


def _with_people(workspace_id: UUID):
    """Tickets with their customer and, when assigned, the assignee's profile."""
    return (
        select(Ticket, Customer, Assignee)
        .join(Customer, and_(Customer.workspace_id == Ticket.workspace_id, Customer.id == Ticket.customer_id))
        .outerjoin(Assignee, Assignee.id == Ticket.assignee_id)
        .where(Ticket.workspace_id == workspace_id)
    )


def _detail(db: Session, workspace_id: UUID, number: int) -> TicketDetailResponse:
    row = db.execute(_with_people(workspace_id).where(Ticket.number == number)).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    ticket, customer, assignee = row
    creator = db.get(Profile, ticket.created_by) if ticket.created_by else None
    summary = _summary(ticket, customer, assignee).model_dump(exclude={"customer"})
    return TicketDetailResponse(
        **summary,
        customer=CustomerResponse.model_validate(customer),
        created_by=_person(creator),
    )


@router.get("", response_model=TicketListResponse, summary="Search, filter, and list tickets")
def list_tickets(
    q: str = Query(default="", max_length=200, description="Ticket number, subject, or customer name or email"),
    status_filter: list[TicketStatus] = Query(default=[], alias="status"),
    priority: list[TicketPriority] = Query(default=[]),
    assignee: str | None = Query(default=None, description="me, unassigned, or a user ID"),
    customer_id: UUID | None = None,
    sort: TicketSort = "-updated_at",
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=25, ge=1, le=100),
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> TicketListResponse:
    conditions = []
    term = q.strip()
    if term:
        lowered = term.lower()
        matches = [
            func.lower(Ticket.subject).contains(lowered, autoescape=True),
            func.lower(Customer.name).contains(lowered, autoescape=True),
            func.lower(Customer.email).contains(lowered, autoescape=True),
        ]
        number = term.removeprefix("#")
        if number.isdigit() and len(number) <= 9:
            matches.append(Ticket.number == int(number))
        conditions.append(or_(*matches))
    if status_filter:
        conditions.append(Ticket.status.in_(status_filter))
    if priority:
        conditions.append(Ticket.priority.in_(priority))
    if assignee is not None:
        if not _ASSIGNEE_FILTER.fullmatch(assignee):
            raise HTTPException(status_code=422, detail="assignee must be me, unassigned, or a user ID")
        if assignee == "unassigned":
            conditions.append(Ticket.assignee_id.is_(None))
        else:
            target = access.membership.user_id if assignee == "me" else UUID(assignee)
            conditions.append(Ticket.assignee_id == target)
    if customer_id is not None:
        conditions.append(Ticket.customer_id == customer_id)

    base = _with_people(access.workspace.id).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.execute(
        base.order_by(*SORT_ORDERS[sort]).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return TicketListResponse(
        items=[_summary(*row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Open a ticket for a customer",
)
def create_ticket(
    payload: TicketCreateRequest,
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    workspace_id = access.workspace.id
    customer = db.scalar(
        select(Customer).where(Customer.workspace_id == workspace_id, Customer.id == payload.customer_id)
    )
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")

    # Updating the counter locks the workspace row until commit, so numbers never repeat.
    number = db.execute(
        update(_workspace_counter)
        .where(_workspace_counter.c.id == workspace_id)
        .values(last_ticket_number=_workspace_counter.c.last_ticket_number + 1)
        .returning(_workspace_counter.c.last_ticket_number)
    ).scalar_one()

    ticket_id = uuid4()
    db.add(Ticket(
        id=ticket_id,
        workspace_id=workspace_id,
        number=number,
        customer_id=customer.id,
        subject=payload.subject,
        status="OPEN",
        priority=payload.priority,
        created_by=access.membership.user_id,
    ))
    db.flush()
    db.add(TicketEvent(
        id=uuid4(),
        workspace_id=workspace_id,
        ticket_id=ticket_id,
        actor_id=access.membership.user_id,
        event_type="CREATED",
        new_value="OPEN",
    ))
    db.commit()
    return _detail(db, workspace_id, number)


@router.get("/{ticket_number}", response_model=TicketDetailResponse, summary="Get a ticket by its number")
def get_ticket(
    ticket_number: int = Path(ge=1, le=2_147_483_647),
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    return _detail(db, access.workspace.id, ticket_number)
