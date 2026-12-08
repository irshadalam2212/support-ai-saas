"""Preparing one knowledge base document: claim it, read it, split it, embed the
sections, and save them with their vectors.

Safe to run more than once for the same document. Only a PENDING document (or
one stuck in PROCESSING) is claimed, and its sections are replaced as a whole
in one transaction, so a repeated or retried run never leaves duplicates.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.ai.gemini import AIRejected, AIUnavailable, GeminiClient
from app.db.workspace_context import use_workspace
from app.models.ai import AIUsageLog
from app.models.knowledge import EMBEDDING_DIMENSIONS, DocumentChunk, KnowledgeSource
from app.services.knowledge_text import UnreadableDocument, split_document
from app.services.storage import ObjectNotFound, StorageError, SupabaseStorage

logger = logging.getLogger(__name__)

STUCK_AFTER = timedelta(minutes=15)
MISSING_FILE = "The stored file is missing. Delete this document and upload it again."
STORAGE_DOWN = "File storage couldn't be reached. Try again later."
STORAGE_NOT_SET_UP = "File storage isn't set up on the server."
UNEXPECTED = "Something went wrong while preparing this document. Try again."
AI_NOT_SET_UP = "The AI service isn't set up on the server, so the document can't be made searchable."
AI_DOWN = "The AI service is busy or unreachable. Try again later."
WRONG_SIZE = (
    f"The server's EMBEDDING_DIMENSIONS doesn't match the database ({EMBEDDING_DIMENSIONS}). "
    "Fix the setting, then try again."
)

SessionFactory = Callable[[], Session]


class TryAgainLater(Exception):
    """A temporary problem. The document is back to PENDING, ready for another try."""


def _now() -> datetime:
    return datetime.now(UTC)


def _locked(db: Session, workspace_id: UUID, source_id: UUID) -> KnowledgeSource | None:
    use_workspace(db, workspace_id)
    return db.scalar(
        select(KnowledgeSource)
        .where(KnowledgeSource.workspace_id == workspace_id, KnowledgeSource.id == source_id)
        .with_for_update()
    )


def _claim(sessions: SessionFactory, workspace_id: UUID, source_id: UUID) -> tuple[str, str, str] | None:
    """Move the document to PROCESSING. Returns its file location, type, and title, or None if there is nothing to do."""
    with sessions() as db:
        use_workspace(db, workspace_id)
        source = db.scalar(
            select(KnowledgeSource)
            .where(
                KnowledgeSource.workspace_id == workspace_id,
                KnowledgeSource.id == source_id,
                or_(
                    KnowledgeSource.status == "PENDING",
                    # A worker that crashed part-way leaves the document PROCESSING.
                    (KnowledgeSource.status == "PROCESSING")
                    & (KnowledgeSource.processing_started_at < _now() - STUCK_AFTER),
                ),
            )
            .with_for_update(skip_locked=True)
        )
        if source is None:
            return None
        source.status, source.error_message = "PROCESSING", None
        source.processing_started_at = _now()
        source.attempts += 1
        location = (source.storage_path, source.mime_type, source.title)
        db.commit()
        return location


def _finish(sessions: SessionFactory, workspace_id: UUID, source_id: UUID, change: Callable) -> bool:
    """Apply a final change, only if the document still exists and is still ours."""
    with sessions() as db:
        source = _locked(db, workspace_id, source_id)
        if source is None or source.status != "PROCESSING":
            return False
        change(db, source)
        db.commit()
        return True


def mark_failed(sessions: SessionFactory, workspace_id: UUID, source_id: UUID, message: str) -> bool:
    def fail(_db, source):
        source.status, source.error_message = "FAILED", message[:500]

    return _finish(sessions, workspace_id, source_id, fail)


def _release(sessions: SessionFactory, workspace_id: UUID, source_id: UUID) -> None:
    def back_to_pending(_db, source):
        source.status, source.processing_started_at = "PENDING", None

    _finish(sessions, workspace_id, source_id, back_to_pending)


def process_source(
    sessions: SessionFactory,
    storage: SupabaseStorage | None,
    workspace_id: UUID,
    source_id: UUID,
    *,
    embedder: GeminiClient | None,
    last_try: bool = True,
) -> str:
    """Returns READY, FAILED, or SKIPPED. Raises TryAgainLater for temporary problems unless last_try."""
    claimed = _claim(sessions, workspace_id, source_id)
    if claimed is None:
        return "SKIPPED"
    storage_path, mime_type, title = claimed

    def failed(message: str) -> str:
        mark_failed(sessions, workspace_id, source_id, message)
        return "FAILED"

    if storage is None:
        return failed(STORAGE_NOT_SET_UP)
    if embedder is None:
        return failed(AI_NOT_SET_UP)
    if embedder.dimensions != EMBEDDING_DIMENSIONS:
        return failed(WRONG_SIZE)
    try:
        data = storage.download(storage_path)
    except ObjectNotFound:
        return failed(MISSING_FILE)
    except StorageError:
        if last_try:
            return failed(STORAGE_DOWN)
        _release(sessions, workspace_id, source_id)
        raise TryAgainLater from None

    try:
        sections = split_document(mime_type, data)
    except UnreadableDocument as error:
        return failed(str(error))
    except Exception:
        # Logs the error type and place only, never the document's text.
        logger.exception("Unexpected error preparing document %s", source_id)
        return failed(UNEXPECTED)

    try:
        vectors = embedder.embed_documents([section.content for section in sections], title=title)
    except AIRejected as error:
        return failed(str(error))
    except AIUnavailable:
        if last_try:
            return failed(AI_DOWN)
        _release(sessions, workspace_id, source_id)
        raise TryAgainLater from None

    def save(db: Session, source: KnowledgeSource) -> None:
        db.execute(
            delete(DocumentChunk).where(
                DocumentChunk.workspace_id == workspace_id, DocumentChunk.source_id == source_id
            )
        )
        db.add_all(
            DocumentChunk(
                id=uuid4(),
                workspace_id=workspace_id,
                source_id=source_id,
                chunk_index=index,
                content=section.content,
                char_count=len(section.content),
                chunk_metadata=section.metadata,
                embedding=vector,
                embedding_model=embedder.embedding_model,
            )
            for index, (section, vector) in enumerate(zip(sections, vectors, strict=True))
        )
        db.add(AIUsageLog(
            id=uuid4(),
            workspace_id=workspace_id,
            operation="EMBED_DOCUMENT",
            model=embedder.embedding_model,
            item_count=len(sections),
        ))
        source.status, source.error_message = "READY", None
        source.chunk_count, source.processed_at = len(sections), _now()

    # False when the document was deleted or retried while it was being read.
    return "READY" if _finish(sessions, workspace_id, source_id, save) else "SKIPPED"
