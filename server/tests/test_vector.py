"""The vector column type and cosine distance, on the SQLite test database."""

import hashlib
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.db.vector import Vector, cosine_distance, query_vector
from app.models.knowledge import EMBEDDING_DIMENSIONS, DocumentChunk, KnowledgeSource
from app.models.profile import Profile
from app.models.workspace import Workspace
from sqlite_db import create_sqlite_engine


def _vector(*leading: float) -> list[float]:
    return list(leading) + [0.0] * (EMBEDDING_DIMENSIONS - len(leading))


def test_sections_are_found_in_order_of_similarity():
    engine = create_sqlite_engine()
    workspace, source, owner = uuid4(), uuid4(), uuid4()
    with Session(engine) as db:
        db.add(Profile(id=owner, email="o@a.test"))
        db.flush()
        db.add(Workspace(id=workspace, name="A", slug="a", created_by=owner))
        db.flush()
        db.add(KnowledgeSource(
            id=source, workspace_id=workspace, title="T", file_name="t.md", storage_path="p", mime_type="text/markdown",
            size_bytes=1, content_sha256=hashlib.sha256(b"t").hexdigest(),
        ))
        db.flush()
        for index, vector in enumerate([_vector(0, 1), _vector(1, 0), None]):
            db.add(DocumentChunk(
                id=uuid4(), workspace_id=workspace, source_id=source, chunk_index=index, content=f"S{index}",
                char_count=2, chunk_metadata={}, embedding=vector, embedding_model="m" if vector else None,
            ))
        db.commit()

        distance = cosine_distance(DocumentChunk.embedding, query_vector(_vector(1, 0.2), EMBEDDING_DIMENSIONS))
        rows = db.execute(
            select(DocumentChunk.content, (1.0 - distance).label("similarity"))
            .where(DocumentChunk.embedding.is_not(None))
            .order_by(distance)
        ).all()
        stored = db.scalar(select(DocumentChunk.embedding).where(DocumentChunk.chunk_index == 1))
    engine.dispose()
    assert [row.content for row in rows] == ["S1", "S0"]
    assert rows[0].similarity == pytest.approx(0.9806, abs=1e-3)
    assert stored == _vector(1, 0)


def test_postgresql_always_names_the_pgvector_schema():
    distance = cosine_distance(DocumentChunk.embedding, query_vector(_vector(1), EMBEDDING_DIMENSIONS))
    sql = str(select(distance).compile(dialect=postgresql.psycopg.dialect()))
    assert "OPERATOR(extensions.<=>)" in sql and "AS extensions.vector(768)" in sql


def test_a_vector_of_the_wrong_size_is_refused_before_it_is_sent():
    with pytest.raises(ValueError, match="Expected 768 values, got 2"):
        Vector(EMBEDDING_DIMENSIONS).process_bind_param([1.0, 2.0], None)
