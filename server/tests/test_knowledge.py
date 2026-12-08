"""Knowledge base endpoints: the real routes and queries, with fake Storage and a recorded queue."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_claims
from app.db.session import get_db
from app.main import app
from app.models.knowledge import DocumentChunk, KnowledgeSource
from app.models.profile import Profile
from app.models.workspace import Workspace, WorkspaceMember
from app.services.knowledge_queue import QueueUnavailable, get_enqueue
from app.services.storage import SupabaseStorage, get_storage
from sqlite_db import create_sqlite_engine
from fake_storage import FakeStorage

ROLES = ("OWNER", "ADMIN", "AGENT", "CUSTOMER")
FIVE_MB = 5 * 1024 * 1024
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"


class Api:
    def __init__(self):
        self.engine = create_sqlite_engine()
        self.fake = FakeStorage()
        self.storage = SupabaseStorage("https://p.supabase.co", "key", "kb", transport=httpx.MockTransport(self.fake))
        self.queued: list[tuple] = []
        self.queue_error: Exception | None = None
        self.user = None
        self.users = {}
        self.workspace = self._workspace("a")
        self.other = self._workspace("b")

    def enqueue(self, workspace_id, source_id):
        if self.queue_error:
            raise self.queue_error
        self.queued.append((workspace_id, source_id))

    def session(self):
        with Session(self.engine, autoflush=False, expire_on_commit=True) as db:
            yield db

    def _workspace(self, slug: str):
        workspace_id = uuid4()
        with Session(self.engine) as db:
            for role in ROLES:
                user_id = uuid4()
                self.users[slug, role] = user_id
                db.add(Profile(id=user_id, email=f"{role.lower()}@{slug}.test", full_name=f"{role.title()} {slug}"))
            db.flush()
            db.add(Workspace(id=workspace_id, name=slug, slug=slug, created_by=self.users[slug, "OWNER"]))
            db.flush()
            for role in ROLES:
                db.add(WorkspaceMember(workspace_id=workspace_id, user_id=self.users[slug, role], role=role))
            db.commit()
        return workspace_id

    def call(self, method, path="", *, role="OWNER", of="a", workspace=None, **kwargs):
        self.user = self.users[of, role]

        async def go():
            base = f"http://test/api/v1/workspaces/{workspace or self.workspace}/knowledge/sources"
            async with AsyncClient(transport=ASGITransport(app=app)) as client:
                return await client.request(method, base + path, **kwargs)

        return asyncio.run(go())

    def upload(self, name="refund-policy.md", data=None, title=None, *, role="OWNER", of="a", workspace=None):
        data = data if data is not None else f"# Refunds\n\n{uuid4()}".encode()
        form = {"title": title} if title is not None else None
        return self.call(
            "POST", role=role, of=of, workspace=workspace or (self.other if of == "b" else None),
            files={"file": (name, data, "application/octet-stream")}, data=form,
        )

    def add(self, **kwargs):
        response = self.upload(**kwargs)
        assert response.status_code == 201, response.text
        return response.json()

    def set_source(self, source_id, **values):
        with Session(self.engine) as db:
            source = db.get(KnowledgeSource, source_id)
            for name, value in values.items():
                setattr(source, name, value)
            db.commit()

    def count(self, model):
        with Session(self.engine) as db:
            return db.scalar(select(func.count()).select_from(model))


@pytest.fixture
def api():
    instance = Api()
    app.dependency_overrides[get_current_claims] = lambda: {"sub": str(instance.user)}
    app.dependency_overrides[get_db] = instance.session
    app.dependency_overrides[get_storage] = lambda: instance.storage
    app.dependency_overrides[get_enqueue] = lambda: instance.enqueue
    yield instance
    app.dependency_overrides.clear()
    instance.engine.dispose()


# Uploading


@pytest.mark.parametrize("role", ["OWNER", "ADMIN"])
def test_owners_and_admins_upload_and_the_document_is_queued(api, role):
    response = api.upload("Refund_policy-v2.md", b"# Refunds\nFive days.", role=role)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == "Refund policy v2"
    assert body["file_name"] == "Refund_policy-v2.md"
    assert body["mime_type"] == "text/markdown"
    assert body["size_bytes"] == 20
    assert body["status"] == "PENDING" and body["error_message"] is None and body["chunk_count"] is None
    assert body["uploaded_by"]["id"] == str(api.users["a", role])
    assert body["uploaded_by"]["name"] == f"{role.title()} a"
    assert api.queued == [(api.workspace, UUID(body["id"]))]
    assert api.fake.objects == {f"kb/{api.workspace}/{body['id']}/Refund_policy-v2.md": b"# Refunds\nFive days."}


def test_a_given_title_is_tidied_and_used(api):
    assert api.add(title="  Refund   policy ")["title"] == "Refund policy"


@pytest.mark.parametrize(("name", "mime"), [("a.PDF", "application/pdf"), ("b.txt", "text/plain"), ("c.md", "text/markdown")])
def test_the_type_comes_from_the_extension_not_the_browser(api, name, mime):
    data = PDF + uuid4().bytes if mime == "application/pdf" else f"text {uuid4()}".encode()
    assert api.add(name=name, data=data)["mime_type"] == mime


def test_the_storage_path_cannot_be_chosen_by_the_uploader(api):
    body = api.add(name="../../other/évil name.md")
    assert body["file_name"] == "évil name.md"
    assert list(api.fake.objects) == [f"kb/{api.workspace}/{body['id']}/evil-name.md"]


@pytest.mark.parametrize("role", ["AGENT", "CUSTOMER"])
def test_agents_and_customers_cannot_upload(api, role):
    assert api.upload(role=role).status_code == 403
    assert api.fake.objects == {} and api.count(KnowledgeSource) == 0


def test_non_members_cannot_upload(api):
    assert api.upload(of="b", workspace=api.workspace).status_code == 404


@pytest.mark.parametrize(
    ("name", "data", "code", "message"),
    [
        ("photo.png", b"\x89PNG", 415, "isn't supported"),
        ("notes.docx", b"PK", 415, "isn't supported"),
        ("no-extension", b"text", 415, "isn't supported"),
        ("fake.pdf", b"just text", 422, "not a valid PDF"),
        ("latin.txt", "café".encode("latin-1"), 422, "UTF-8"),
        ("binary.md", b"abc\x00def", 422, "not a text file"),
        ("blank.txt", b"  \n\t ", 422, "no text"),
        ("empty.txt", b"", 422, "empty"),
        ("big.txt", b"a" * (FIVE_MB + 1), 413, "larger than 5 MB"),
    ],
    # Short test names: the 5 MB value would otherwise become part of one.
    ids=["png", "docx", "no-extension", "fake-pdf", "latin-1", "binary", "blank", "empty", "too-big"],
)
def test_unsuitable_files_are_refused_before_anything_is_stored(api, name, data, code, message):
    response = api.upload(name, data)
    assert response.status_code == code, response.text
    assert message in response.json()["detail"]
    assert api.fake.objects == {} and api.count(KnowledgeSource) == 0 and api.queued == []


def test_a_file_of_exactly_5_mb_is_accepted(api):
    assert api.add(name="big.txt", data=b"a" * FIVE_MB)["size_bytes"] == FIVE_MB


def test_oversized_requests_are_refused_without_reading_them(api):
    response = api.call(
        "POST", content=b"x", headers={"content-type": "multipart/form-data; boundary=x", "content-length": str(FIVE_MB * 2)}
    )
    assert response.status_code == 413


def test_missing_file_and_long_titles_are_refused(api):
    assert api.call("POST", data={"title": "Only a title"}, files={"other": ("a.txt", b"x")}).status_code == 422
    assert api.upload(title="x" * 201).status_code == 422
    assert api.call("POST", json={"file": "a"}).status_code == 415


def test_the_same_file_cannot_be_uploaded_twice_to_a_workspace(api):
    first = api.add(name="a.md", data=b"# Same", title="Refunds")
    response = api.upload("copy.md", b"# Same")
    assert response.status_code == 409
    assert "Refunds" in response.json()["detail"]
    assert len(api.fake.objects) == 1
    # Another workspace may hold the same file.
    assert api.upload("a.md", b"# Same", of="b").status_code == 201
    assert api.call("GET").json()["items"][0]["id"] == first["id"]


def test_a_document_is_marked_failed_when_processing_cannot_start(api):
    api.queue_error = QueueUnavailable("Document processing isn't set up on the server yet.")
    body = api.add()
    assert body["status"] == "FAILED"
    assert body["error_message"] == "Document processing isn't set up on the server yet."


def test_unexpected_queue_errors_are_not_shown(api):
    api.queue_error = RuntimeError("redis://user:password@host")
    body = api.add()
    assert body["status"] == "FAILED" and body["error_message"] == "Couldn't start processing. Try again."


def test_nothing_is_saved_when_storage_refuses(api):
    api.fake.fail_with = 500
    response = api.upload()
    assert response.status_code == 502
    assert "Try again" in response.json()["detail"]
    assert api.count(KnowledgeSource) == 0 and api.queued == []


def test_without_storage_configured_uploads_are_refused_clearly(api):
    del app.dependency_overrides[get_storage]
    from app.core.config import Settings
    from app.services import storage as storage_module

    original = storage_module.get_settings
    storage_module.get_settings = lambda: Settings(_env_file=None)
    try:
        response = api.upload()
    finally:
        storage_module.get_settings = original
    assert response.status_code == 503 and "not configured" in response.json()["detail"]


# Listing and reading


def test_staff_list_their_workspaces_documents_newest_first(api):
    older = api.add(title="Older")
    newer = api.add(title="Newer")
    api.set_source(UUID(older["id"]), created_at=datetime(2026, 1, 1, tzinfo=UTC))
    api.add(of="b", title="Other workspace")
    for role in ("OWNER", "ADMIN", "AGENT"):
        body = api.call("GET", role=role).json()
        assert [item["id"] for item in body["items"]] == [newer["id"], older["id"]]
        assert body["total"] == 2 and body["page"] == 1 and body["page_size"] == 25


def test_customers_cannot_see_the_knowledge_base(api):
    api.add()
    assert api.call("GET", role="CUSTOMER").status_code == 403


def test_search_status_filter_and_pages(api):
    api.add(name="refunds.md", title="Refund policy")
    shipping = api.add(name="ship_100%.txt", title="Shipping")
    api.set_source(UUID(shipping["id"]), status="READY", chunk_count=3)
    assert [i["title"] for i in api.call("GET", params={"q": "REFUND"}).json()["items"]] == ["Refund policy"]
    assert [i["title"] for i in api.call("GET", params={"q": "100%"}).json()["items"]] == ["Shipping"]
    assert [i["title"] for i in api.call("GET", params={"q": "%"}).json()["items"]] == ["Shipping"]
    ready = api.call("GET", params={"status": "READY"}).json()
    assert ready["total"] == 1 and ready["items"][0]["chunk_count"] == 3
    assert api.call("GET", params={"status": "DONE"}).status_code == 422
    page_two = api.call("GET", params={"page": 2, "page_size": 1}).json()
    assert page_two["total"] == 2 and len(page_two["items"]) == 1


def test_one_document_can_be_read_by_staff_only_in_its_workspace(api):
    source = api.add()
    assert api.call("GET", f"/{source['id']}", role="AGENT").json()["id"] == source["id"]
    assert api.call("GET", f"/{source['id']}", role="CUSTOMER").status_code == 403
    assert api.call("GET", f"/{source['id']}", of="b", workspace=api.other).status_code == 404
    assert api.call("GET", f"/{uuid4()}").status_code == 404


def test_the_uploader_is_kept_out_when_their_profile_is_gone(api):
    source = api.add(role="ADMIN")
    api.set_source(UUID(source["id"]), uploaded_by=None)
    assert api.call("GET", f"/{source['id']}").json()["uploaded_by"] is None


# Downloading


def test_staff_get_a_one_minute_download_link(api):
    source = api.add(name="Refund policy.md")
    body = api.call("GET", f"/{source['id']}/download", role="AGENT").json()
    assert body["expires_in"] == 60
    assert body["url"].startswith("https://p.supabase.co/storage/v1/object/sign/kb/")
    assert body["url"].endswith("&download=Refund-policy.md")
    assert api.call("GET", f"/{source['id']}/download", role="CUSTOMER").status_code == 403
    assert api.call("GET", f"/{source['id']}/download", of="b", workspace=api.other).status_code == 404


# Reprocessing


def test_a_failed_document_can_be_processed_again(api):
    api.queue_error = QueueUnavailable("not yet")
    source = api.add()
    api.queue_error = None
    api.set_source(UUID(source["id"]), attempts=3)
    body = api.call("POST", f"/{source['id']}/retry", role="ADMIN").json()
    assert body["status"] == "PENDING" and body["error_message"] is None
    assert api.queued == [(api.workspace, UUID(source["id"]))]
    with Session(api.engine) as db:
        assert db.get(KnowledgeSource, UUID(source["id"])).attempts == 0


@pytest.mark.parametrize("state", ["READY", "PENDING", "PROCESSING"])
def test_ready_or_recently_started_documents_cannot_be_retried(api, state):
    source = api.add()
    api.set_source(UUID(source["id"]), status=state, processing_started_at=datetime.now(UTC))
    response = api.call("POST", f"/{source['id']}/retry")
    assert response.status_code == 409


def test_a_stuck_document_can_be_retried(api):
    source = api.add()
    api.set_source(
        UUID(source["id"]), status="PROCESSING",
        processing_started_at=datetime.now(UTC) - timedelta(minutes=16),
    )
    assert api.call("POST", f"/{source['id']}/retry").json()["status"] == "PENDING"


def test_agents_cannot_retry(api):
    source = api.add()
    api.set_source(UUID(source["id"]), status="FAILED")
    assert api.call("POST", f"/{source['id']}/retry", role="AGENT").status_code == 403


# Deleting


def test_deleting_removes_the_document_its_sections_and_its_file(api):
    source = api.add()
    keep = api.add()
    with Session(api.engine) as db:
        for source_id in (source["id"], keep["id"]):
            db.add(DocumentChunk(
                id=uuid4(), workspace_id=api.workspace, source_id=UUID(source_id),
                chunk_index=0, content="text", char_count=4, chunk_metadata={},
            ))
        db.commit()
    assert api.call("DELETE", f"/{source['id']}", role="ADMIN").status_code == 204
    assert api.count(KnowledgeSource) == 1 and api.count(DocumentChunk) == 1
    assert [path for path in api.fake.objects if source["id"] in path] == []
    assert api.call("GET", f"/{source['id']}").status_code == 404


def test_deleting_a_document_removes_the_text_it_quoted_in_assistant_answers(api):
    from app.models.ai import AIConversation, AIMessage, AIMessageSource

    gone, kept = api.add(), api.add()
    owner = api.users["a", "OWNER"]
    with Session(api.engine) as db:
        conversation, answer = uuid4(), uuid4()
        db.add(AIConversation(id=conversation, workspace_id=api.workspace, created_by=owner, title="Refunds?"))
        db.flush()
        db.add(AIMessage(id=answer, workspace_id=api.workspace, conversation_id=conversation, role="ASSISTANT", content="Five days [1].", grounded=True))
        db.flush()
        for rank, source in enumerate((gone, kept), start=1):
            db.add(AIMessageSource(
                id=uuid4(), workspace_id=api.workspace, message_id=answer, source_id=UUID(source["id"]), rank=rank,
                similarity=0.8, cited=True, document_title=source["title"], excerpt=f"quoted from {source['title']}",
            ))
        db.commit()

    assert api.call("DELETE", f"/{gone['id']}").status_code == 204
    with Session(api.engine) as db:
        rows = {row.rank: row for row in db.scalars(select(AIMessageSource))}
        assert rows[1].excerpt == "" and rows[1].document_title == gone["title"]
        assert rows[2].excerpt == f"quoted from {kept['title']}"
        # The answer itself is kept.
        assert db.scalar(select(AIMessage.content)) == "Five days [1]."


def test_the_document_is_deleted_even_if_its_file_cannot_be(api):
    source = api.add()
    api.fake.fail_with = 500
    assert api.call("DELETE", f"/{source['id']}").status_code == 204
    assert api.count(KnowledgeSource) == 0


def test_agents_cannot_delete_and_nobody_can_delete_across_workspaces(api):
    source = api.add()
    assert api.call("DELETE", f"/{source['id']}", role="AGENT").status_code == 403
    assert api.call("DELETE", f"/{source['id']}", of="b", workspace=api.other).status_code == 404
    assert api.count(KnowledgeSource) == 1


# Who the assistant may use a document for


def test_documents_are_for_the_support_team_unless_chosen_otherwise(api):
    assert api.add()["visibility"] == "INTERNAL"


def test_a_document_can_be_shared_with_customers_when_uploaded(api):
    response = api.call(
        "POST", files={"file": ("faq.md", f"# FAQ {uuid4()}".encode(), "text/markdown")}, data={"visibility": "CUSTOMERS"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["visibility"] == "CUSTOMERS"


def test_an_unknown_visibility_is_refused(api):
    response = api.call(
        "POST", files={"file": ("faq.md", f"# FAQ {uuid4()}".encode(), "text/markdown")}, data={"visibility": "PUBLIC"}
    )
    assert response.status_code == 422
    assert api.count(KnowledgeSource) == 0 and api.fake.objects == {}


@pytest.mark.parametrize("role", ["OWNER", "ADMIN"])
def test_owners_and_admins_change_who_a_document_is_used_for(api, role):
    source = api.add()
    shared = api.call("PATCH", f"/{source['id']}", role=role, json={"visibility": "CUSTOMERS"})
    assert shared.status_code == 200, shared.text
    assert shared.json()["visibility"] == "CUSTOMERS"
    back = api.call("PATCH", f"/{source['id']}", role=role, json={"visibility": "INTERNAL"})
    assert back.json()["visibility"] == "INTERNAL"


@pytest.mark.parametrize("role", ["AGENT", "CUSTOMER"])
def test_others_cannot_change_who_a_document_is_used_for(api, role):
    source = api.add()
    assert api.call("PATCH", f"/{source['id']}", role=role, json={"visibility": "CUSTOMERS"}).status_code == 403
    with Session(api.engine) as db:
        assert db.get(KnowledgeSource, UUID(source["id"])).visibility == "INTERNAL"


@pytest.mark.parametrize("body", [{"visibility": "PUBLIC"}, {}, {"visibility": "CUSTOMERS", "title": "x"}])
def test_bad_visibility_changes_are_refused(api, body):
    source = api.add()
    assert api.call("PATCH", f"/{source['id']}", json=body).status_code == 422


def test_another_workspaces_document_cannot_be_changed(api):
    theirs = api.add(of="b")
    assert api.call("PATCH", f"/{theirs['id']}", json={"visibility": "CUSTOMERS"}).status_code == 404
