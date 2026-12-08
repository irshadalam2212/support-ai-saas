"""Finding the sections most likely to answer a question, in one workspace only."""

from dataclasses import dataclass
from collections.abc import Collection
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.vector import cosine_distance, query_vector
from app.models.knowledge import EMBEDDING_DIMENSIONS, DocumentChunk, KnowledgeSource


@dataclass(frozen=True)
class RetrievedSection:
    chunk_id: UUID
    source_id: UUID
    document_title: str
    content: str
    metadata: dict[str, Any]
    similarity: float


def search_sections(
    db: Session,
    workspace_id: UUID,
    question_vector: list[float],
    *,
    model: str,
    top_k: int,
    min_similarity: float,
    source_ids: Collection[UUID] | None = None,
    visibility: str | None = None,
) -> list[RetrievedSection]:
    """The closest sections by cosine similarity, best first, above the threshold.

    Row Level Security already limits the session to the workspace; the explicit
    filter keeps the query correct on its own. Only Ready documents and vectors
    from the configured model are searched, so models are never mixed.
    `source_ids` limits the search to those documents, and `visibility` to documents
    shared that way (CUSTOMERS for answers given to customers).
    """
    if db.get_bind().dialect.name == "postgresql":
        # With the HNSW index (migration 0010), keep scanning until top_k rows pass the
        # filters below, in exact distance order. Lasts until the transaction ends.
        db.execute(text("SELECT set_config('hnsw.iterative_scan', 'strict_order', true)"))
    distance = cosine_distance(DocumentChunk.embedding, query_vector(question_vector, EMBEDDING_DIMENSIONS))
    query = (
        select(
            DocumentChunk.id,
            DocumentChunk.source_id,
            KnowledgeSource.title,
            DocumentChunk.content,
            DocumentChunk.chunk_metadata,
            (1.0 - distance).label("similarity"),
        )
        .join(
            KnowledgeSource,
            (KnowledgeSource.id == DocumentChunk.source_id) & (KnowledgeSource.workspace_id == DocumentChunk.workspace_id),
        )
        .where(
            DocumentChunk.workspace_id == workspace_id,
            KnowledgeSource.status == "READY",
            DocumentChunk.embedding_model == model,
            DocumentChunk.embedding.is_not(None),
        )
        # Distance alone: an HNSW index can only provide this order.
        .order_by(distance)
        .limit(top_k)
    )
    if source_ids is not None:
        query = query.where(DocumentChunk.source_id.in_(list(source_ids)))
    if visibility is not None:
        query = query.where(KnowledgeSource.visibility == visibility)
    rows = db.execute(query).all()
    return [
        RetrievedSection(
            chunk_id=row.id,
            source_id=row.source_id,
            document_title=row.title,
            content=row.content,
            metadata=row.chunk_metadata or {},
            similarity=max(-1.0, min(1.0, float(row.similarity))),
        )
        for row in rows
        if row.similarity >= min_similarity
    ]
