from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.schemas.ticket import TicketPerson

SourceStatus = Literal["PENDING", "PROCESSING", "READY", "FAILED"]


class KnowledgeSourceResponse(BaseModel):
    id: UUID
    title: str
    file_name: str
    mime_type: str
    size_bytes: int
    status: SourceStatus
    error_message: str | None
    chunk_count: int | None
    uploaded_by: TicketPerson | None
    created_at: datetime
    updated_at: datetime
    processed_at: datetime | None


class KnowledgeSourceListResponse(BaseModel):
    items: list[KnowledgeSourceResponse]
    total: int
    page: int
    page_size: int


class DownloadLinkResponse(BaseModel):
    url: str
    expires_in: int
