"""Knowledge base documents: upload, list, inspect, reprocess, download, and delete.

Staff (owners, admins, agents) can view. Only owners and admins can change anything.
Customers have no access.
"""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceAccess, require_workspace_scope
from app.db.session import get_db
from app.models.ai import AIMessageSource
from app.models.knowledge import DocumentChunk, KnowledgeSource
from app.models.profile import Profile
from app.schemas.knowledge import (
    DownloadLinkResponse,
    KnowledgeSourceListResponse,
    KnowledgeSourceResponse,
    KnowledgeSourceUpdate,
    SourceStatus,
)
from app.schemas.ticket import TicketPerson
from app.services.knowledge_queue import Enqueue, QueueUnavailable, get_enqueue
from app.services.knowledge_upload import MAX_REQUEST_BYTES, CheckedUpload, read_upload
from app.services.storage import (
    SIGNED_URL_SECONDS,
    ObjectNotFound,
    StorageError,
    SupabaseStorage,
    get_storage,
    object_path,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces/{workspace_id}/knowledge/sources", tags=["knowledge"])

staff_access = require_workspace_scope("OWNER", "ADMIN", "AGENT")
manager_access = require_workspace_scope("OWNER", "ADMIN")

# A document still processing after this long is treated as stuck and may be retried.
STUCK_AFTER = timedelta(minutes=15)

UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary", "description": "PDF, TXT, or Markdown, up to 5 MB"},
                        "title": {"type": "string", "maxLength": 200},
                        "visibility": {
                            "type": "string",
                            "enum": ["INTERNAL", "CUSTOMERS"],
                            "default": "INTERNAL",
                            "description": "CUSTOMERS lets the assistant use it to answer customers",
                        },
                    },
                }
            }
        },
    }
}


def _response(source: KnowledgeSource, uploader: Profile | None) -> KnowledgeSourceResponse:
    return KnowledgeSourceResponse(
        id=source.id,
        title=source.title,
        file_name=source.file_name,
        mime_type=source.mime_type,
        size_bytes=source.size_bytes,
        status=source.status,
        visibility=source.visibility,
        error_message=source.error_message,
        chunk_count=source.chunk_count,
        uploaded_by=TicketPerson(id=uploader.id, name=uploader.full_name, email=uploader.email) if uploader else None,
        created_at=source.created_at,
        updated_at=source.updated_at,
        processed_at=source.processed_at,
    )


def _with_uploader(db: Session, source: KnowledgeSource) -> KnowledgeSourceResponse:
    db.refresh(source)
    return _response(source, db.get(Profile, source.uploaded_by) if source.uploaded_by else None)


def _get_source(db: Session, workspace_id: UUID, source_id: UUID) -> KnowledgeSource:
    source = db.scalar(
        select(KnowledgeSource).where(KnowledgeSource.workspace_id == workspace_id, KnowledgeSource.id == source_id)
    )
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return source


def _duplicate(title: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"This file is already in the knowledge base as “{title}”.",
    )


def _storage_failed(error: StorageError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error))


def _start_processing(db: Session, source: KnowledgeSource, enqueue: Enqueue) -> None:
    """Hand the document to the worker. If that fails, say so instead of leaving it PENDING."""
    try:
        enqueue(source.workspace_id, source.id)
    except QueueUnavailable as error:
        source.status, source.error_message = "FAILED", str(error)
        db.commit()
    except Exception:
        logger.exception("Could not queue document %s for processing", source.id)
        source.status, source.error_message = "FAILED", "Couldn't start processing. Try again."
        db.commit()


def _is_stuck(source: KnowledgeSource) -> bool:
    started = source.processing_started_at or source.updated_at
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return datetime.now(UTC) - started > STUCK_AFTER


@router.get("", response_model=KnowledgeSourceListResponse, summary="Search and list documents")
def list_sources(
    q: str = Query(default="", max_length=200, description="Part of a title or file name"),
    status_filter: SourceStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=25, ge=1, le=100),
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> KnowledgeSourceListResponse:
    conditions = [KnowledgeSource.workspace_id == access.workspace.id]
    term = q.strip().lower()
    if term:
        # autoescape treats % and _ typed by the user as ordinary characters.
        conditions.append(or_(*(
            func.lower(column).contains(term, autoescape=True)
            for column in (KnowledgeSource.title, KnowledgeSource.file_name)
        )))
    if status_filter:
        conditions.append(KnowledgeSource.status == status_filter)

    total = db.scalar(select(func.count()).select_from(KnowledgeSource).where(*conditions))
    rows = db.execute(
        select(KnowledgeSource, Profile)
        .outerjoin(Profile, Profile.id == KnowledgeSource.uploaded_by)
        .where(*conditions)
        .order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return KnowledgeSourceListResponse(
        items=[_response(source, uploader) for source, uploader in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.patch(
    "/{source_id}",
    response_model=KnowledgeSourceResponse,
    summary="Choose whether customers' answers can use a document (owner or admin)",
)
def update_source(
    source_id: UUID,
    payload: KnowledgeSourceUpdate,
    access: WorkspaceAccess = Depends(manager_access),
    db: Session = Depends(get_db),
) -> KnowledgeSourceResponse:
    source = _get_source(db, access.workspace.id, source_id)
    source.visibility = payload.visibility
    db.commit()
    return _with_uploader(db, source)


@router.post(
    "",
    response_model=KnowledgeSourceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a document (owner or admin)",
    description=f"PDF, TXT, or Markdown up to 5 MB. Requests over {MAX_REQUEST_BYTES} bytes are refused unread.",
    openapi_extra=UPLOAD_BODY,
)
def upload_source(
    access: WorkspaceAccess = Depends(manager_access),
    upload: CheckedUpload = Depends(read_upload),
    storage: SupabaseStorage = Depends(get_storage),
    enqueue: Enqueue = Depends(get_enqueue),
    db: Session = Depends(get_db),
) -> KnowledgeSourceResponse:
    workspace_id = access.workspace.id
    existing = db.scalar(
        select(KnowledgeSource.title).where(
            KnowledgeSource.workspace_id == workspace_id, KnowledgeSource.content_sha256 == upload.sha256
        )
    )
    if existing is not None:
        raise _duplicate(existing)

    source_id = uuid4()
    path = object_path(workspace_id, source_id, upload.file_name)
    # The file is stored first, so a document row never points at a missing file.
    try:
        storage.upload(path, upload.data, upload.mime_type)
    except StorageError as error:
        raise _storage_failed(error) from None

    source = KnowledgeSource(
        id=source_id,
        workspace_id=workspace_id,
        title=upload.title,
        file_name=upload.file_name,
        storage_path=path,
        mime_type=upload.mime_type,
        size_bytes=len(upload.data),
        content_sha256=upload.sha256,
        status="PENDING",
        visibility=upload.visibility,
        uploaded_by=access.membership.user_id,
    )
    db.add(source)
    try:
        db.commit()
    except Exception as error:
        db.rollback()
        _remove_quietly(storage, path)
        if isinstance(error, IntegrityError):
            # The same file was uploaded at the same moment.
            title = db.scalar(
                select(KnowledgeSource.title).where(
                    KnowledgeSource.workspace_id == workspace_id, KnowledgeSource.content_sha256 == upload.sha256
                )
            )
            raise _duplicate(title or upload.title) from None
        raise

    _start_processing(db, source, enqueue)
    return _with_uploader(db, source)


@router.get("/{source_id}", response_model=KnowledgeSourceResponse, summary="Get a document")
def get_source(
    source_id: UUID,
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> KnowledgeSourceResponse:
    return _with_uploader(db, _get_source(db, access.workspace.id, source_id))


@router.post(
    "/{source_id}/retry",
    response_model=KnowledgeSourceResponse,
    summary="Process a failed or stuck document again (owner or admin)",
)
def retry_source(
    source_id: UUID,
    access: WorkspaceAccess = Depends(manager_access),
    enqueue: Enqueue = Depends(get_enqueue),
    db: Session = Depends(get_db),
) -> KnowledgeSourceResponse:
    source = _get_source(db, access.workspace.id, source_id)
    if source.status == "READY" or (source.status != "FAILED" and not _is_stuck(source)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a failed document, or one stuck for over 15 minutes, can be processed again.",
        )
    source.status, source.error_message, source.attempts = "PENDING", None, 0
    source.processing_started_at = None
    db.commit()
    _start_processing(db, source, enqueue)
    return _with_uploader(db, source)


@router.get(
    "/{source_id}/download",
    response_model=DownloadLinkResponse,
    summary="Get a short-lived link to the original file",
)
def download_source(
    source_id: UUID,
    access: WorkspaceAccess = Depends(staff_access),
    storage: SupabaseStorage = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DownloadLinkResponse:
    source = _get_source(db, access.workspace.id, source_id)
    try:
        url = storage.signed_url(source.storage_path, source.file_name)
    except ObjectNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The stored file is missing.") from None
    except StorageError as error:
        raise _storage_failed(error) from None
    return DownloadLinkResponse(url=url, expires_in=SIGNED_URL_SECONDS)


@router.delete(
    "/{source_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a document, its sections, and its file (owner or admin)",
)
def delete_source(
    source_id: UUID,
    access: WorkspaceAccess = Depends(manager_access),
    storage: SupabaseStorage = Depends(get_storage),
    db: Session = Depends(get_db),
) -> None:
    source = _get_source(db, access.workspace.id, source_id)
    path = source.storage_path
    # The database goes first: once the row is gone, a running worker stops using it.
    # Answers keep the document's title, but the text they quoted from it is removed.
    db.execute(
        update(AIMessageSource)
        .where(AIMessageSource.workspace_id == access.workspace.id, AIMessageSource.source_id == source.id)
        .values(excerpt="")
    )
    db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.workspace_id == access.workspace.id, DocumentChunk.source_id == source.id
        )
    )
    db.delete(source)
    db.commit()
    _remove_quietly(storage, path)


def _remove_quietly(storage: SupabaseStorage, path: str) -> None:
    try:
        storage.delete([path])
    except StorageError:
        # The path is logged, never the content, so the file can be removed by hand.
        logger.warning("Could not remove stored file %s; remove it from the bucket by hand", path)
