"""Finding the sections most likely to answer a question, in one workspace only."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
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
) -> list[RetrievedSection]:
    """The closest sections by cosine similarity, best first, above the threshold.

    Row Level Security already limits the session to the workspace; the explicit
    filter keeps the query correct on its own. Only Ready documents and vectors
    from the configured model are searched, so models are never mixed.
    """
    distance = cosine_distance(DocumentChunk.embedding, query_vector(question_vector, EMBEDDING_DIMENSIONS))
    rows = db.execute(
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
        .order_by(distance, DocumentChunk.id)
        .limit(top_k)
    ).all()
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
