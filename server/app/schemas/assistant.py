from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.ai import MAX_QUESTION_CHARS, MAX_SEARCH_SOURCES

ReplyOutcome = Literal["ANSWERED", "CLARIFY", "NOT_FOUND", "UNVERIFIED", "TICKET_STATUS", "HANDOVER", "CHAT"]


FeedbackRating = Literal["UP", "DOWN"]
FeedbackReason = Literal["INCORRECT", "INCOMPLETE", "NOT_RELEVANT", "OTHER"]


class FeedbackRequest(BaseModel):
    """A thumbs up or down. A reason can be given only with a thumbs down."""

    model_config = ConfigDict(extra="forbid")

    rating: FeedbackRating
    reason: FeedbackReason | None = None

    @model_validator(mode="after")
    def reason_only_with_thumbs_down(self):
        if self.reason is not None and self.rating != "DOWN":
            raise ValueError("A reason can only be given with a thumbs down")
        return self


class FeedbackResponse(BaseModel):
    rating: FeedbackRating
    reason: FeedbackReason | None


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(max_length=MAX_QUESTION_CHARS)
    conversation_id: UUID | None = None
    # Search only these documents; omit to search every Ready document.
    source_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=MAX_SEARCH_SOURCES)

    @field_validator("source_ids")
    @classmethod
    def no_repeats(cls, value: list[UUID] | None) -> list[UUID] | None:
        return list(dict.fromkeys(value)) if value else value

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Ask a question")
        return value


class AnswerSource(BaseModel):
    rank: int
    cited: bool
    similarity: float
    document_title: str
    # Empty once the document has been deleted.
    excerpt: str
    location: dict[str, Any]
    # Null once the document has been deleted; the title and excerpt remain.
    source_id: UUID | None
    chunk_id: UUID | None


class AssistantMessage(BaseModel):
    id: UUID
    role: Literal["USER", "ASSISTANT"]
    content: str
    grounded: bool | None
    # What kind of reply an answer is. Null for questions and for answers from before the agent.
    outcome: ReplyOutcome | None = None
    created_at: datetime
    sources: list[AnswerSource]
    # The signed-in person's own rating of this answer, when they gave one.
    feedback: FeedbackResponse | None = None


class AskResponse(BaseModel):
    conversation_id: UUID
    question: AssistantMessage
    answer: AssistantMessage


class ConversationSummary(BaseModel):
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    items: list[ConversationSummary]


class ConversationDetail(ConversationSummary):
    messages: list[AssistantMessage]
