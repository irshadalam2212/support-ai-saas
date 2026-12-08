"""Let people delete their assistant conversations, and clear quotes from deleted documents.

Revision ID: 0009_ai_history_privacy
Revises: 0008_document_embeddings
Create Date: 2026-12-08

- DELETE on ai_conversations: someone deletes one of their own conversations; its
  messages and sources go with it through the existing ON DELETE CASCADE keys.
- UPDATE of the excerpt column only, on ai_message_sources: when a document is
  deleted, the text it quoted into chat history is cleared. Nothing else in a
  saved answer can be changed.

Row Level Security still limits both to the current workspace. Needs no pgvector.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0009_ai_history_privacy"
down_revision: Union[str, None] = "0008_document_embeddings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("GRANT DELETE ON public.ai_conversations TO supportai_app")
    op.execute("GRANT UPDATE (excerpt) ON public.ai_message_sources TO supportai_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (excerpt) ON public.ai_message_sources FROM supportai_app")
    op.execute("REVOKE DELETE ON public.ai_conversations FROM supportai_app")
