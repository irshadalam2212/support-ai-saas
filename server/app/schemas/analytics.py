"""Workspace analytics for the support team. The AI section is for owners and admins only."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.schemas.assistant import FeedbackRating, ReplyOutcome
from app.schemas.ticket import TicketCategory, TicketPriority, TicketStatus

Days = Literal[7, 30, 90]


class Period(BaseModel):
    days: Days
    start: datetime
    end: datetime


class TicketDay(BaseModel):
    date: date
    created: int
    resolved: int


class TicketTotals(BaseModel):
    created: int
    resolved: int
    # Tickets open right now, whenever they were created.
    open_now: int
    by_status: dict[TicketStatus, int]
    # Of the tickets created in the period.
    by_priority: dict[TicketPriority, int]
    by_category: dict[TicketCategory, int]
    uncategorised: int
    # Hours from a ticket being opened to the team's first public reply, for tickets opened in the period.
    avg_first_response_hours: float | None
    answered: int
    # Hours from opening to resolving, for tickets resolved in the period.
    avg_resolution_hours: float | None
    daily: list[TicketDay]


class AgentLoad(BaseModel):
    user_id: UUID
    name: str | None
    email: str | None
    open: int
    resolved: int


class OutcomeCount(BaseModel):
    audience: Literal["STAFF", "CUSTOMER"]
    outcome: ReplyOutcome
    count: int


class FeedbackCount(BaseModel):
    audience: Literal["STAFF", "CUSTOMER"]
    rating: FeedbackRating
    count: int


class AIDay(BaseModel):
    date: date
    staff: int
    customer: int


class AIUsage(BaseModel):
    questions_staff: int
    questions_customer: int
    daily: list[AIDay]
    outcomes: list[OutcomeCount]
    feedback: list[FeedbackCount]
    # Customer conversations passed to the team as tickets.
    handovers: int
    tool_requests: int
    summaries: int
    reply_suggestions: int
    classifications: int
    model_calls: int
    input_tokens: int
    output_tokens: int


class AnalyticsResponse(BaseModel):
    period: Period
    tickets: TicketTotals
    agents: list[AgentLoad]
    # Null for agents.
    ai: AIUsage | None
