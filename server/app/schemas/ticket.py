from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.customer import CustomerResponse

TicketStatus = Literal["OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER", "RESOLVED", "CLOSED"]
TicketPriority = Literal["LOW", "MEDIUM", "HIGH", "URGENT"]
TicketCategory = Literal["BILLING", "TECHNICAL", "ACCOUNT", "ORDER", "FEEDBACK", "OTHER"]
MessageVisibility = Literal["PUBLIC", "INTERNAL"]
MAX_MESSAGE_LENGTH = 10_000


def _required_text(value: str, label: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{label} cannot be blank")
    return value


class TicketCreateRequest(BaseModel):
    """Staff choose the customer; customers open tickets for themselves with a first message."""

    model_config = ConfigDict(extra="forbid")

    customer_id: UUID | None = None
    subject: str = Field(max_length=200)
    priority: TicketPriority = "MEDIUM"
    message: str | None = Field(default=None, max_length=MAX_MESSAGE_LENGTH)

    @field_validator("subject")
    @classmethod
    def subject_must_not_be_blank(cls, value: str) -> str:
        return _required_text(value, "Subject")

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str | None) -> str | None:
        return None if value is None else _required_text(value, "Message")


class TicketUpdateRequest(BaseModel):
    """Only the fields that are sent change. Send assignee_id or category null to clear them."""

    model_config = ConfigDict(extra="forbid")

    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    assignee_id: UUID | None = None
    category: TicketCategory | None = None

    @model_validator(mode="after")
    def require_a_valid_update(self):
        if not self.model_fields_set:
            raise ValueError("Provide status, priority, assignee_id, or category")
        for field in ("status", "priority"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class TicketMessageCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(max_length=MAX_MESSAGE_LENGTH)
    # Required from staff, so whether a customer can see a message is always a choice.
    visibility: MessageVisibility | None = None

    @field_validator("body")
    @classmethod
    def body_must_not_be_blank(cls, value: str) -> str:
        return _required_text(value, "Message")


class TicketCustomer(BaseModel):
    id: UUID
    name: str
    email: str


class TicketPerson(BaseModel):
    id: UUID
    name: str | None
    email: str | None


class StaffMember(TicketPerson):
    role: Literal["OWNER", "ADMIN", "AGENT"]


class TicketResponse(BaseModel):
    id: UUID
    number: int
    subject: str
    status: TicketStatus
    priority: TicketPriority
    category: TicketCategory | None = None
    customer: TicketCustomer
    assignee: TicketPerson | None
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None


class TicketDetailResponse(TicketResponse):
    customer: CustomerResponse
    created_by: TicketPerson | None


class TicketListResponse(BaseModel):
    items: list[TicketResponse]
    total: int
    page: int
    page_size: int


class TicketMessageResponse(BaseModel):
    id: UUID
    sender_type: Literal["AGENT", "CUSTOMER", "SYSTEM"]
    sender: TicketPerson | None
    visibility: MessageVisibility
    body: str
    created_at: datetime


class TicketEventResponse(BaseModel):
    id: UUID
    event_type: Literal["CREATED", "STATUS_CHANGED", "PRIORITY_CHANGED", "ASSIGNEE_CHANGED", "CATEGORY_CHANGED"]
    actor: TicketPerson | None
    old_value: str | None
    new_value: str | None
    # For assignment changes: the people behind old_value and new_value.
    old_assignee: TicketPerson | None = None
    new_assignee: TicketPerson | None = None
    created_at: datetime
