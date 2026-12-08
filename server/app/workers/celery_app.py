"""Celery, for work that must not hold up a web request.

Start a worker from the server folder (on Windows, Celery needs the solo pool):

    celery -A app.workers.celery_app worker --pool=solo --loglevel=info --without-gossip --without-mingle --without-heartbeat
"""

import ssl

from celery import Celery

from app.core.config import get_settings


def broker_settings(redis_url: str | None) -> dict:
    settings: dict = {
        "broker_url": redis_url or "memory://",
        # Results are written to the database, so Celery keeps none.
        "task_ignore_result": True,
        # A job is removed from the queue only after it finishes, so a crash means
        # it runs again; processing is written to be safe to repeat.
        "task_acks_late": True,
        "task_reject_on_worker_lost": True,
        "worker_prefetch_multiplier": 1,
        "task_soft_time_limit": 270,
        "task_time_limit": 300,
        "broker_connection_retry_on_startup": True,
        "broker_transport_options": {
            # Waiting up to 10 s for a job per Redis call keeps an idle worker from
            # using up a hosted Redis request allowance. New jobs still start at once.
            "polling_interval": 10,
            # Must exceed the longest job, or Redis hands the job to a second worker.
            "visibility_timeout": 3600,
        },
        "task_serializer": "json",
        "accept_content": ["json"],
    }
    if redis_url and redis_url.startswith("rediss://"):
        # Upstash and other hosted Redis use TLS; check the server's certificate.
        settings["broker_use_ssl"] = {"ssl_cert_reqs": ssl.CERT_REQUIRED}
    return settings


def _redis_url() -> str | None:
    secret = get_settings().redis_url
    return secret.get_secret_value() if secret else None


celery_app = Celery("supportai", include=["app.workers.tasks"])
celery_app.conf.update(broker_settings(_redis_url()))
