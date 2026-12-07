from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.customer import CustomerResponse

TicketStatus = Literal["OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER", "RESOLVED", "CLOSED"]
TicketPriority = Literal["LOW", "MEDIUM", "HIGH", "URGENT"]


class TicketCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: UUID
    subject: str = Field(max_length=200)
    priority: TicketPriority = "MEDIUM"

    @field_validator("subject")
    @classmethod
    def subject_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Subject cannot be blank")
        return value


class TicketCustomer(BaseModel):
    id: UUID
    name: str
    email: str


class TicketPerson(BaseModel):
    id: UUID
    name: str | None
    email: str | None


class TicketResponse(BaseModel):
    id: UUID
    number: int
    subject: str
    status: TicketStatus
    priority: TicketPriority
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
