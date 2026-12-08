"""The assistant agent: document visibility, reply outcomes, and handover to a ticket.

Revision ID: 0011_ai_agent
Revises: 0010_section_search_index
Create Date: 2026-12-08

- knowledge_sources.visibility: INTERNAL (support team only) or CUSTOMERS (also
  used to answer customers). Every existing document starts INTERNAL, so nothing
  is shown to customers until an owner or admin chooses to.
- ai_messages.outcome and .steps: what kind of reply an answer was, and a short
  record of how it was reached (intent, retries, whether it was checked). No text.
- ai_conversations.ticket_id: the ticket a customer's conversation was handed
  over to. Same workspace only; cleared if the ticket is deleted.
- ai_conversations.audience (STAFF or CUSTOMER): conversations are shown and
  continued only where they were started. Existing ones are STAFF.
- ai_usage_logs.audience: who a call answered, so customers have their own daily
  limit. Null for the worker and for older rows (counted as the team's).
- New usage operations for the agent's extra model calls.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0011_ai_agent"
down_revision: Union[str, None] = "0010_section_search_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OUTCOMES = ("ANSWERED", "CLARIFY", "NOT_FOUND", "UNVERIFIED", "TICKET_STATUS", "HANDOVER", "CHAT")
OPERATIONS_BEFORE = ("EMBED_DOCUMENT", "EMBED_QUERY", "GENERATE_ANSWER")
# EMBED_REWRITE is the search for a rewritten question: kept apart from EMBED_QUERY,
# which counts questions for the limits.
NEW_OPERATIONS = ("UNDERSTAND", "REWRITE", "EMBED_REWRITE", "VERIFY")
OPERATIONS_AFTER = OPERATIONS_BEFORE + NEW_OPERATIONS


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def upgrade() -> None:
    op.execute("ALTER TABLE public.knowledge_sources ADD COLUMN visibility varchar(10) NOT NULL DEFAULT 'INTERNAL'")
    op.execute(
        "ALTER TABLE public.knowledge_sources ADD CONSTRAINT ck_knowledge_sources_visibility "
        "CHECK (visibility IN ('INTERNAL', 'CUSTOMERS'))"
    )

    op.execute("ALTER TABLE public.ai_messages ADD COLUMN outcome varchar(20)")
    op.execute("ALTER TABLE public.ai_messages ADD COLUMN steps jsonb")
    op.execute(
        "ALTER TABLE public.ai_messages ADD CONSTRAINT ck_ai_messages_outcome "
        f"CHECK (outcome IS NULL OR (role = 'ASSISTANT' AND {_one_of('outcome', OUTCOMES)}))"
    )
    op.execute(
        "ALTER TABLE public.ai_messages ADD CONSTRAINT ck_ai_messages_steps_on_answers "
        "CHECK (steps IS NULL OR role = 'ASSISTANT')"
    )

    op.execute("ALTER TABLE public.ai_conversations ADD COLUMN ticket_id uuid")
    op.execute(
        "ALTER TABLE public.ai_conversations ADD CONSTRAINT fk_ai_conversations_ticket "
        "FOREIGN KEY (workspace_id, ticket_id) REFERENCES public.tickets (workspace_id, id) "
        "ON DELETE SET NULL (ticket_id)"
    )

    op.execute("ALTER TABLE public.ai_conversations ADD COLUMN audience varchar(10) NOT NULL DEFAULT 'STAFF'")
    op.execute(
        "ALTER TABLE public.ai_conversations ADD CONSTRAINT ck_ai_conversations_audience "
        "CHECK (audience IN ('STAFF', 'CUSTOMER'))"
    )

    op.execute("ALTER TABLE public.ai_usage_logs ADD COLUMN audience varchar(10)")
    op.execute(
        "ALTER TABLE public.ai_usage_logs ADD CONSTRAINT ck_ai_usage_logs_audience "
        "CHECK (audience IS NULL OR audience IN ('STAFF', 'CUSTOMER'))"
    )
    op.execute("ALTER TABLE public.ai_usage_logs DROP CONSTRAINT ck_ai_usage_logs_operation")
    op.execute(
        "ALTER TABLE public.ai_usage_logs ADD CONSTRAINT ck_ai_usage_logs_operation "
        f"CHECK ({_one_of('operation', OPERATIONS_AFTER)})"
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM public.ai_usage_logs WHERE {_one_of('operation', NEW_OPERATIONS)}")
    op.execute("ALTER TABLE public.ai_usage_logs DROP CONSTRAINT ck_ai_usage_logs_operation")
    op.execute(
        "ALTER TABLE public.ai_usage_logs ADD CONSTRAINT ck_ai_usage_logs_operation "
        f"CHECK ({_one_of('operation', OPERATIONS_BEFORE)})"
    )
    op.execute("ALTER TABLE public.ai_usage_logs DROP CONSTRAINT ck_ai_usage_logs_audience")
    op.execute("ALTER TABLE public.ai_usage_logs DROP COLUMN audience")
    op.execute("ALTER TABLE public.ai_conversations DROP CONSTRAINT ck_ai_conversations_audience")
    op.execute("ALTER TABLE public.ai_conversations DROP COLUMN audience")
    op.execute("ALTER TABLE public.ai_conversations DROP CONSTRAINT fk_ai_conversations_ticket")
    op.execute("ALTER TABLE public.ai_conversations DROP COLUMN ticket_id")
    op.execute("ALTER TABLE public.ai_messages DROP CONSTRAINT ck_ai_messages_steps_on_answers")
    op.execute("ALTER TABLE public.ai_messages DROP CONSTRAINT ck_ai_messages_outcome")
    op.execute("ALTER TABLE public.ai_messages DROP COLUMN steps")
    op.execute("ALTER TABLE public.ai_messages DROP COLUMN outcome")
    op.execute("ALTER TABLE public.knowledge_sources DROP CONSTRAINT ck_knowledge_sources_visibility")
    op.execute("ALTER TABLE public.knowledge_sources DROP COLUMN visibility")
