"""Who is looking at tickets, and what they may see."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceAccess
from app.models.profile import Profile
from app.models.support import Customer, Ticket
from app.schemas.ticket import TicketPerson

STAFF_ROLES = ("OWNER", "ADMIN", "AGENT")
MANAGER_ROLES = ("OWNER", "ADMIN")


@dataclass(frozen=True)
class Viewer:
    access: WorkspaceAccess
    # Set only for the CUSTOMER role: their own customer record, if one exists.
    customer_id: UUID | None

    @property
    def user_id(self) -> UUID:
        return self.access.membership.user_id

    @property
    def workspace_id(self) -> UUID:
        return self.access.workspace.id

    @property
    def role(self) -> str:
        return self.access.membership.role

    @property
    def is_staff(self) -> bool:
        return self.role in STAFF_ROLES

    @property
    def is_manager(self) -> bool:
        return self.role in MANAGER_ROLES

    def person(self, profile: Profile | None) -> TicketPerson | None:
        """Customers see the support team's names but not their email addresses."""
        if profile is None:
            return None
        email = profile.email if self.is_staff or profile.id == self.user_id else None
        return TicketPerson(id=profile.id, name=profile.full_name, email=email)


def _own_customer(db: Session, access: WorkspaceAccess, *, create: bool) -> UUID | None:
    """The customer record of a signed-in customer, linking or creating it if needed.

    A record is linked by the verified email the person joined with; customers
    join a workspace only through an invitation sent to that email.
    """
    workspace_id, user_id = access.workspace.id, access.membership.user_id
    linked = db.scalar(
        select(Customer.id).where(Customer.workspace_id == workspace_id, Customer.profile_id == user_id)
    )
    if linked is not None:
        return linked

    profile = db.get(Profile, user_id)
    if profile is None or not profile.email:
        return None
    by_email = db.scalar(
        select(Customer).where(Customer.workspace_id == workspace_id, Customer.email == profile.email)
    )
    if by_email is not None:
        if by_email.profile_id is not None:
            # The record belongs to another account; staff must sort this out.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Your customer record is linked to another account. Contact the support team.",
            )
        by_email.profile_id = user_id
    elif create:
        db.add(Customer(
            id=uuid4(),
            workspace_id=workspace_id,
            name=(profile.full_name or profile.email.split("@")[0])[:120],
            email=profile.email,
            profile_id=user_id,
        ))
    else:
        return None
    try:
        db.commit()
    except IntegrityError:
        # Another request linked or created it at the same moment.
        db.rollback()
    return db.scalar(
        select(Customer.id).where(Customer.workspace_id == workspace_id, Customer.profile_id == user_id)
    )


def get_viewer(db: Session, access: WorkspaceAccess, *, create_customer: bool = False) -> Viewer:
    if access.membership.role in STAFF_ROLES:
        return Viewer(access=access, customer_id=None)
    return Viewer(access=access, customer_id=_own_customer(db, access, create=create_customer))


def require_staff(viewer: Viewer) -> None:
    if not viewer.is_staff:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your workspace role cannot perform this action",
        )


def find_ticket(db: Session, viewer: Viewer, number: int, *, lock: bool = False) -> Ticket:
    """A ticket the viewer may see, optionally locked for an update."""
    query = select(Ticket).where(Ticket.workspace_id == viewer.workspace_id, Ticket.number == number)
    if not viewer.is_staff:
        # A customer without a record has no tickets; None matches nothing.
        query = query.where(Ticket.customer_id == viewer.customer_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    ticket = db.scalar(query)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return ticket
