"""Assistant tables and vector search on real PostgreSQL: isolation, privileges, integrity."""

import hashlib
import math
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from app.db.vector import cosine_distance, query_vector
from app.db.workspace_context import use_workspace
from app.models.knowledge import EMBEDDING_DIMENSIONS, DocumentChunk

TABLES = ("ai_conversations", "ai_messages", "ai_message_sources", "ai_usage_logs", "ai_feedback")


def _insert(connection, table: str, **values) -> None:
    columns = ", ".join(values)
    placeholders = ", ".join(f":{name}" for name in values)
    connection.execute(text(f"INSERT INTO public.{table} ({columns}) VALUES ({placeholders})"), values)


def _tenant(database, connection, label: str) -> dict:
    """A workspace with one document section, and one question answered from it."""
    ids = {name: uuid4() for name in ("workspace", "source", "chunk", "conversation", "question", "answer", "customer", "ticket")}
    ids["owner"] = database.new_user()
    _insert(connection, "profiles", id=ids["owner"])
    _insert(connection, "workspaces", id=ids["workspace"], name=label, slug=f"ai-{ids['workspace'].hex}", created_by=ids["owner"])
    _insert(
        connection, "knowledge_sources",
        id=ids["source"], workspace_id=ids["workspace"], title="Refunds", file_name="r.md",
        storage_path=f"{ids['workspace']}/{ids['source']}/r.md", mime_type="text/markdown", size_bytes=10,
        content_sha256=hashlib.sha256(ids["source"].bytes).hexdigest(),
    )
    _insert(
        connection, "document_chunks",
        id=ids["chunk"], workspace_id=ids["workspace"], source_id=ids["source"], chunk_index=0,
        content="Refunds take five days.", char_count=23,
    )
    _insert(connection, "customers", id=ids["customer"], workspace_id=ids["workspace"], name="Customer", email="c@ai.test")
    _insert(connection, "tickets", id=ids["ticket"], workspace_id=ids["workspace"], number=1, customer_id=ids["customer"], subject="Help")
    _insert(connection, "ai_conversations", id=ids["conversation"], workspace_id=ids["workspace"], created_by=ids["owner"], title="Refunds?")
    _insert(connection, "ai_messages", id=ids["question"], workspace_id=ids["workspace"], conversation_id=ids["conversation"], role="USER", content="How long?")
    _insert(
        connection, "ai_messages",
        id=ids["answer"], workspace_id=ids["workspace"], conversation_id=ids["conversation"], role="ASSISTANT",
        content="Five days [1].", grounded=True, model="flash",
    )
    _insert(
        connection, "ai_message_sources",
        id=uuid4(), workspace_id=ids["workspace"], message_id=ids["answer"], chunk_id=ids["chunk"], source_id=ids["source"],
        rank=1, similarity=0.82, cited=True, document_title="Refunds", excerpt="Refunds take five days.",
    )
    _insert(connection, "ai_feedback", id=uuid4(), workspace_id=ids["workspace"], message_id=ids["answer"], user_id=ids["owner"], audience="STAFF", rating="UP")
    _insert(connection, "ai_usage_logs", id=uuid4(), workspace_id=ids["workspace"], user_id=ids["owner"], operation="GENERATE_ANSWER", model="flash", input_tokens=100, output_tokens=5)
    return ids


@pytest.fixture
def tenants(database):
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
    connection.execute(text("SELECT set_config('app.workspace_id', :id, true)"), {"id": str(tenant["workspace"])})


def _workspaces_in(connection, table: str) -> set:
    return {row[0] for row in connection.execute(text(f"SELECT workspace_id FROM public.{table}"))}


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_the_browser_cannot_reach_ai_tables(database, tenants, role, table):
    for statement in (f"SELECT * FROM public.{table}", f"DELETE FROM public.{table}"):
        with database.as_role(role, tenants[0]["owner"]) as connection:
            with pytest.raises(ProgrammingError, match="permission denied"):
                connection.execute(text(statement))


@pytest.mark.parametrize("table", TABLES)
def test_the_api_sees_only_the_chosen_workspace(api_engine, tenants, table):
    with api_engine.begin() as connection:
        assert _workspaces_in(connection, table) == set()
    for tenant in tenants:
        with api_engine.begin() as connection:
            _scope(connection, tenant)
            assert _workspaces_in(connection, table) == {tenant["workspace"]}


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE public.ai_messages SET content = 'Edited'",
        "DELETE FROM public.ai_messages",
        "UPDATE public.ai_message_sources SET cited = false",
        "DELETE FROM public.ai_message_sources",
        "UPDATE public.ai_usage_logs SET input_tokens = 0",
        "DELETE FROM public.ai_usage_logs",
        # Only the quoted excerpt of a source may be changed (cleared when its document goes).
        "UPDATE public.ai_message_sources SET document_title = 'Edited'",
    ],
)
def test_the_record_of_answers_and_usage_cannot_be_rewritten(api_engine, tenants, statement):
    with api_engine.connect() as connection:
        _scope(connection, tenants[0])
        with pytest.raises(ProgrammingError, match="permission denied"):
            connection.execute(text(statement))


def test_the_api_cannot_add_to_another_workspaces_conversation(api_engine, tenants):
    a, b = tenants
    with api_engine.connect() as connection:
        _scope(connection, a)
        with pytest.raises(ProgrammingError, match="row-level security"):
            _insert(connection, "ai_messages", id=uuid4(), workspace_id=b["workspace"], conversation_id=b["conversation"], role="USER", content="Hi")


def _refused(database, table, constraint=None, **values):
    with database.owner.connect() as connection:
        with pytest.raises(IntegrityError, match=constraint):
            _insert(connection, table, **values)


def test_sources_cannot_point_at_another_workspaces_sections(database, tenants):
    a, b = tenants
    _refused(
        database, "ai_message_sources", "fk_ai_message_sources_chunk",
        id=uuid4(), workspace_id=a["workspace"], message_id=a["answer"], chunk_id=b["chunk"],
        rank=2, similarity=0.5, cited=False, document_title="X", excerpt="X",
    )
    _refused(
        database, "ai_messages",
        id=uuid4(), workspace_id=a["workspace"], conversation_id=b["conversation"], role="USER", content="Hi",
    )


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"role": "SYSTEM", "content": "x"}, "ck_ai_messages_role"),
        ({"role": "USER", "content": "  "}, "ck_ai_messages_content_length"),
        ({"role": "ASSISTANT", "content": "x"}, "ck_ai_messages_grounded_on_answers"),
        ({"role": "USER", "content": "x", "grounded": False}, "ck_ai_messages_grounded_on_answers"),
    ],
)
def test_invalid_messages_are_rejected(database, tenants, values, constraint):
    a, _ = tenants
    _refused(database, "ai_messages", constraint, id=uuid4(), workspace_id=a["workspace"], conversation_id=a["conversation"], **values)


def test_deleting_a_document_keeps_the_answer_and_its_quoted_source(database, tenants):
    a, b = tenants
    with database.owner.begin() as connection:
        connection.execute(text("DELETE FROM public.knowledge_sources WHERE id = :id"), {"id": a["source"]})
        rows = connection.execute(text("SELECT workspace_id, chunk_id, source_id, document_title, excerpt FROM public.ai_message_sources")).all()
    by_workspace = {row.workspace_id: row for row in rows}
    kept = by_workspace[a["workspace"]]
    assert (kept.chunk_id, kept.source_id, kept.document_title, kept.excerpt) == (None, None, "Refunds", "Refunds take five days.")
    assert by_workspace[b["workspace"]].chunk_id == b["chunk"]


def test_deleting_a_workspace_removes_its_assistant_history_only(database, tenants):
    a, b = tenants
    with database.owner.begin() as connection:
        connection.execute(text("DELETE FROM public.workspaces WHERE id = :id"), {"id": a["workspace"]})
        for table in TABLES:
            remaining = _workspaces_in(connection, table)
            assert a["workspace"] not in remaining and b["workspace"] in remaining, table


# Vector search (needs pgvector: run against a Supabase test project)


def _unit(*leading: float) -> list[float]:
    values = list(leading) + [0.0] * (EMBEDDING_DIMENSIONS - len(leading))
    length = math.sqrt(sum(v * v for v in values))
    return [v / length for v in values]


def test_vector_search_is_ranked_by_meaning_and_limited_to_the_workspace(pgvector, tenants, api_engine):
    a, b = tenants
    with Session(api_engine) as db:
        use_workspace(db, a["workspace"])
        for index, vector in enumerate([_unit(1, 0), _unit(0, 1), _unit(1, 1)], start=1):
            db.add(DocumentChunk(
                id=uuid4(), workspace_id=a["workspace"], source_id=a["source"], chunk_index=index,
                content=f"Section {index}", char_count=9, chunk_metadata={}, embedding=vector, embedding_model="m",
            ))
        db.commit()
    with Session(api_engine) as db:
        use_workspace(db, b["workspace"])
        db.add(DocumentChunk(
            id=uuid4(), workspace_id=b["workspace"], source_id=b["source"], chunk_index=1,
            content="Other workspace", char_count=15, chunk_metadata={}, embedding=_unit(1, 0), embedding_model="m",
        ))
        db.commit()

    with Session(api_engine) as db:
        use_workspace(db, a["workspace"])
        distance = cosine_distance(DocumentChunk.embedding, query_vector(_unit(1, 0.1), EMBEDDING_DIMENSIONS))
        rows = db.execute(
            select(DocumentChunk.content, (1.0 - distance).label("similarity"))
            .where(DocumentChunk.embedding.is_not(None))
            .order_by(distance)
        ).all()
        stored = db.scalar(select(DocumentChunk.embedding).where(DocumentChunk.chunk_index == 1))
    assert [row.content for row in rows] == ["Section 1", "Section 3", "Section 2"]
    assert rows[0].similarity > rows[1].similarity > rows[2].similarity
    assert len(stored) == EMBEDDING_DIMENSIONS and math.isclose(stored[0], 1.0, abs_tol=1e-6)


def test_a_vector_is_always_stored_with_its_model(pgvector, tenants):
    a, _ = tenants
    with pgvector.owner.connect() as connection:
        with pytest.raises(IntegrityError, match="ck_document_chunks_embedding_model"):
            connection.execute(
                text("UPDATE public.document_chunks SET embedding_model = 'm' WHERE id = :id"), {"id": a["chunk"]}
            )


def test_vectors_of_the_wrong_size_are_refused(pgvector, tenants):
    a, _ = tenants
    with pgvector.owner.connect() as connection:
        with pytest.raises(Exception, match="expected 768 dimensions"):
            connection.execute(
                text("UPDATE public.document_chunks SET embedding = '[1,2,3]', embedding_model = 'm' WHERE id = :id"),
                {"id": a["chunk"]},
            )


def test_questions_sent_at_the_same_moment_cannot_pass_the_limit_together(tenants, api_engine):
    """The limit check and the count are one locked step, so a burst gets exactly the allowance."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.ai.rag_chain import QUESTIONS_PER_MINUTE, AssistantError, _reserve

    tenant = tenants[0]
    burst = QUESTIONS_PER_MINUTE + 10
    start = Barrier(burst)

    def ask(_):
        with Session(api_engine, autoflush=False) as db:
            use_workspace(db, tenant["workspace"])
            start.wait()
            try:
                _reserve(db, tenant["workspace"], tenant["owner"], "gemini-embedding-001", daily_limit=1000)
                return 200
            except AssistantError as error:
                return error.status

    with ThreadPoolExecutor(max_workers=burst) as pool:
        outcomes = list(pool.map(ask, range(burst)))

    assert outcomes.count(200) == QUESTIONS_PER_MINUTE
    assert outcomes.count(429) == 10
    with api_engine.connect() as connection:
        _scope(connection, tenant)
        counted = connection.execute(
            text("SELECT count(*) FROM public.ai_usage_logs WHERE operation = 'EMBED_QUERY' AND user_id = :u"),
            {"u": tenant["owner"]},
        ).scalar()
    assert counted == QUESTIONS_PER_MINUTE


def _count(connection, table: str) -> int:
    return connection.execute(text(f"SELECT count(*) FROM public.{table}")).scalar()


def test_deleting_a_conversation_removes_its_messages_and_sources_in_this_workspace_only(database, tenants, api_engine):
    a, b = tenants
    with api_engine.begin() as connection:
        _scope(connection, a)
        # Another workspace's conversation is invisible, so nothing is deleted.
        assert connection.execute(text("DELETE FROM public.ai_conversations WHERE id = :id"), {"id": b["conversation"]}).rowcount == 0
        assert connection.execute(text("DELETE FROM public.ai_conversations WHERE id = :id"), {"id": a["conversation"]}).rowcount == 1
    with database.owner.connect() as connection:
        remaining = {
            table: {row[0] for row in connection.execute(text(f"SELECT workspace_id FROM public.{table}"))}
            for table in ("ai_conversations", "ai_messages", "ai_message_sources", "ai_usage_logs")
        }
    assert remaining["ai_conversations"] == remaining["ai_messages"] == remaining["ai_message_sources"] == {b["workspace"]}
    # Usage is a record of cost, not of the conversation, so it stays.
    assert remaining["ai_usage_logs"] == {a["workspace"], b["workspace"]}


def test_the_api_can_clear_quoted_excerpts_in_this_workspace_only(database, tenants, api_engine):
    a, b = tenants
    with api_engine.begin() as connection:
        _scope(connection, a)
        assert connection.execute(text("UPDATE public.ai_message_sources SET excerpt = ''")).rowcount == 1
    with database.owner.connect() as connection:
        excerpts = dict(connection.execute(text("SELECT workspace_id, excerpt FROM public.ai_message_sources")).all())
    assert excerpts == {a["workspace"]: "", b["workspace"]: "Refunds take five days."}


def test_indexed_search_returns_the_same_sections_as_an_exact_search(pgvector, tenants, api_engine):
    """With the HNSW index forced on, closer sections in another workspace must not crowd these out."""
    from app.ai.retriever import search_sections

    a, b = tenants
    with database_owner(pgvector) as connection:
        connection.execute(text("UPDATE public.knowledge_sources SET status = 'READY'"))
        connection.execute(text("DELETE FROM public.document_chunks"))
    # Workspace B has many sections very close to the question; workspace A has a few further away.
    for tenant, count, base in ((b, 300, 0.02), (a, 8, 0.6)):
        with Session(api_engine) as db:
            use_workspace(db, tenant["workspace"])
            for index in range(count):
                db.add(DocumentChunk(
                    id=uuid4(), workspace_id=tenant["workspace"], source_id=tenant["source"], chunk_index=index,
                    content=f"{tenant['workspace']} {index}", char_count=10, chunk_metadata={},
                    embedding=_unit(1, base + index * 0.01), embedding_model="m",
                ))
            db.commit()
    with database_owner(pgvector) as connection:
        connection.execute(text("ANALYZE public.document_chunks"))

    def search(force_index: bool):
        with Session(api_engine) as db:
            use_workspace(db, a["workspace"])
            db.execute(text(f"SET LOCAL enable_seqscan = {'off' if force_index else 'on'}"))
            db.execute(text(f"SET LOCAL enable_indexscan = {'on' if force_index else 'off'}"))
            if force_index:
                # Without these the planner may read the workspace's rows through the ordinary
                # index and sort them (it did on PostgreSQL 16), which never uses the HNSW index.
                # Only the vector index can return rows already in distance order.
                db.execute(text("SET LOCAL enable_sort = off"))
                db.execute(text("SET LOCAL enable_bitmapscan = off"))
            found = search_sections(db, a["workspace"], _unit(1, 0), model="m", top_k=6, min_similarity=-1)
            plan = " | ".join(row[0] for row in db.execute(text(
                "EXPLAIN SELECT id FROM public.document_chunks ORDER BY embedding OPERATOR(extensions.<=>) "
                "'[" + ",".join(str(v) for v in _unit(1, 0)) + "]'::extensions.vector LIMIT 6"
            )))
            return [s.chunk_id for s in found], plan

    indexed, plan = search(force_index=True)
    exact, _ = search(force_index=False)
    assert "ix_document_chunks_embedding_hnsw" in plan
    assert len(indexed) == 6 and indexed == exact


def database_owner(database):
    return database.owner.begin()


# The agent (migration 0011)


def test_agent_replies_keep_their_outcome_and_steps(database, tenants):
    a, _ = tenants
    message_id = uuid4()
    with database.owner.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO public.ai_messages (id, workspace_id, conversation_id, role, content, grounded, outcome, steps) "
                "VALUES (:id, :w, :c, 'ASSISTANT', 'Hello!', false, 'CHAT', CAST(:steps AS jsonb))"
            ),
            {"id": message_id, "w": a["workspace"], "c": a["conversation"], "steps": '{"intent": "CHAT"}'},
        )
        row = connection.execute(text("SELECT outcome, steps FROM public.ai_messages WHERE id = :id"), {"id": message_id}).one()
    assert row.outcome == "CHAT" and row.steps == {"intent": "CHAT"}


@pytest.mark.parametrize(
    ("role", "outcome", "steps", "constraint"),
    [
        ("USER", "ANSWERED", None, "ck_ai_messages_outcome"),
        ("ASSISTANT", "MAYBE", None, "ck_ai_messages_outcome"),
        ("USER", None, '{"intent": "QUESTION"}', "ck_ai_messages_steps_on_answers"),
    ],
)
def test_only_answers_have_an_outcome_and_steps(database, tenants, role, outcome, steps, constraint):
    a, _ = tenants
    with database.owner.connect() as connection:
        with pytest.raises(IntegrityError, match=constraint):
            connection.execute(
                text(
                    "INSERT INTO public.ai_messages (id, workspace_id, conversation_id, role, content, grounded, outcome, steps) "
                    "VALUES (:id, :w, :c, :role, 'x', :grounded, :outcome, CAST(:steps AS jsonb))"
                ),
                {
                    "id": uuid4(), "w": a["workspace"], "c": a["conversation"], "role": role,
                    "grounded": False if role == "ASSISTANT" else None, "outcome": outcome, "steps": steps,
                },
            )


def test_documents_start_staff_only_and_take_only_known_visibilities(database, tenants):
    a, _ = tenants
    with database.owner.connect() as connection:
        visibility = connection.execute(text("SELECT visibility FROM public.knowledge_sources WHERE id = :id"), {"id": a["source"]}).scalar_one()
        assert visibility == "INTERNAL"
        with pytest.raises(IntegrityError, match="ck_knowledge_sources_visibility"):
            connection.execute(text("UPDATE public.knowledge_sources SET visibility = 'PUBLIC' WHERE id = :id"), {"id": a["source"]})


def test_the_agents_usage_operations_are_accepted_and_others_refused(database, tenants):
    a, _ = tenants
    with database.owner.begin() as connection:
        for operation in ("UNDERSTAND", "REWRITE", "EMBED_REWRITE", "VERIFY"):
            _insert(connection, "ai_usage_logs", id=uuid4(), workspace_id=a["workspace"], operation=operation, model="m")
    _refused(database, "ai_usage_logs", "ck_ai_usage_logs_operation", id=uuid4(), workspace_id=a["workspace"], operation="GUESS", model="m")


def test_a_conversation_links_only_a_ticket_in_its_workspace_and_outlives_it(database, tenants):
    a, b = tenants
    link = text("UPDATE public.ai_conversations SET ticket_id = :t WHERE id = :c")
    with database.owner.connect() as connection:
        with pytest.raises(IntegrityError, match="fk_ai_conversations_ticket"):
            connection.execute(link, {"t": b["ticket"], "c": a["conversation"]})
    with database.owner.begin() as connection:
        connection.execute(link, {"t": a["ticket"], "c": a["conversation"]})
        connection.execute(text("DELETE FROM public.tickets WHERE id = :id"), {"id": a["ticket"]})
        row = connection.execute(text("SELECT workspace_id, ticket_id FROM public.ai_conversations WHERE id = :c"), {"c": a["conversation"]}).one()
    assert row.workspace_id == a["workspace"] and row.ticket_id is None


def test_conversations_and_usage_record_who_they_were_for(database, tenants):
    a, _ = tenants
    with database.owner.connect() as connection:
        audience = connection.execute(
            text("SELECT audience FROM public.ai_conversations WHERE id = :id"), {"id": a["conversation"]}
        ).scalar_one()
        assert audience == "STAFF"
        usage = connection.execute(
            text("SELECT audience FROM public.ai_usage_logs WHERE workspace_id = :w"), {"w": a["workspace"]}
        ).scalar_one()
        assert usage is None
    _refused(
        database, "ai_conversations", "ck_ai_conversations_audience",
        id=uuid4(), workspace_id=a["workspace"], title="x", audience="PUBLIC",
    )
    _refused(
        database, "ai_usage_logs", "ck_ai_usage_logs_audience",
        id=uuid4(), workspace_id=a["workspace"], operation="EMBED_QUERY", model="m", audience="PUBLIC",
    )


def test_customer_and_team_questions_are_counted_apart(tenants, api_engine):
    from app.ai.rag_chain import AssistantError, _reserve

    tenant = tenants[0]

    def reserve(audience, limit):
        with Session(api_engine, autoflush=False) as db:
            use_workspace(db, tenant["workspace"])
            try:
                _reserve(db, tenant["workspace"], tenant["owner"], "gemini-embedding-001", daily_limit=limit, audience=audience)
                return 200
            except AssistantError as error:
                return error.status

    # The fixture's older row has no audience and is not a question; one team question fills a limit of 1.
    assert reserve("STAFF", 1) == 200
    assert reserve("STAFF", 1) == 429
    assert reserve("CUSTOMER", 1) == 200
    assert reserve("CUSTOMER", 1) == 429
    assert reserve("STAFF", 2) == 200


# Feedback, summaries, suggestions and categories (migration 0012)


def test_a_person_can_change_or_take_back_a_rating_but_nothing_else_in_it(api_engine, tenants):
    a = tenants[0]
    with api_engine.begin() as connection:
        _scope(connection, a)
        connection.execute(text("UPDATE public.ai_feedback SET rating = 'DOWN', reason = 'INCORRECT', updated_at = now()"))
    for statement in (
        "UPDATE public.ai_feedback SET message_id = gen_random_uuid()",
        "UPDATE public.ai_feedback SET user_id = NULL",
        "UPDATE public.ai_feedback SET audience = 'CUSTOMER'",
    ):
        with api_engine.connect() as connection:
            _scope(connection, a)
            with pytest.raises(ProgrammingError, match="permission denied"):
                connection.execute(text(statement))
    with api_engine.begin() as connection:
        _scope(connection, a)
        assert connection.execute(text("DELETE FROM public.ai_feedback")).rowcount == 1


def test_feedback_is_one_per_person_per_answer_with_a_fixed_reason_list(database, tenants):
    a, _ = tenants
    row = dict(workspace_id=a["workspace"], message_id=a["answer"], user_id=a["owner"], audience="STAFF")
    _refused(database, "ai_feedback", "uq_ai_feedback_message_user", id=uuid4(), rating="UP", **row)
    other = {**row, "user_id": None}
    _refused(database, "ai_feedback", "ck_ai_feedback_rating", id=uuid4(), rating="MEH", **other)
    _refused(database, "ai_feedback", "ck_ai_feedback_reason", id=uuid4(), rating="UP", reason="OTHER", **other)
    _refused(database, "ai_feedback", "ck_ai_feedback_reason", id=uuid4(), rating="DOWN", reason="because", **other)
    _refused(database, "ai_feedback", "ck_ai_feedback_audience", id=uuid4(), rating="UP", **{**other, "audience": "PUBLIC"})


def test_feedback_cannot_point_at_another_workspaces_answer_and_goes_with_it(database, tenants, api_engine):
    a, b = tenants
    with api_engine.connect() as connection:
        _scope(connection, a)
        with pytest.raises(IntegrityError, match="ai_feedback_workspace_id_message_id_fkey"):
            _insert(connection, "ai_feedback", id=uuid4(), workspace_id=a["workspace"], message_id=b["answer"], user_id=None, audience="STAFF", rating="UP")
    with database.owner.begin() as connection:
        connection.execute(text("DELETE FROM public.ai_conversations WHERE id = :id"), {"id": a["conversation"]})
        assert _count(connection, "ai_feedback") >= 1  # the other workspace's rating stays
        assert connection.execute(text("SELECT count(*) FROM public.ai_feedback WHERE workspace_id = :w"), {"w": a["workspace"]}).scalar() == 0


def test_tickets_take_known_categories_and_whole_summaries_and_suggestions(database, tenants):
    a, _ = tenants
    update = "UPDATE public.tickets SET {} WHERE id = :id"
    with database.owner.connect() as connection:
        with pytest.raises(IntegrityError, match="ck_tickets_category"):
            connection.execute(text(update.format("category = 'MAGIC'")), {"id": a["ticket"]})
    with database.owner.connect() as connection:
        with pytest.raises(IntegrityError, match="ck_tickets_ai_summary"):
            connection.execute(text(update.format("ai_summary = 'text'")), {"id": a["ticket"]})
    with database.owner.connect() as connection:
        with pytest.raises(IntegrityError, match="ck_tickets_ai_suggestion"):
            connection.execute(text(update.format("ai_suggested_priority = 'HIGH', ai_suggested_at = now()")), {"id": a["ticket"]})
    with database.owner.connect() as connection:
        with pytest.raises(IntegrityError, match="ck_tickets_ai_suggestion"):
            connection.execute(
                text(update.format("ai_suggested_priority = 'SOON', ai_suggested_category = 'OTHER', ai_suggested_at = now()")),
                {"id": a["ticket"]},
            )
    with database.owner.begin() as connection:
        connection.execute(text(update.format(
            "category = 'BILLING', ai_summary = 's', ai_summary_at = now(), ai_summary_through = now(), "
            "ai_suggested_priority = 'HIGH', ai_suggested_category = 'OTHER', ai_suggested_at = now()"
        )), {"id": a["ticket"]})


def test_the_tools_usage_operations_and_category_events_are_accepted(database, tenants):
    a, _ = tenants
    with database.owner.begin() as connection:
        for operation in ("TOOL_REQUEST", "SUMMARIZE", "SUGGEST_REPLY", "CLASSIFY", "EMBED_TOOL"):
            _insert(connection, "ai_usage_logs", id=uuid4(), workspace_id=a["workspace"], operation=operation, model="m", audience="STAFF")
        _insert(connection, "ticket_events", id=uuid4(), workspace_id=a["workspace"], ticket_id=a["ticket"], event_type="CATEGORY_CHANGED", new_value="BILLING")
    _refused(
        database, "ticket_events", "ck_ticket_events_type",
        id=uuid4(), workspace_id=a["workspace"], ticket_id=a["ticket"], event_type="SOMETHING_ELSE",
    )


def test_analytics_run_on_postgres_inside_one_workspace(tenants, api_engine):
    from app.services.analytics import build_analytics

    a, b = tenants
    with Session(api_engine, autoflush=False) as db:
        use_workspace(db, a["workspace"])
        report = build_analytics(db, a["workspace"], 30, include_ai=True)
    assert report.tickets.created == 1 and report.tickets.open_now == 1 and report.tickets.by_status["OPEN"] == 1
    assert len(report.tickets.daily) == 30 and sum(d.created for d in report.tickets.daily) == 1
    assert report.ai is not None and report.ai.model_calls == 1 and report.ai.input_tokens == 100
    assert [(f.audience, f.rating, f.count) for f in report.ai.feedback] == [("STAFF", "UP", 1)]
    assert [(o.audience, o.outcome) for o in report.ai.outcomes] == []  # the fixture's answer has no outcome
    assert report.agents == []
    # The other workspace's rows never leak in.
    with Session(api_engine, autoflush=False) as db:
        use_workspace(db, b["workspace"])
        assert build_analytics(db, b["workspace"], 7, include_ai=False).ai is None
