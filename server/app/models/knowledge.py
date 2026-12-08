"""Knowledge base documents and the sections prepared from them.

Both tables belong to one workspace. Each section's embedding (migration 0008)
records the model that made it, so vectors from different models are never mixed.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.vector import Vector

from app.db.base import Base

EMBEDDING_DIMENSIONS = 768  # fixed by migration 0008; changing it needs a new migration
SOURCE_STATUSES = ("PENDING", "PROCESSING", "READY", "FAILED")
SOURCE_MIME_TYPES = ("application/pdf", "text/plain", "text/markdown")
# INTERNAL: used only for the support team. CUSTOMERS: also used to answer customers.
SOURCE_VISIBILITIES = ("INTERNAL", "CUSTOMERS")
MAX_SOURCE_BYTES = 5 * 1024 * 1024


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


class KnowledgeSource(Base):
    """One uploaded file. The file itself lives in private Supabase Storage."""

    __tablename__ = "knowledge_sources"
    __table_args__ = (
        CheckConstraint(_one_of("status", SOURCE_STATUSES), name="ck_knowledge_sources_status"),
        CheckConstraint(_one_of("mime_type", SOURCE_MIME_TYPES), name="ck_knowledge_sources_mime_type"),
        CheckConstraint(
            f"size_bytes > 0 AND size_bytes <= {MAX_SOURCE_BYTES}", name="ck_knowledge_sources_size"
        ),
        CheckConstraint("length(btrim(title)) > 0", name="ck_knowledge_sources_title_nonempty"),
        CheckConstraint("length(content_sha256) = 64", name="ck_knowledge_sources_sha256"),
        CheckConstraint("chunk_count IS NULL OR chunk_count >= 0", name="ck_knowledge_sources_chunk_count"),
        CheckConstraint("attempts >= 0", name="ck_knowledge_sources_attempts"),
        CheckConstraint(_one_of("visibility", SOURCE_VISIBILITIES), name="ck_knowledge_sources_visibility"),
        UniqueConstraint("workspace_id", "id", name="uq_knowledge_sources_workspace_id"),
        # The same file cannot be uploaded twice to one workspace.
        UniqueConstraint("workspace_id", "content_sha256", name="uq_knowledge_sources_workspace_sha256"),
        UniqueConstraint("storage_path", name="uq_knowledge_sources_storage_path"),
        Index("ix_knowledge_sources_workspace_created", "workspace_id", "created_at"),
        Index("ix_knowledge_sources_workspace_status", "workspace_id", "status"),
        {"schema": "public"},
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("public.workspaces.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="PENDING")
    visibility: Mapped[str] = mapped_column(String(10), nullable=False, server_default="INTERNAL")
    error_message: Mapped[str | None] = mapped_column(String(500))
    chunk_count: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    uploaded_by: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("public.profiles.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentChunk(Base):
    """One section of a document's text, in order. Replaced as a whole on reprocessing."""

    __tablename__ = "document_chunks"
    __table_args__ = (
        CheckConstraint("chunk_index >= 0", name="ck_document_chunks_index"),
        CheckConstraint("length(btrim(content)) > 0", name="ck_document_chunks_content_nonempty"),
        # Includes workspace_id, so a section can never belong to another workspace's document.
        ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["public.knowledge_sources.workspace_id", "public.knowledge_sources.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("source_id", "chunk_index", name="uq_document_chunks_source_index"),
        UniqueConstraint("workspace_id", "id", name="uq_document_chunks_workspace_id"),
        # A vector is always stored with the name of the model that made it.
        CheckConstraint("(embedding IS NULL) = (embedding_model IS NULL)", name="ck_document_chunks_embedding_model"),
        Index("ix_document_chunks_workspace_source", "workspace_id", "source_id"),
        {"schema": "public"},
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    source_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # "metadata" is reserved on SQLAlchemy models, so the attribute has another name.
    chunk_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON().with_variant(JSONB(), "postgresql"), nullable=False, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # Loaded only when asked for: 768 numbers per section are rarely needed.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS), deferred=True)
    embedding_model: Mapped[str | None] = mapped_column(String(100), deferred=True)
