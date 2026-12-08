"""Add assistant conversations, answer sources, and AI usage logs.

Revision ID: 0007_ai_conversations
Revises: 0006_knowledge_base
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0007_ai_conversations"
down_revision: Union[str, None] = "0006_knowledge_base"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Messages, sources, and usage are a record: added, never edited or deleted by the API.
API_PRIVILEGES = {
    "ai_conversations": "SELECT, INSERT, UPDATE",
    "ai_messages": "SELECT, INSERT",
    "ai_message_sources": "SELECT, INSERT",
    "ai_usage_logs": "SELECT, INSERT",
}

# The workspace chosen for the current transaction. Unset or empty matches no rows.
CURRENT_WORKSPACE = "(select nullif(current_setting('app.workspace_id', true), '')::uuid)"


def _uuid(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))


def _profile_reference(column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["public.profiles.id"], ondelete="SET NULL")


def upgrade() -> None:
    # Lets an answer's sources point at a section of the same workspace only.
    op.create_unique_constraint(
        "uq_document_chunks_workspace_id", "document_chunks", ["workspace_id", "id"], schema="public"
    )

    op.create_table(
        "ai_conversations",
        _uuid("id"),
        _uuid("workspace_id"),
        _uuid("created_by", nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint("length(btrim(title)) > 0", name="ck_ai_conversations_title_nonempty"),
        sa.ForeignKeyConstraint(["workspace_id"], ["public.workspaces.id"], ondelete="CASCADE"),
        _profile_reference("created_by"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_ai_conversations_workspace_id"),
        schema="public",
    )
    op.create_index(
        "ix_ai_conversations_workspace_creator",
        "ai_conversations",
        ["workspace_id", "created_by", "updated_at"],
        schema="public",
    )

    op.create_table(
        "ai_messages",
        _uuid("id"),
        _uuid("workspace_id"),
        _uuid("conversation_id"),
        sa.Column("role", sa.String(length=10), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("grounded", sa.Boolean(), nullable=True),
        sa.Column("model", sa.String(length=100), nullable=True),
        _timestamp("created_at"),
        sa.CheckConstraint("role IN ('USER', 'ASSISTANT')", name="ck_ai_messages_role"),
        sa.CheckConstraint(
            "length(btrim(content)) > 0 AND length(content) <= 20000", name="ck_ai_messages_content_length"
        ),
        sa.CheckConstraint(
            "(role = 'ASSISTANT') = (grounded IS NOT NULL)", name="ck_ai_messages_grounded_on_answers"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "conversation_id"],
            ["public.ai_conversations.workspace_id", "public.ai_conversations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_ai_messages_workspace_id"),
        schema="public",
    )
    op.create_index(
        "ix_ai_messages_conversation",
        "ai_messages",
        ["workspace_id", "conversation_id", "created_at"],
        schema="public",
    )

    op.create_table(
        "ai_message_sources",
        _uuid("id"),
        _uuid("workspace_id"),
        _uuid("message_id"),
        _uuid("chunk_id", nullable=True),
        _uuid("source_id", nullable=True),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("similarity", sa.Float(), nullable=False),
        sa.Column("cited", sa.Boolean(), nullable=False),
        sa.Column("document_title", sa.String(length=200), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=False),
        sa.Column("location", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.CheckConstraint("rank >= 1", name="ck_ai_message_sources_rank"),
        sa.CheckConstraint("similarity >= -1 AND similarity <= 1", name="ck_ai_message_sources_similarity"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "message_id"],
            ["public.ai_messages.workspace_id", "public.ai_messages.id"],
            ondelete="CASCADE",
        ),
        # The copies of title and excerpt stay when the document is deleted; only
        # the link is cleared (PostgreSQL 15 or newer).
        sa.ForeignKeyConstraint(
            ["workspace_id", "chunk_id"],
            ["public.document_chunks.workspace_id", "public.document_chunks.id"],
            name="fk_ai_message_sources_chunk",
            ondelete="SET NULL (chunk_id)",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["public.knowledge_sources.workspace_id", "public.knowledge_sources.id"],
            name="fk_ai_message_sources_source",
            ondelete="SET NULL (source_id)",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("message_id", "rank", name="uq_ai_message_sources_message_rank"),
        schema="public",
    )
    op.create_index(
        "ix_ai_message_sources_message", "ai_message_sources", ["workspace_id", "message_id"], schema="public"
    )

    op.create_table(
        "ai_usage_logs",
        _uuid("id"),
        _uuid("workspace_id"),
        _uuid("user_id", nullable=True),
        sa.Column("operation", sa.String(length=30), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        _timestamp("created_at"),
        sa.CheckConstraint(
            "operation IN ('EMBED_DOCUMENT', 'EMBED_QUERY', 'GENERATE_ANSWER')", name="ck_ai_usage_logs_operation"
        ),
        sa.CheckConstraint("item_count >= 0", name="ck_ai_usage_logs_item_count"),
        sa.ForeignKeyConstraint(["workspace_id"], ["public.workspaces.id"], ondelete="CASCADE"),
        _profile_reference("user_id"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
    )
    op.create_index(
        "ix_ai_usage_logs_workspace_created", "ai_usage_logs", ["workspace_id", "created_at"], schema="public"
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
    op.drop_constraint("uq_document_chunks_workspace_id", "document_chunks", schema="public")
