"""Answer feedback, ticket summaries, suggested replies, and ticket classification.

Revision ID: 0012_ai_tools_feedback
Revises: 0011_ai_agent
Create Date: 2026-12-09

- ai_feedback: a person's thumbs up or down on one assistant answer, with an
  optional reason from a fixed list. No free text. One row per person per answer.
- tickets.category: what a ticket is about, from a fixed list, set by staff.
  CATEGORY_CHANGED joins the ticket history events.
- tickets.ai_summary*: the saved summary of a ticket, and how far through the
  conversation it was written, so staff can see when it is out of date.
- tickets.ai_suggested_*: the last priority and category the AI suggested. They
  change nothing until staff accept them.
- New usage operations for these features. TOOL_REQUEST is the one row per
  request that the limits count (like EMBED_QUERY for questions).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_ai_tools_feedback"
down_revision: Union[str, None] = "0011_ai_agent"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CURRENT_WORKSPACE = "(select nullif(current_setting('app.workspace_id', true), '')::uuid)"

CATEGORIES = ("BILLING", "TECHNICAL", "ACCOUNT", "ORDER", "FEEDBACK", "OTHER")
PRIORITIES = ("LOW", "MEDIUM", "HIGH", "URGENT")
REASONS = ("INCORRECT", "INCOMPLETE", "NOT_RELEVANT", "OTHER")
OPERATIONS_BEFORE = (
    "EMBED_DOCUMENT", "EMBED_QUERY", "GENERATE_ANSWER", "UNDERSTAND", "REWRITE", "EMBED_REWRITE", "VERIFY",
)
NEW_OPERATIONS = ("TOOL_REQUEST", "SUMMARIZE", "SUGGEST_REPLY", "CLASSIFY", "EMBED_TOOL")
EVENTS_BEFORE = ("CREATED", "STATUS_CHANGED", "PRIORITY_CHANGED", "ASSIGNEE_CHANGED")
EVENTS_AFTER = EVENTS_BEFORE + ("CATEGORY_CHANGED",)


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def upgrade() -> None:
    op.create_table(
        "ai_feedback",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("audience", sa.String(length=10), nullable=False),
        sa.Column("rating", sa.String(length=4), nullable=False),
        sa.Column("reason", sa.String(length=20), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("rating IN ('UP', 'DOWN')", name="ck_ai_feedback_rating"),
        sa.CheckConstraint("audience IN ('STAFF', 'CUSTOMER')", name="ck_ai_feedback_audience"),
        sa.CheckConstraint(
            f"reason IS NULL OR (rating = 'DOWN' AND {_one_of('reason', REASONS)})", name="ck_ai_feedback_reason"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["public.workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "message_id"],
            ["public.ai_messages.workspace_id", "public.ai_messages.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["public.profiles.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "message_id", "user_id", name="uq_ai_feedback_message_user"),
        schema="public",
    )
    op.create_index("ix_ai_feedback_workspace_created", "ai_feedback", ["workspace_id", "created_at"], schema="public")
    op.execute("ALTER TABLE public.ai_feedback ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.ai_feedback FROM anon, authenticated")
    # A person may change or take back their own rating. The rows say nothing else.
    op.execute("GRANT SELECT, INSERT, UPDATE (rating, reason, updated_at), DELETE ON public.ai_feedback TO supportai_app")
    op.execute(
        f"""CREATE POLICY ai_feedback_api_workspace ON public.ai_feedback
        FOR ALL TO supportai_app
        USING (workspace_id = {CURRENT_WORKSPACE})
        WITH CHECK (workspace_id = {CURRENT_WORKSPACE})"""
    )

    op.execute("ALTER TABLE public.tickets ADD COLUMN category varchar(20)")
    op.execute(
        f"ALTER TABLE public.tickets ADD CONSTRAINT ck_tickets_category CHECK (category IS NULL OR {_one_of('category', CATEGORIES)})"
    )
    op.execute("ALTER TABLE public.tickets ADD COLUMN ai_summary text")
    op.execute("ALTER TABLE public.tickets ADD COLUMN ai_summary_at timestamptz")
    op.execute("ALTER TABLE public.tickets ADD COLUMN ai_summary_through timestamptz")
    op.execute(
        "ALTER TABLE public.tickets ADD CONSTRAINT ck_tickets_ai_summary CHECK "
        "((ai_summary IS NULL) = (ai_summary_at IS NULL) AND (ai_summary IS NULL) = (ai_summary_through IS NULL))"
    )
    op.execute("ALTER TABLE public.tickets ADD COLUMN ai_suggested_priority varchar(10)")
    op.execute("ALTER TABLE public.tickets ADD COLUMN ai_suggested_category varchar(20)")
    op.execute("ALTER TABLE public.tickets ADD COLUMN ai_suggested_at timestamptz")
    op.execute(
        f"ALTER TABLE public.tickets ADD CONSTRAINT ck_tickets_ai_suggestion CHECK "
        f"((ai_suggested_at IS NULL) = (ai_suggested_priority IS NULL) "
        f"AND (ai_suggested_at IS NULL) = (ai_suggested_category IS NULL) "
        f"AND (ai_suggested_priority IS NULL OR {_one_of('ai_suggested_priority', PRIORITIES)}) "
        f"AND (ai_suggested_category IS NULL OR {_one_of('ai_suggested_category', CATEGORIES)}))"
    )

    op.execute("ALTER TABLE public.ticket_events DROP CONSTRAINT ck_ticket_events_type")
    op.execute(
        f"ALTER TABLE public.ticket_events ADD CONSTRAINT ck_ticket_events_type CHECK ({_one_of('event_type', EVENTS_AFTER)})"
    )

    op.execute("ALTER TABLE public.ai_usage_logs DROP CONSTRAINT ck_ai_usage_logs_operation")
    op.execute(
        "ALTER TABLE public.ai_usage_logs ADD CONSTRAINT ck_ai_usage_logs_operation "
        f"CHECK ({_one_of('operation', OPERATIONS_BEFORE + NEW_OPERATIONS)})"
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM public.ai_usage_logs WHERE {_one_of('operation', NEW_OPERATIONS)}")
    op.execute("ALTER TABLE public.ai_usage_logs DROP CONSTRAINT ck_ai_usage_logs_operation")
    op.execute(
        "ALTER TABLE public.ai_usage_logs ADD CONSTRAINT ck_ai_usage_logs_operation "
        f"CHECK ({_one_of('operation', OPERATIONS_BEFORE)})"
    )
    op.execute("DELETE FROM public.ticket_events WHERE event_type = 'CATEGORY_CHANGED'")
    op.execute("ALTER TABLE public.ticket_events DROP CONSTRAINT ck_ticket_events_type")
    op.execute(
        f"ALTER TABLE public.ticket_events ADD CONSTRAINT ck_ticket_events_type CHECK ({_one_of('event_type', EVENTS_BEFORE)})"
    )
    op.execute("ALTER TABLE public.tickets DROP CONSTRAINT ck_tickets_ai_suggestion")
    op.execute("ALTER TABLE public.tickets DROP CONSTRAINT ck_tickets_ai_summary")
    op.execute("ALTER TABLE public.tickets DROP CONSTRAINT ck_tickets_category")
    for column in (
        "ai_suggested_at", "ai_suggested_category", "ai_suggested_priority",
        "ai_summary_through", "ai_summary_at", "ai_summary", "category",
    ):
        op.execute(f"ALTER TABLE public.tickets DROP COLUMN {column}")
    op.drop_table("ai_feedback", schema="public")
