"""Add knowledge base documents and their sections.

Revision ID: 0006_knowledge_base
Revises: 0005_customers_and_tickets
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0006_knowledge_base"
down_revision: Union[str, None] = "0005_customers_and_tickets"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Sections are only ever replaced as a whole, never edited.
API_PRIVILEGES = {
    "knowledge_sources": "SELECT, INSERT, UPDATE, DELETE",
    "document_chunks": "SELECT, INSERT, DELETE",
}

# The workspace chosen for the current transaction. Unset or empty matches no rows.
CURRENT_WORKSPACE = "(select nullif(current_setting('app.workspace_id', true), '')::uuid)"
MAX_SOURCE_BYTES = 5 * 1024 * 1024


def _uuid(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _timestamp(name: str, *, nullable: bool = False) -> sa.Column:
    default = None if nullable else sa.text("now()")
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, server_default=default)


def upgrade() -> None:
    op.create_table(
        "knowledge_sources",
        _uuid("id"),
        _uuid("workspace_id"),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=512), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="PENDING"),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        _uuid("uploaded_by", nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        _timestamp("processing_started_at", nullable=True),
        _timestamp("processed_at", nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'READY', 'FAILED')", name="ck_knowledge_sources_status"
        ),
        sa.CheckConstraint(
            "mime_type IN ('application/pdf', 'text/plain', 'text/markdown')",
            name="ck_knowledge_sources_mime_type",
        ),
        sa.CheckConstraint(
            f"size_bytes > 0 AND size_bytes <= {MAX_SOURCE_BYTES}", name="ck_knowledge_sources_size"
        ),
        sa.CheckConstraint("length(btrim(title)) > 0", name="ck_knowledge_sources_title_nonempty"),
        sa.CheckConstraint("length(content_sha256) = 64", name="ck_knowledge_sources_sha256"),
        sa.CheckConstraint(
            "chunk_count IS NULL OR chunk_count >= 0", name="ck_knowledge_sources_chunk_count"
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_knowledge_sources_attempts"),
        sa.ForeignKeyConstraint(["workspace_id"], ["public.workspaces.id"], ondelete="CASCADE"),
        # The document is kept when the uploader's account is deleted.
        sa.ForeignKeyConstraint(["uploaded_by"], ["public.profiles.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_knowledge_sources_workspace_id"),
        sa.UniqueConstraint(
            "workspace_id", "content_sha256", name="uq_knowledge_sources_workspace_sha256"
        ),
        sa.UniqueConstraint("storage_path", name="uq_knowledge_sources_storage_path"),
        schema="public",
    )
    op.create_index(
        "ix_knowledge_sources_workspace_created",
        "knowledge_sources",
        ["workspace_id", "created_at"],
        schema="public",
    )
    op.create_index(
        "ix_knowledge_sources_workspace_status",
        "knowledge_sources",
        ["workspace_id", "status"],
        schema="public",
    )

    op.create_table(
        "document_chunks",
        _uuid("id"),
        _uuid("workspace_id"),
        _uuid("source_id"),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column(
            "metadata", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        _timestamp("created_at"),
        sa.CheckConstraint("chunk_index >= 0", name="ck_document_chunks_index"),
        sa.CheckConstraint("length(btrim(content)) > 0", name="ck_document_chunks_content_nonempty"),
        # Includes workspace_id, so a section can never belong to another workspace's document.
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["public.knowledge_sources.workspace_id", "public.knowledge_sources.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id", "chunk_index", name="uq_document_chunks_source_index"),
        schema="public",
    )
    op.create_index(
        "ix_document_chunks_workspace_source",
        "document_chunks",
        ["workspace_id", "source_id"],
        schema="public",
    )

    for table, privileges in API_PRIVILEGES.items():
        # Reachable only through FastAPI. Supabase grants browser roles every
        # privilege on new tables, so that must be revoked.
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON public.{table} FROM anon, authenticated")
        op.execute(f"GRANT {privileges} ON public.{table} TO supportai_app")
        op.execute(
            f"""CREATE POLICY {table}_api_workspace ON public.{table}
            FOR ALL TO supportai_app
            USING (workspace_id = {CURRENT_WORKSPACE})
            WITH CHECK (workspace_id = {CURRENT_WORKSPACE})"""
        )


def downgrade() -> None:
    # Dropping a table also drops its policies, grants, and indexes.
    for table in reversed(API_PRIVILEGES):
        op.drop_table(table, schema="public")
