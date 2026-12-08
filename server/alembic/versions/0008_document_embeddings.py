"""Add an embedding to each document section.

Revision ID: 0008_document_embeddings
Revises: 0007_ai_conversations
Create Date: 2026-12-08

Model: gemini-embedding-001, shortened to 768 values (confirmed with
`python -m app.services.check_gemini`). Changing the model or size needs a new
migration and re-embedding every section; vectors are never mixed.

No search index yet: an exact search within one workspace is fast at this size,
and an approximate (HNSW) index is added once real query plans call for one.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0008_document_embeddings"
down_revision: Union[str, None] = "0007_ai_conversations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DIMENSIONS = 768


def upgrade() -> None:
    # Supabase keeps extensions in their own schema; both already exist there.
    op.execute("CREATE SCHEMA IF NOT EXISTS extensions")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions")
    # The API role names the type and operator with their schema, so it needs to see it.
    op.execute("GRANT USAGE ON SCHEMA extensions TO supportai_app")

    op.execute(f"ALTER TABLE public.document_chunks ADD COLUMN embedding extensions.vector({DIMENSIONS})")
    op.execute("ALTER TABLE public.document_chunks ADD COLUMN embedding_model varchar(100)")
    op.execute(
        """ALTER TABLE public.document_chunks ADD CONSTRAINT ck_document_chunks_embedding_model
        CHECK ((embedding IS NULL) = (embedding_model IS NULL))"""
    )
    # Sections are replaced as a whole, never edited, so the API needs no UPDATE here.


def downgrade() -> None:
    op.execute("ALTER TABLE public.document_chunks DROP CONSTRAINT ck_document_chunks_embedding_model")
    op.execute("ALTER TABLE public.document_chunks DROP COLUMN embedding_model")
    op.execute("ALTER TABLE public.document_chunks DROP COLUMN embedding")
    # The extension and the schema are Supabase's; they are left in place.
    op.execute("REVOKE USAGE ON SCHEMA extensions FROM supportai_app")
