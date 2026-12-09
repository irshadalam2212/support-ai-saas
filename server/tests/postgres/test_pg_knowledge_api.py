"""Knowledge base endpoints on real PostgreSQL, with the restricted role and Row Level Security."""

import asyncio
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.services.knowledge_queue import get_enqueue
from app.services.storage import SupabaseStorage, get_storage
from test_pg_api import api  # noqa: F401  (fixture: the real routes using the restricted role)
from fake_gemini import FakeGemini
from fake_storage import FakeStorage


@pytest.fixture
def kb(api):  # noqa: F811
    fake = FakeStorage()
    queued = []
    app.dependency_overrides[get_storage] = lambda: SupabaseStorage(
        "https://p.supabase.co", "key", "kb", transport=httpx.MockTransport(fake)
    )
    app.dependency_overrides[get_enqueue] = lambda: lambda workspace_id, source_id: queued.append(source_id)
    yield api, fake, queued
    app.dependency_overrides.pop(get_storage)
    app.dependency_overrides.pop(get_enqueue)


def _upload(user, base, name, data):
    async def go():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as client:
            return await client.post(base, files={"file": (name, data)}, headers={"x-test-user": user["key"]})

    return asyncio.run(go())


def _setup(api):  # noqa: F811
    owner = api.signed_up()
    workspace_id = api.workspace(owner)
    return owner, workspace_id, f"/workspaces/{workspace_id}/knowledge/sources"


def test_the_document_lifecycle_works_under_row_level_security(kb):
    api, fake, queued = kb
    owner, workspace_id, base = _setup(api)
    agent = api.join(owner, workspace_id, "AGENT")

    created = _upload(owner, base, "refunds.md", b"# Refunds\nFive days.")
    assert created.status_code == 201, created.text
    source = created.json()
    duplicate = _upload(owner, base, "again.md", b"# Refunds\nFive days.")
    # The session must still be scoped after the refused duplicate.
    listing = api.call(agent, "GET", base)
    fetched = api.call(agent, "GET", f"{base}/{source['id']}")
    link = api.call(agent, "GET", f"{base}/{source['id']}/download")
    early_retry = api.call(owner, "POST", f"{base}/{source['id']}/retry")
    forbidden = api.call(agent, "DELETE", f"{base}/{source['id']}")
    removed = api.call(owner, "DELETE", f"{base}/{source['id']}")

    assert source["status"] == "PENDING" and source["uploaded_by"]["id"] == owner["id"]
    assert [str(item) for item in queued] == [source["id"]]
    assert duplicate.status_code == 409
    assert listing.json()["total"] == 1 and fetched.json()["file_name"] == "refunds.md"
    assert link.json()["expires_in"] == 60
    assert early_retry.status_code == 409
    assert (forbidden.status_code, removed.status_code) == (403, 204)
    assert api.call(owner, "GET", base).json()["total"] == 0
    assert fake.objects == {}


def test_documents_stay_inside_their_workspace(kb):
    api, _, _ = kb
    owner_a, _, base_a = _setup(api)
    owner_b, _, base_b = _setup(api)
    data = f"shared {uuid4()}".encode()
    in_a = _upload(owner_a, base_a, "a.txt", data).json()
    # The same file is allowed in another workspace.
    assert _upload(owner_b, base_b, "a.txt", data).status_code == 201

    assert [s["id"] for s in api.call(owner_a, "GET", base_a).json()["items"]] == [in_a["id"]]
    for method, suffix in (("GET", ""), ("GET", "/download"), ("POST", "/retry"), ("DELETE", "")):
        assert api.call(owner_b, method, f"{base_b}/{in_a['id']}{suffix}").status_code == 404
    assert api.call(owner_b, "GET", base_a).status_code == 404


def test_deleting_a_document_clears_what_answers_quoted_from_it(kb, database):
    from sqlalchemy import text

    api, _, _ = kb
    owner, workspace_id, base = _setup(api)
    source = _upload(owner, base, "refunds.md", f"# Refunds {uuid4()}".encode()).json()
    conversation, answer = uuid4(), uuid4()
    with database.owner.begin() as connection:
        connection.execute(text(
            "INSERT INTO public.ai_conversations (id, workspace_id, created_by, title) VALUES (:c, :w, :u, 'Refunds?')"
        ), {"c": conversation, "w": workspace_id, "u": owner["id"]})
        connection.execute(text(
            "INSERT INTO public.ai_messages (id, workspace_id, conversation_id, role, content, grounded) "
            "VALUES (:a, :w, :c, 'ASSISTANT', 'Five days [1].', true)"
        ), {"a": answer, "c": conversation, "w": workspace_id})
        connection.execute(text(
            "INSERT INTO public.ai_message_sources (id, workspace_id, message_id, source_id, rank, similarity, cited, "
            "document_title, excerpt) VALUES (:id, :w, :a, :s, 1, 0.8, true, 'Refunds', 'Five days.')"
        ), {"id": uuid4(), "w": workspace_id, "a": answer, "s": source["id"]})

    assert api.call(owner, "DELETE", f"{base}/{source['id']}").status_code == 204
    detail = api.call(owner, "GET", f"/workspaces/{workspace_id}/assistant/conversations/{conversation}").json()
    [quoted] = detail["messages"][0]["sources"]
    assert (quoted["excerpt"], quoted["source_id"], quoted["document_title"]) == ("", None, "Refunds")
    assert api.call(owner, "DELETE", f"/workspaces/{workspace_id}/assistant/conversations/{conversation}").status_code == 204
    assert api.call(owner, "GET", f"/workspaces/{workspace_id}/assistant/conversations").json() == {"items": []}


def test_processing_works_under_row_level_security(kb, pgvector):
    database = pgvector
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.services.knowledge_processing import process_source

    api, fake, _ = kb
    engine = database.api_engine()
    storage = SupabaseStorage("https://p.supabase.co", "key", "kb", transport=httpx.MockTransport(fake))
    outcomes = []
    # Runs the worker's code at once, with the same restricted role the worker uses.
    app.dependency_overrides[get_enqueue] = lambda: lambda workspace_id, source_id: outcomes.append(
        process_source(lambda: Session(engine, autoflush=False), storage, workspace_id, source_id, embedder=FakeGemini())
    )
    try:
        owner, _, base = _setup(api)
        body = b"# Refunds\nFive days.\n## Exceptions\nSale items."
        source = _upload(owner, base, "refunds.md", body).json()
        fetched = api.call(owner, "GET", f"{base}/{source['id']}").json()
        with database.owner.connect() as connection:
            chunks = connection.execute(
                text("SELECT chunk_index, content, metadata FROM public.document_chunks WHERE source_id = :id ORDER BY 1"),
                {"id": source["id"]},
            ).all()
        assert outcomes == ["READY"]
        assert source["status"] == "READY" and fetched["chunk_count"] == 2 and fetched["processed_at"]
        assert [tuple(row) for row in chunks] == [
            (0, "# Refunds\nFive days.", {"headings": ["Refunds"]}),
            (1, "## Exceptions\nSale items.", {"headings": ["Refunds", "Exceptions"]}),
        ]
        assert api.call(owner, "DELETE", f"{base}/{source['id']}").status_code == 204
        with database.owner.connect() as connection:
            left = connection.scalar(text("SELECT count(*) FROM public.document_chunks WHERE source_id = :id"), {"id": source["id"]})
        assert left == 0
    finally:
        engine.dispose()


def test_two_workers_never_prepare_the_same_document_at_once(kb, pgvector):
    database = pgvector
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.services.knowledge_processing import process_source

    api, fake, queued = kb
    owner, workspace_id, base = _setup(api)
    source = _upload(owner, base, "a.txt", f"text {uuid4()}".encode()).json()
    engine = database.api_engine()
    storage = SupabaseStorage("https://p.supabase.co", "key", "kb", transport=httpx.MockTransport(fake))
    try:
        with database.owner.connect() as first_worker:
            # Another worker is holding the document.
            first_worker.execute(
                text("SELECT id FROM public.knowledge_sources WHERE id = :id FOR UPDATE"), {"id": source["id"]}
            )
            assert process_source(lambda: Session(engine), storage, workspace_id, source["id"], embedder=FakeGemini()) == "SKIPPED"
            first_worker.rollback()
        assert process_source(lambda: Session(engine), storage, workspace_id, source["id"], embedder=FakeGemini()) == "READY"
    finally:
        engine.dispose()


def test_the_assistant_answers_from_this_workspace_only_under_row_level_security(kb, pgvector):
    """Upload, embed, ask: the whole path with the restricted role, pgvector and RLS."""
    from sqlalchemy.orm import Session

    from app.ai.gemini import get_gemini
    from app.ai.rag_chain import RagSettings
    from app.api.v1.endpoints.assistant import get_rag_settings
    from app.services.knowledge_processing import process_source

    api, fake, _ = kb
    gemini = FakeGemini()
    engine = pgvector.api_engine()
    storage = SupabaseStorage("https://p.supabase.co", "key", "kb", transport=httpx.MockTransport(fake))
    app.dependency_overrides[get_enqueue] = lambda: lambda workspace_id, source_id: process_source(
        lambda: Session(engine, autoflush=False), storage, workspace_id, source_id, embedder=gemini
    )
    app.dependency_overrides[get_gemini] = lambda: gemini
    app.dependency_overrides[get_rag_settings] = lambda: RagSettings(top_k=6, min_similarity=0.3)
    try:
        owner_a, workspace_a, base_a = _setup(api)
        owner_b, workspace_b, base_b = _setup(api)
        agent_a = api.join(owner_a, workspace_a, "AGENT")
        customer_a = api.join(owner_a, workspace_a, "CUSTOMER")
        assert _upload(owner_a, base_a, "refunds.md", b"# Refunds\nRefunds take five working days.").status_code == 201
        assert _upload(owner_b, base_b, "other.md", b"# Refunds\nRefunds take thirty days here.").status_code == 201

        ask_a = f"/workspaces/{workspace_a}/assistant"
        answered = api.call(agent_a, "POST", f"{ask_a}/ask", {"question": "How long do refunds take?"})
        assert answered.status_code == 200, answered.text
        body = answered.json()
        sources = body["answer"]["sources"]
        assert body["answer"]["grounded"] is True
        # A heading on its own is joined to the text under it (see knowledge_text.py).
        assert [s["excerpt"] for s in sources] == ["# Refunds\nRefunds take five working days."]
        assert 0.3 < sources[0]["similarity"] <= 1
        assert "thirty" not in gemini.generate_calls[-1][1]

        conversation = body["conversation_id"]
        detail = api.call(agent_a, "GET", f"{ask_a}/conversations/{conversation}")
        assert [m["role"] for m in detail.json()["messages"]] == ["USER", "ASSISTANT"]
        assert api.call(owner_a, "GET", f"{ask_a}/conversations/{conversation}").status_code == 404
        assert api.call(owner_b, "GET", f"/workspaces/{workspace_b}/assistant/conversations/{conversation}").status_code == 404
        assert api.call(customer_a, "POST", f"{ask_a}/ask", {"question": "Refunds?"}).status_code == 403
    finally:
        app.dependency_overrides.pop(get_gemini, None)
        app.dependency_overrides.pop(get_rag_settings, None)
