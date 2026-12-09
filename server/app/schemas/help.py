"""The customer help assistant: what customers send and what they see.

Customers see less than staff do: only the documents an answer cites (title and
place, no excerpts or scores), and no internal ids beyond their own conversation.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.ai import MAX_QUESTION_CHARS
from app.schemas.assistant import FeedbackResponse, ReplyOutcome
from app.schemas.ticket import MAX_MESSAGE_LENGTH


def _required(value: str, what: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{what} cannot be blank")
    return value


class HelpAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(max_length=MAX_QUESTION_CHARS)
    conversation_id: UUID | None = None

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        return _required(value, "Question")


class HelpSource(BaseModel):
    rank: int
    document_title: str
    location: dict[str, Any]


class HelpMessage(BaseModel):
    id: UUID
    role: Literal["USER", "ASSISTANT"]
    content: str
    outcome: ReplyOutcome | None
    created_at: datetime
    # Only the documents the answer cites.
    sources: list[HelpSource]
    # The customer's own rating of this answer, when they gave one.
    feedback: FeedbackResponse | None = None


class HelpAskResponse(BaseModel):
    conversation_id: UUID
    question: HelpMessage
    answer: HelpMessage
    # True when the reply suggests passing the conversation to the support team.
    handover_offered: bool
    # Set once the conversation has been passed to the team.
    ticket_number: int | None


class HelpConversationSummary(BaseModel):
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime
    ticket_number: int | None


class HelpConversationList(BaseModel):
    items: list[HelpConversationSummary]


class HelpConversationDetail(HelpConversationSummary):
    messages: list[HelpMessage]
    handover_offered: bool


class HandoverRequest(BaseModel):
    """What the customer wants the support team to know; it becomes the ticket's first message."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(max_length=MAX_MESSAGE_LENGTH)

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        return _required(value, "Message")


class HandoverResponse(BaseModel):
    conversation_id: UUID
    ticket_number: int
