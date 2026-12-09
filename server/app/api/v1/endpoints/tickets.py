"""Support tickets: listing, opening, viewing, and changing status, priority, and assignee.

Staff see every ticket in the workspace. Customers see only their own.
"""

import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy import and_, case, column, func, or_, select, table, update
from sqlalchemy.orm import Session, aliased

from app.api.deps import WorkspaceAccess, require_workspace_scope
from app.db.session import get_db
from app.models.profile import Profile
from app.models.support import Customer, Ticket, TicketEvent, TicketMessage
from app.models.workspace import WorkspaceMember
from app.schemas.customer import CustomerResponse
from app.schemas.ticket import (
    StaffMember,
    TicketCreateRequest,
    TicketCustomer,
    TicketDetailResponse,
    TicketListResponse,
    TicketPriority,
    TicketResponse,
    TicketStatus,
    TicketUpdateRequest,
)
from app.services.tickets import STAFF_ROLES, Viewer, find_ticket, get_viewer, require_staff

router = APIRouter(prefix="/workspaces/{workspace_id}/tickets", tags=["tickets"])
assignees_router = APIRouter(prefix="/workspaces/{workspace_id}/assignees", tags=["tickets"])

any_member = require_workspace_scope("OWNER", "ADMIN", "AGENT", "CUSTOMER")
staff_access = require_workspace_scope(*STAFF_ROLES)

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
_OPEN_AGAIN = ("OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER")


def _summary(viewer: Viewer, ticket: Ticket, customer: Customer, assignee: Profile | None) -> TicketResponse:
    return TicketResponse(
        id=ticket.id,
        number=ticket.number,
        subject=ticket.subject,
        status=ticket.status,
        priority=ticket.priority,
        # The team's own triage label: customers do not see it.
        category=ticket.category if viewer.is_staff else None,
        customer=TicketCustomer(id=customer.id, name=customer.name, email=customer.email),
        assignee=viewer.person(assignee),
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        last_message_at=ticket.last_message_at,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
    )


def _with_people(viewer: Viewer):
    """The viewer's tickets with their customer and, when assigned, the assignee's profile."""
    query = (
        select(Ticket, Customer, Assignee)
        .join(Customer, and_(Customer.workspace_id == Ticket.workspace_id, Customer.id == Ticket.customer_id))
        .outerjoin(Assignee, Assignee.id == Ticket.assignee_id)
        .where(Ticket.workspace_id == viewer.workspace_id)
    )
    if not viewer.is_staff:
        query = query.where(Ticket.customer_id == viewer.customer_id)
    return query


def ticket_detail(db: Session, viewer: Viewer, number: int) -> TicketDetailResponse:
    row = db.execute(_with_people(viewer).where(Ticket.number == number)).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    ticket, customer, assignee = row
    creator = db.get(Profile, ticket.created_by) if ticket.created_by else None
    summary = _summary(viewer, ticket, customer, assignee).model_dump(exclude={"customer"})
    return TicketDetailResponse(
        **summary,
        customer=CustomerResponse.model_validate(customer),
        created_by=viewer.person(creator),
    )


def _record(db: Session, viewer: Viewer, ticket: Ticket, event_type: str, old: str | None, new: str | None) -> None:
    db.add(TicketEvent(
        id=uuid4(),
        workspace_id=viewer.workspace_id,
        ticket_id=ticket.id,
        actor_id=viewer.user_id,
        event_type=event_type,
        old_value=old,
        new_value=new,
        # Exact time from here keeps several changes in one request in order.
        created_at=datetime.now(UTC),
    ))


def set_status(db: Session, viewer: Viewer, ticket: Ticket, new_status: str) -> None:
    """Change the status, keep the resolved and closed times in step, and record it."""
    old_status = ticket.status
    if new_status == old_status:
        return
    now = datetime.now(UTC)
    ticket.status = new_status
    if new_status == "RESOLVED":
        ticket.resolved_at = now
    elif new_status in _OPEN_AGAIN:
        ticket.resolved_at = None
    ticket.closed_at = now if new_status == "CLOSED" else None
    _record(db, viewer, ticket, "STATUS_CHANGED", old_status, new_status)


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
    access: WorkspaceAccess = Depends(any_member),
    db: Session = Depends(get_db),
) -> TicketListResponse:
    viewer = get_viewer(db, access)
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
            target = viewer.user_id if assignee == "me" else UUID(assignee)
            conditions.append(Ticket.assignee_id == target)
    if customer_id is not None:
        conditions.append(Ticket.customer_id == customer_id)

    base = _with_people(viewer).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.execute(
        base.order_by(*SORT_ORDERS[sort]).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return TicketListResponse(
        items=[_summary(viewer, *row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Open a ticket (staff for a customer, or a customer for themselves)",
)
def create_ticket(
    payload: TicketCreateRequest,
    access: WorkspaceAccess = Depends(any_member),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    is_staff = access.membership.role in STAFF_ROLES
    if is_staff and (payload.customer_id is None or payload.message is not None):
        raise HTTPException(status_code=422, detail="Staff choose a customer_id and add messages afterwards")
    if not is_staff and (
        payload.customer_id is not None or payload.message is None or "priority" in payload.model_fields_set
    ):
        raise HTTPException(status_code=422, detail="Describe your request in message; customer and priority are set for you")

    viewer = get_viewer(db, access, create_customer=True)
    customer_id = payload.customer_id if is_staff else viewer.customer_id
    ticket = open_ticket(db, viewer, customer_id, payload.subject, payload.priority, payload.message)
    db.commit()
    return ticket_detail(db, viewer, ticket.number)


def open_ticket(
    db: Session, viewer: Viewer, customer_id: UUID | None, subject: str, priority: str, message: str | None,
) -> Ticket:
    """A new OPEN ticket for a customer in the viewer's workspace, with its first message if given.

    Customers' messages are PUBLIC and sent as themselves. Nothing is committed.
    """
    customer = db.scalar(
        select(Customer).where(Customer.workspace_id == viewer.workspace_id, Customer.id == customer_id)
    )
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")

    # Updating the counter locks the workspace row until commit, so numbers never repeat.
    number = db.execute(
        update(_workspace_counter)
        .where(_workspace_counter.c.id == viewer.workspace_id)
        .values(last_ticket_number=_workspace_counter.c.last_ticket_number + 1)
        .returning(_workspace_counter.c.last_ticket_number)
    ).scalar_one()

    ticket = Ticket(
        id=uuid4(),
        workspace_id=viewer.workspace_id,
        number=number,
        customer_id=customer.id,
        subject=subject,
        status="OPEN",
        priority=priority,
        created_by=viewer.user_id,
    )
    db.add(ticket)
    db.flush()
    _record(db, viewer, ticket, "CREATED", None, "OPEN")
    if message is not None:
        db.add(TicketMessage(
            id=uuid4(),
            workspace_id=viewer.workspace_id,
            ticket_id=ticket.id,
            sender_type="CUSTOMER",
            sender_user_id=viewer.user_id,
            visibility="PUBLIC",
            body=message,
            created_at=datetime.now(UTC),
        ))
        ticket.last_message_at = datetime.now(UTC)
    return ticket


@router.get("/{ticket_number}", response_model=TicketDetailResponse, summary="Get a ticket by its number")
def get_ticket(
    ticket_number: int = Path(ge=1, le=2_147_483_647),
    access: WorkspaceAccess = Depends(any_member),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    return ticket_detail(db, get_viewer(db, access), ticket_number)


@router.patch("/{ticket_number}", response_model=TicketDetailResponse, summary="Change status, priority, category, or assignee (staff)")
def update_ticket(
    payload: TicketUpdateRequest,
    ticket_number: int = Path(ge=1, le=2_147_483_647),
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    viewer = get_viewer(db, access)
    require_staff(viewer)
    ticket = find_ticket(db, viewer, ticket_number, lock=True)
    changes = payload.model_fields_set

    if "status" in changes and payload.status != ticket.status:
        if ticket.status == "CLOSED" and not viewer.is_manager:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only owners and admins can reopen a closed ticket",
            )
        set_status(db, viewer, ticket, payload.status)

    if "priority" in changes and payload.priority != ticket.priority:
        _record(db, viewer, ticket, "PRIORITY_CHANGED", ticket.priority, payload.priority)
        ticket.priority = payload.priority

    if "category" in changes and payload.category != ticket.category:
        _record(db, viewer, ticket, "CATEGORY_CHANGED", ticket.category, payload.category)
        ticket.category = payload.category

    if "assignee_id" in changes and payload.assignee_id != ticket.assignee_id:
        new = payload.assignee_id
        if not viewer.is_manager:
            taking_it = new == viewer.user_id
            dropping_own = new is None and ticket.assignee_id == viewer.user_id
            if not (taking_it or dropping_own):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Agents can only assign tickets to themselves",
                )
        if new is not None:
            role = db.scalar(
                select(WorkspaceMember.role).where(
                    WorkspaceMember.workspace_id == viewer.workspace_id, WorkspaceMember.user_id == new
                )
            )
            if role not in STAFF_ROLES:
                raise HTTPException(status_code=422, detail="Choose a member of the support team")
        _record(
            db, viewer, ticket, "ASSIGNEE_CHANGED",
            str(ticket.assignee_id) if ticket.assignee_id else None, str(new) if new else None,
        )
        ticket.assignee_id = new

    db.commit()
    return ticket_detail(db, viewer, ticket_number)


@assignees_router.get("", response_model=list[StaffMember], summary="People tickets can be assigned to (staff)")
def list_assignees(
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> list[StaffMember]:
    rows = db.execute(
        select(WorkspaceMember.role, Profile)
        .join(Profile, Profile.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == access.workspace.id, WorkspaceMember.role.in_(STAFF_ROLES))
        .order_by(func.lower(func.coalesce(Profile.full_name, Profile.email)), Profile.id)
    ).all()
    return [StaffMember(id=p.id, name=p.full_name, email=p.email, role=role) for role, p in rows]
