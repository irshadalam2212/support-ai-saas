"""What the ticket AI tools return to the support team. Staff only."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from app.schemas.ticket import TicketCategory, TicketPriority


class TicketSummaryResponse(BaseModel):
    # Null until someone asks for a summary.
    summary: str | None
    generated_at: datetime | None
    # True when messages have been added since the summary was written.
    stale: bool


class SuggestedSource(BaseModel):
    rank: int
    document_title: str
    location: dict[str, Any]
    # Whether the draft used this document.
    used: bool


class ReplySuggestionResponse(BaseModel):
    draft: str
    # False when no document backs the draft, so facts in it need checking before it is sent.
    grounded: bool
    sources: list[SuggestedSource]


class SuggestedAssignee(BaseModel):
    id: UUID
    name: str | None
    email: str | None
    open_tickets: int
    # Agents can assign tickets only to themselves.
    can_assign: bool


class ClassificationResponse(BaseModel):
    priority: TicketPriority | None
    category: TicketCategory | None
    suggested_at: datetime | None
    # What the ticket has now, so the page can tell whether a suggestion still differs.
    current_priority: TicketPriority
    current_category: TicketCategory | None
    # The least busy team member, only while the ticket is unassigned. Not from the AI.
    assignee: SuggestedAssignee | None
