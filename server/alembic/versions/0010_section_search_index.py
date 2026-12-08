"""Add an approximate nearest-neighbour (HNSW) index for section search.

Revision ID: 0010_section_search_index
Revises: 0009_ai_history_privacy
Create Date: 2026-12-08

Cosine distance, matching the <=> operator used by the search. PostgreSQL uses
the index only when it expects it to be faster; small workspaces keep using an
exact scan.

An HNSW index finds the nearest vectors first and applies the WHERE clause
(this workspace, Ready documents, current model) afterwards, which could leave
fewer than top-k rows. The search therefore turns on pgvector's iterative scan
(strict order) for its own transaction, so it keeps reading until it has enough
matching rows. Needs pgvector 0.8 or later.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0010_section_search_index"
down_revision: Union[str, None] = "0009_ai_history_privacy"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """CREATE INDEX ix_document_chunks_embedding_hnsw ON public.document_chunks
        USING hnsw (embedding extensions.vector_cosine_ops)"""
    )


def downgrade() -> None:
    op.execute("DROP INDEX public.ix_document_chunks_embedding_hnsw")
