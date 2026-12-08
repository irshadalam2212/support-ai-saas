from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.ticket import TicketPerson

SourceStatus = Literal["PENDING", "PROCESSING", "READY", "FAILED"]
# INTERNAL: support team only. CUSTOMERS: also used to answer customers.
SourceVisibility = Literal["INTERNAL", "CUSTOMERS"]


class KnowledgeSourceResponse(BaseModel):
    id: UUID
    title: str
    file_name: str
    mime_type: str
    size_bytes: int
    status: SourceStatus
    visibility: SourceVisibility
    error_message: str | None
    chunk_count: int | None
    uploaded_by: TicketPerson | None
    created_at: datetime
    updated_at: datetime
    processed_at: datetime | None


class KnowledgeSourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visibility: SourceVisibility


class KnowledgeSourceListResponse(BaseModel):
    items: list[KnowledgeSourceResponse]
    total: int
    page: int
    page_size: int


class DownloadLinkResponse(BaseModel):
    url: str
    expires_in: int
