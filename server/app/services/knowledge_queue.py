"""Hands a document to the background worker through Celery and Redis.

Without REDIS_URL nothing can process a document, so starting processing fails
honestly and the document is marked FAILED with a message saying so, instead of
waiting forever as PENDING.
"""

from collections.abc import Callable
from uuid import UUID

from app.core.config import get_settings


class QueueUnavailable(Exception):
    """Processing could not be started. The message is safe to show."""


Enqueue = Callable[[UUID, UUID], None]

# Give up quickly if Redis can't be reached, so an upload never hangs.
PUBLISH_RETRY = {"max_retries": 2, "interval_start": 0, "interval_step": 0.5, "interval_max": 1}


def enqueue_source(workspace_id: UUID, source_id: UUID) -> None:
    if get_settings().redis_url is None:
        raise QueueUnavailable("Document processing isn't set up on the server yet.")
    from app.workers.tasks import process_source_task

    process_source_task.apply_async(
        args=[str(workspace_id), str(source_id)], retry=True, retry_policy=PUBLISH_RETRY
    )


def get_enqueue() -> Enqueue:
    """FastAPI dependency, so tests can replace the queue."""
    return enqueue_source
