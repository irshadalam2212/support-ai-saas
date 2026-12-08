from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.ai import MAX_QUESTION_CHARS


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(max_length=MAX_QUESTION_CHARS)
    conversation_id: UUID | None = None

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
    created_at: datetime
    sources: list[AnswerSource]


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
