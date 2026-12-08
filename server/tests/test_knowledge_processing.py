"""Reading, splitting, and preparing documents, and the Celery wiring around it."""

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.knowledge import DocumentChunk, KnowledgeSource
from app.models.profile import Profile
from app.models.workspace import Workspace
from app.services import knowledge_processing, knowledge_queue
from app.services.knowledge_processing import (
    MISSING_FILE,
    STORAGE_DOWN,
    STORAGE_NOT_SET_UP,
    UNEXPECTED,
    TryAgainLater,
    process_source,
)
from app.services.knowledge_text import CHUNK_SIZE, UnreadableDocument, split_document
from app.services.storage import SupabaseStorage
from app.workers import tasks
from app.workers.celery_app import broker_settings
from fake_storage import FakeStorage
from pdf_samples import encrypt_pdf, make_pdf
from sqlite_db import create_sqlite_engine

# Reading and splitting


def test_plain_text_becomes_sections_without_extra_metadata():
    sections = split_document("text/plain", "﻿Shipping takes two days.\r\n\r\n\r\n\r\nReturns are free.".encode())
    assert [s.content for s in sections] == ["Shipping takes two days.\n\nReturns are free."]
    assert sections[0].metadata == {}


def test_markdown_sections_remember_their_headings():
    text = "Intro line.\n# Refunds\nFive days.\n## Exceptions\nSale items.\n# Shipping\nTwo days.\n"
    sections = split_document("text/markdown", text.encode())
    assert [(s.content, s.metadata) for s in sections] == [
        ("Intro line.", {}),
        ("# Refunds\nFive days.", {"headings": ["Refunds"]}),
        ("## Exceptions\nSale items.", {"headings": ["Refunds", "Exceptions"]}),
        ("# Shipping\nTwo days.", {"headings": ["Shipping"]}),
    ]


def test_pdf_sections_remember_their_page_and_skip_empty_pages():
    sections = split_document("application/pdf", make_pdf(["Refunds take five days.", "", "Shipping (fast) is 2 days."]))
    assert [(s.content, s.metadata) for s in sections] == [
        ("Refunds take five days.", {"page": 1}),
        ("Shipping (fast) is 2 days.", {"page": 3}),
    ]


def test_long_text_is_split_into_overlapping_sections_of_limited_size():
    sentences = [f"Sentence number {n} explains one rule of the refund policy." for n in range(200)]
    sections = split_document("text/plain", " ".join(sentences).encode())
    assert len(sections) > 10
    assert all(len(s.content) <= CHUNK_SIZE for s in sections)
    # Neighbouring sections share some text, so no rule is cut off from its context.
    assert all(a.content[-40:] in (a.content + b.content) and set(a.content.split()) & set(b.content.split())
               for a, b in zip(sections, sections[1:]))
    joined = " ".join(s.content for s in sections)
    assert all(sentence in joined for sentence in sentences)


def test_nul_characters_are_removed_because_postgresql_cannot_store_them():
    assert split_document("text/plain", b"Ref\x00unds")[0].content == "Refunds"


@pytest.mark.parametrize(
    ("mime", "data", "message"),
    [
        ("application/pdf", make_pdf(["", ""]), "No text could be found in this PDF. It may be a scanned image."),
        ("application/pdf", b"%PDF-1.7\nnot really a pdf", "This PDF couldn't be read. It may be damaged."),
        ("application/pdf", encrypt_pdf(make_pdf(["Secret"]), "pw"), "This PDF is password-protected."),
        ("text/plain", "café".encode("latin-1"), "This file is not UTF-8 text."),
        ("text/markdown", b"  \n\n ", "The file has no text in it."),
    ],
    ids=["scanned-pdf", "damaged-pdf", "password-pdf", "not-utf8", "blank"],
)
def test_unreadable_files_explain_why(mime, data, message):
    with pytest.raises(UnreadableDocument) as error:
        split_document(mime, data)
    assert str(error.value).startswith(message)


def test_documents_with_too_many_sections_are_refused(monkeypatch):
    from app.services import knowledge_text

    monkeypatch.setattr(knowledge_text, "MAX_CHUNKS", 2)
    with pytest.raises(UnreadableDocument, match="too long"):
        split_document("text/plain", ("word " * 1000).encode())


# Preparing a stored document


class Workbench:
    def __init__(self):
        self.engine = create_sqlite_engine()
        self.fake = FakeStorage()
        self.storage = SupabaseStorage("https://p.supabase.co", "key", "kb", transport=httpx.MockTransport(self.fake))
        self.workspace = uuid4()
        owner = uuid4()
        with Session(self.engine) as db:
            db.add(Profile(id=owner, email="o@a.test"))
            db.flush()
            db.add(Workspace(id=self.workspace, name="A", slug="a", created_by=owner))
            db.commit()

    def sessions(self):
        return Session(self.engine, autoflush=False)

    def add(self, data=b"# Refunds\nFive days.", mime="text/markdown", **values):
        source_id = uuid4()
        path = f"{self.workspace}/{source_id}/file"
        with Session(self.engine) as db:
            db.add(KnowledgeSource(
                id=source_id, workspace_id=self.workspace, title="Doc", file_name="file", storage_path=path,
                mime_type=mime, size_bytes=len(data or b"x"), content_sha256=hashlib.sha256(source_id.bytes).hexdigest(),
                status="PENDING", **values,
            ))
            db.commit()
        if data is not None:
            self.fake.objects[f"kb/{path}"] = data
        return source_id

    def run(self, source_id, **kwargs):
        kwargs.setdefault("storage", self.storage)
        return process_source(self.sessions, kwargs.pop("storage"), self.workspace, source_id, **kwargs)

    def source(self, source_id):
        with Session(self.engine) as db:
            return db.get(KnowledgeSource, source_id)

    def chunks(self, source_id):
        with Session(self.engine) as db:
            return db.scalars(
                select(DocumentChunk).where(DocumentChunk.source_id == source_id).order_by(DocumentChunk.chunk_index)
            ).all()


@pytest.fixture
def bench():
    instance = Workbench()
    yield instance
    instance.engine.dispose()


def test_a_pending_document_is_read_split_and_marked_ready(bench):
    source_id = bench.add(make_pdf(["Refunds take five days.", "Shipping is 2 days."]), mime="application/pdf")
    assert bench.run(source_id) == "READY"
    source = bench.source(source_id)
    assert (source.status, source.chunk_count, source.attempts, source.error_message) == ("READY", 2, 1, None)
    assert source.processed_at is not None and source.processing_started_at is not None
    chunks = bench.chunks(source_id)
    assert [(c.chunk_index, c.content, c.char_count, c.chunk_metadata) for c in chunks] == [
        (0, "Refunds take five days.", 23, {"page": 1}),
        (1, "Shipping is 2 days.", 19, {"page": 2}),
    ]
    assert {c.workspace_id for c in chunks} == {bench.workspace}


def test_running_twice_does_nothing_the_second_time(bench):
    source_id = bench.add()
    assert bench.run(source_id) == "READY"
    assert bench.run(source_id) == "SKIPPED"
    assert len(bench.chunks(source_id)) == 1 and bench.source(source_id).attempts == 1


def test_reprocessing_replaces_the_sections_instead_of_adding_more(bench):
    source_id = bench.add()
    bench.run(source_id)
    with Session(bench.engine) as db:
        db.get(KnowledgeSource, source_id).status = "PENDING"
        db.commit()
    assert bench.run(source_id) == "READY"
    assert [c.chunk_index for c in bench.chunks(source_id)] == [0]


def test_unreadable_files_fail_with_their_reason(bench):
    source_id = bench.add(make_pdf([""]), mime="application/pdf")
    assert bench.run(source_id) == "FAILED"
    source = bench.source(source_id)
    assert source.status == "FAILED" and source.error_message.startswith("No text could be found")
    assert bench.chunks(source_id) == []


def test_a_missing_file_fails_without_retrying(bench):
    source_id = bench.add(data=None)
    assert bench.run(source_id, last_try=False) == "FAILED"
    assert bench.source(source_id).error_message == MISSING_FILE


def test_storage_trouble_is_retried_then_reported(bench):
    source_id = bench.add()
    bench.fake.fail_with = 503
    with pytest.raises(TryAgainLater):
        bench.run(source_id, last_try=False)
    source = bench.source(source_id)
    assert source.status == "PENDING" and source.processing_started_at is None
    assert bench.run(source_id, last_try=True) == "FAILED"
    assert bench.source(source_id).error_message == STORAGE_DOWN
    bench.fake.fail_with = None
    assert bench.source(source_id).attempts == 2


def test_without_storage_configured_the_document_fails_clearly(bench):
    source_id = bench.add()
    assert bench.run(source_id, storage=None) == "FAILED"
    assert bench.source(source_id).error_message == STORAGE_NOT_SET_UP


def test_unexpected_errors_are_not_shown(bench, monkeypatch):
    def broken(_mime, _data):
        raise RuntimeError("secret document text")

    monkeypatch.setattr(knowledge_processing, "split_document", broken)
    source_id = bench.add()
    assert bench.run(source_id) == "FAILED"
    assert bench.source(source_id).error_message == UNEXPECTED


def test_a_document_deleted_while_being_read_is_left_alone(bench):
    source_id = bench.add()
    original = bench.storage.download

    def download_then_delete(path):
        data = original(path)
        with Session(bench.engine) as db:
            db.delete(db.get(KnowledgeSource, source_id))
            db.commit()
        return data

    bench.storage.download = download_then_delete
    assert bench.run(source_id) == "SKIPPED"
    assert bench.chunks(source_id) == []


@pytest.mark.parametrize("status", ["READY", "FAILED"])
def test_finished_documents_are_not_claimed(bench, status):
    source_id = bench.add()
    with Session(bench.engine) as db:
        db.get(KnowledgeSource, source_id).status = status
        db.commit()
    assert bench.run(source_id) == "SKIPPED"


def test_a_document_stuck_in_processing_is_taken_over_but_a_recent_one_is_not(bench):
    recent = bench.add()
    stuck = bench.add()
    with Session(bench.engine) as db:
        db.get(KnowledgeSource, recent).status = "PROCESSING"
        db.get(KnowledgeSource, recent).processing_started_at = datetime.now(UTC) - timedelta(minutes=2)
        db.get(KnowledgeSource, stuck).status = "PROCESSING"
        db.get(KnowledgeSource, stuck).processing_started_at = datetime.now(UTC) - timedelta(minutes=20)
        db.commit()
    assert bench.run(recent) == "SKIPPED"
    assert bench.run(stuck) == "READY"


def test_another_workspaces_document_is_never_touched(bench):
    source_id = bench.add()
    assert process_source(bench.sessions, bench.storage, uuid4(), source_id) == "SKIPPED"
    assert bench.source(source_id).status == "PENDING"


# Celery wiring


def test_hosted_redis_uses_checked_tls_and_plain_redis_does_not():
    import ssl

    assert broker_settings("rediss://default:pw@x.upstash.io:6379")["broker_use_ssl"] == {"ssl_cert_reqs": ssl.CERT_REQUIRED}
    assert "broker_use_ssl" not in broker_settings("redis://localhost:6379/0")
    settings = broker_settings(None)
    assert settings["broker_url"] == "memory://" and settings["task_acks_late"] and settings["task_ignore_result"]
    assert settings["broker_transport_options"]["visibility_timeout"] > settings["task_time_limit"]


def test_without_redis_processing_cannot_start(monkeypatch):
    monkeypatch.setattr(knowledge_queue, "get_settings", lambda: Settings(_env_file=None))
    with pytest.raises(knowledge_queue.QueueUnavailable, match="isn't set up"):
        knowledge_queue.enqueue_source(uuid4(), uuid4())


def test_with_redis_the_job_is_sent_to_the_worker(monkeypatch):
    sent = []
    monkeypatch.setattr(knowledge_queue, "get_settings", lambda: Settings(_env_file=None, redis_url="redis://x"))
    monkeypatch.setattr(tasks.process_source_task, "apply_async", lambda **kwargs: sent.append(kwargs))
    workspace, source = uuid4(), uuid4()
    knowledge_queue.enqueue_source(workspace, source)
    assert sent[0]["args"] == [str(workspace), str(source)]
    assert sent[0]["retry_policy"]["max_retries"] == 2


def test_the_task_retries_temporary_problems_then_gives_up(monkeypatch):
    calls = []

    def flaky(_sessions, _storage, _workspace, _source, *, last_try):
        calls.append(last_try)
        raise TryAgainLater

    monkeypatch.setattr(tasks, "process_source", flaky)
    monkeypatch.setattr(tasks, "storage_from_settings", lambda: None)
    result = tasks.process_source_task.apply(args=[str(uuid4()), str(uuid4())])
    assert isinstance(result.result, TryAgainLater)
    assert calls == [False, False, False, True]


def test_the_task_marks_documents_that_take_too_long(monkeypatch):
    from celery.exceptions import SoftTimeLimitExceeded

    failed = []

    def slow(*_args, **_kwargs):
        raise SoftTimeLimitExceeded()

    monkeypatch.setattr(tasks, "process_source", slow)
    monkeypatch.setattr(tasks, "storage_from_settings", lambda: None)
    monkeypatch.setattr(tasks, "mark_failed", lambda _s, _w, source, message: failed.append(message))
    assert tasks.process_source_task.apply(args=[str(uuid4()), str(uuid4())]).result == "FAILED"
    assert failed == [tasks.TOO_LONG]


def test_a_fresh_worker_process_knows_every_linked_table():
    """Celery starts from app.workers.tasks alone, without the API's imports."""
    import subprocess
    import sys

    check = (
        "import app.workers.tasks\n"
        "from sqlalchemy.orm import configure_mappers\n"
        "from app.db.base import Base\n"
        "configure_mappers()\n"
        "for table in Base.metadata.tables.values():\n"
        "    for key in table.foreign_keys:\n"
        "        key.column\n"
        "print('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", check], capture_output=True, text=True, timeout=120)
    assert result.stdout.strip() == "ok", result.stderr[-800:]
