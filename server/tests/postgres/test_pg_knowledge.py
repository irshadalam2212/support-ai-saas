"""Knowledge base tables on real PostgreSQL: isolation, privileges, and integrity."""

import hashlib
import json
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError

TABLES = ("knowledge_sources", "document_chunks")


def _insert(connection, table: str, **values) -> None:
    columns = ", ".join(values)
    placeholders = ", ".join(f":{name}" for name in values)
    connection.execute(text(f"INSERT INTO public.{table} ({columns}) VALUES ({placeholders})"), values)


def _source(workspace, **changes) -> dict:
    source_id = uuid4()
    return {
        "id": source_id, "workspace_id": workspace, "title": "Refunds", "file_name": "refunds.md",
        "storage_path": f"{workspace}/{source_id}/refunds.md", "mime_type": "text/markdown",
        "size_bytes": 120, "content_sha256": hashlib.sha256(source_id.bytes).hexdigest(), **changes,
    }


def _chunk(workspace, source, **changes) -> dict:
    return {
        "id": uuid4(), "workspace_id": workspace, "source_id": source, "chunk_index": 0,
        "content": "Refunds take five days.", "char_count": 23, **changes,
    }


def _tenant(database, connection, label: str) -> dict:
    """A workspace with an owner, one document, and one section of it."""
    ids = {"workspace": uuid4(), "owner": database.new_user()}
    _insert(connection, "profiles", id=ids["owner"])
    _insert(
        connection, "workspaces",
        id=ids["workspace"], name=label, slug=f"kb-{ids['workspace'].hex}", created_by=ids["owner"],
    )
    _insert(connection, "workspace_members", workspace_id=ids["workspace"], user_id=ids["owner"], role="OWNER")
    source = _source(ids["workspace"], uploaded_by=ids["owner"])
    ids["source"], ids["sha256"] = source["id"], source["content_sha256"]
    _insert(connection, "knowledge_sources", **source)
    _insert(connection, "document_chunks", **_chunk(ids["workspace"], ids["source"]))
    return ids


@pytest.fixture
def tenants(database):
    # The owner connection is not limited by Row Level Security, which allows setup.
    with database.owner.begin() as connection:
        created = _tenant(database, connection, "A"), _tenant(database, connection, "B")
    yield created
    with database.owner.begin() as connection:
        for tenant in created:
            connection.execute(text("DELETE FROM public.workspaces WHERE id = :id"), {"id": tenant["workspace"]})


@pytest.fixture(scope="module")
def api_engine(database):
    engine = database.api_engine()
    yield engine
    engine.dispose()


def _scope(connection, tenant: dict) -> None:
    connection.execute(
        text("SELECT set_config('app.workspace_id', :id, true)"), {"id": str(tenant["workspace"])}
    )


def _workspaces_in(connection, table: str) -> set:
    return {row[0] for row in connection.execute(text(f"SELECT workspace_id FROM public.{table}"))}


# Browser roles


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_the_browser_cannot_reach_knowledge_tables(database, tenants, role, table):
    for statement in (f"SELECT * FROM public.{table}", f"DELETE FROM public.{table}"):
        with database.as_role(role, tenants[0]["owner"]) as connection:
            with pytest.raises(ProgrammingError, match="permission denied"):
                connection.execute(text(statement))


@pytest.mark.parametrize("table", TABLES)
def test_knowledge_tables_have_row_level_security(database, table):
    with database.owner.connect() as connection:
        assert connection.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(:name)"), {"name": f"public.{table}"}
        ) is True


# Workspace isolation for the API role


@pytest.mark.parametrize("table", TABLES)
def test_without_a_chosen_workspace_the_api_sees_nothing(api_engine, tenants, table):
    with api_engine.begin() as connection:
        assert _workspaces_in(connection, table) == set()


@pytest.mark.parametrize("table", TABLES)
def test_the_api_sees_only_the_chosen_workspace(api_engine, tenants, table):
    for tenant in tenants:
        with api_engine.begin() as connection:
            _scope(connection, tenant)
            # No WHERE clause: the database itself does the filtering.
            assert _workspaces_in(connection, table) == {tenant["workspace"]}


def test_the_api_cannot_change_or_delete_another_workspaces_documents(api_engine, tenants):
    a, b = tenants
    with api_engine.begin() as connection:
        _scope(connection, a)
        for statement in (
            "UPDATE public.knowledge_sources SET status = 'FAILED' WHERE id = :id",
            "DELETE FROM public.knowledge_sources WHERE id = :id",
            "DELETE FROM public.document_chunks WHERE source_id = :id",
        ):
            assert connection.execute(text(statement), {"id": b["source"]}).rowcount == 0, statement


@pytest.mark.parametrize("table", TABLES)
def test_the_api_cannot_insert_into_another_workspace(api_engine, tenants, table):
    a, b = tenants
    values = _source(b["workspace"]) if table == "knowledge_sources" else _chunk(b["workspace"], b["source"], chunk_index=5)
    with api_engine.connect() as connection:
        _scope(connection, a)
        with pytest.raises(ProgrammingError, match="row-level security"):
            _insert(connection, table, **values)


def test_the_api_can_manage_its_own_documents(api_engine, tenants):
    a, _ = tenants
    with api_engine.begin() as connection:
        _scope(connection, a)
        source = _source(a["workspace"])
        _insert(connection, "knowledge_sources", **source)
        _insert(connection, "document_chunks", **_chunk(a["workspace"], source["id"]))
        connection.execute(
            text("UPDATE public.knowledge_sources SET status = 'READY', chunk_count = 1 WHERE id = :id"),
            {"id": source["id"]},
        )
        assert connection.execute(
            text("DELETE FROM public.document_chunks WHERE source_id = :id"), {"id": source["id"]}
        ).rowcount == 1
        assert connection.execute(
            text("DELETE FROM public.knowledge_sources WHERE id = :id"), {"id": source["id"]}
        ).rowcount == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE public.document_chunks SET content = 'Edited'",
        "TRUNCATE public.knowledge_sources",
        "DROP TABLE public.document_chunks",
    ],
)
def test_the_api_role_cannot_edit_sections_or_drop_tables(api_engine, tenants, statement):
    with api_engine.connect() as connection:
        _scope(connection, tenants[0])
        with pytest.raises(ProgrammingError, match="permission denied|must be owner"):
            connection.execute(text(statement))


# Integrity, checked as the owner so that only constraints can refuse


def _refused(database, table: str, constraint: str | None = None, **values) -> None:
    with database.owner.connect() as connection:
        with pytest.raises(IntegrityError, match=constraint):
            _insert(connection, table, **values)


def test_a_section_cannot_attach_to_another_workspaces_document(database, tenants):
    a, b = tenants
    _refused(database, "document_chunks", **_chunk(a["workspace"], b["source"], chunk_index=3))


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"status": "DONE"}, "ck_knowledge_sources_status"),
        ({"mime_type": "image/png"}, "ck_knowledge_sources_mime_type"),
        ({"size_bytes": 0}, "ck_knowledge_sources_size"),
        ({"size_bytes": 5 * 1024 * 1024 + 1}, "ck_knowledge_sources_size"),
        ({"title": "  "}, "ck_knowledge_sources_title_nonempty"),
        ({"content_sha256": "abc"}, "ck_knowledge_sources_sha256"),
        ({"attempts": -1}, "ck_knowledge_sources_attempts"),
    ],
)
def test_invalid_documents_are_rejected(database, tenants, changes, constraint):
    _refused(database, "knowledge_sources", constraint, **_source(tenants[0]["workspace"], **changes))


def test_the_same_file_is_unique_within_a_workspace_only(database, tenants):
    a, b = tenants
    _refused(
        database, "knowledge_sources", "uq_knowledge_sources_workspace_sha256",
        **_source(a["workspace"], content_sha256=a["sha256"]),
    )
    with database.owner.begin() as connection:
        _insert(connection, "knowledge_sources", **_source(b["workspace"], content_sha256=a["sha256"]))


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"chunk_index": 0}, "uq_document_chunks_source_index"),
        ({"chunk_index": -1, "content": "x"}, "ck_document_chunks_index"),
        ({"chunk_index": 9, "content": "  "}, "ck_document_chunks_content_nonempty"),
    ],
)
def test_invalid_sections_are_rejected(database, tenants, changes, constraint):
    a, _ = tenants
    _refused(database, "document_chunks", constraint, **_chunk(a["workspace"], a["source"], **changes))


def test_section_metadata_defaults_to_an_empty_object(database, tenants):
    a, _ = tenants
    with database.owner.connect() as connection:
        assert connection.scalar(
            text("SELECT metadata FROM public.document_chunks WHERE source_id = :id"), {"id": a["source"]}
        ) == {}
        connection.execute(
            text("UPDATE public.document_chunks SET metadata = CAST(:m AS jsonb) WHERE source_id = :id"),
            {"m": json.dumps({"page": 3}), "id": a["source"]},
        )
        connection.rollback()


def test_deleting_a_document_removes_its_sections_only(database, tenants):
    a, b = tenants
    with database.owner.begin() as connection:
        connection.execute(text("DELETE FROM public.knowledge_sources WHERE id = :id"), {"id": a["source"]})
        assert _workspaces_in(connection, "document_chunks") == {b["workspace"]}


def test_deleting_a_workspace_removes_its_knowledge_base_only(database, tenants):
    a, b = tenants
    with database.owner.begin() as connection:
        connection.execute(text("DELETE FROM public.workspaces WHERE id = :id"), {"id": a["workspace"]})
        for table in TABLES:
            remaining = _workspaces_in(connection, table)
            assert a["workspace"] not in remaining and b["workspace"] in remaining, table


def test_deleting_the_uploaders_profile_keeps_the_document(database, tenants):
    a, _ = tenants
    uploader = database.new_user()
    source = _source(a["workspace"], uploaded_by=uploader)
    with database.owner.begin() as connection:
        _insert(connection, "profiles", id=uploader)
        _insert(connection, "knowledge_sources", **source)
        connection.execute(text("DELETE FROM public.profiles WHERE id = :id"), {"id": uploader})
        assert connection.scalar(
            text("SELECT uploaded_by FROM public.knowledge_sources WHERE id = :id"), {"id": source["id"]}
        ) is None
