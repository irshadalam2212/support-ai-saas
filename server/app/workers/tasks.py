"""Background jobs. Each one is a thin wrapper; the work itself lives in app.services."""

import logging
from uuid import UUID

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy.exc import OperationalError

from app.ai.gemini import gemini_from_settings
from app.db.session import SessionLocal

# Every table must be known before the first query. The API loads them through its
# routes, but a worker process starts here, so linked tables are loaded explicitly.
from app.models import ai, knowledge, profile, support, workspace  # noqa: F401
from app.services.knowledge_processing import TryAgainLater, mark_failed, process_source
from app.services.storage import storage_from_settings
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
TOO_LONG = "Preparing this document took too long. Try again, or split it into smaller files."


@celery_app.task(bind=True, name="knowledge.process_source", max_retries=MAX_RETRIES)
def process_source_task(self, workspace_id: str, source_id: str) -> str:
    workspace, source = UUID(workspace_id), UUID(source_id)
    last_try = self.request.retries >= MAX_RETRIES
    try:
        outcome = process_source(
            SessionLocal, storage_from_settings(), workspace, source, embedder=gemini_from_settings(), last_try=last_try
        )
    except (TryAgainLater, OperationalError) as error:
        if last_try:
            # The database may be down too; the document then counts as stuck and can be retried.
            logger.warning("Giving up on document %s after %s tries (%s)", source, MAX_RETRIES + 1, type(error).__name__)
            raise
        # Waits 10 s, 20 s, then 40 s.
        raise self.retry(countdown=10 * 2**self.request.retries) from None
    except SoftTimeLimitExceeded:
        mark_failed(SessionLocal, workspace, source, TOO_LONG)
        return "FAILED"
    logger.info("Document %s: %s", source, outcome)
    return outcome
