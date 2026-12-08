"""Reading and deleting a person's own assistant conversations, for staff and customers alike.

Every lookup names the audience, so a conversation is only seen where it was started:
staff answers never appear on Get help after someone's role changes.
"""

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.ai import AIConversation, AIMessage, AIMessageSource
from app.models.support import Ticket

RECENT_CONVERSATIONS = 50


def recent_conversations(db: Session, workspace_id: UUID, user_id: UUID, audience: str) -> list[AIConversation]:
    return list(db.scalars(
        select(AIConversation)
        .where(
            AIConversation.workspace_id == workspace_id,
            AIConversation.created_by == user_id,
            AIConversation.audience == audience,
        )
        .order_by(AIConversation.updated_at.desc(), AIConversation.id)
        .limit(RECENT_CONVERSATIONS)
    ).all())


def own_conversation(
    db: Session, workspace_id: UUID, user_id: UUID, conversation_id: UUID, audience: str,
) -> AIConversation | None:
    return db.scalar(
        select(AIConversation).where(
            AIConversation.workspace_id == workspace_id,
            AIConversation.id == conversation_id,
            AIConversation.created_by == user_id,
            AIConversation.audience == audience,
        )
    )


def messages_with_sources(
    db: Session, workspace_id: UUID, conversation_id: UUID,
) -> tuple[list[AIMessage], dict[UUID, list[AIMessageSource]]]:
    """The conversation's messages, oldest first, and each answer's sources."""
    messages = list(db.scalars(
        select(AIMessage)
        .where(AIMessage.workspace_id == workspace_id, AIMessage.conversation_id == conversation_id)
        .order_by(AIMessage.created_at, AIMessage.id)
    ).all())
    sources = db.scalars(
        select(AIMessageSource).where(
            AIMessageSource.workspace_id == workspace_id,
            AIMessageSource.message_id.in_([m.id for m in messages]),
        )
    ).all()
    by_message: dict[UUID, list[AIMessageSource]] = {}
    for source in sources:
        by_message.setdefault(source.message_id, []).append(source)
    return messages, by_message


def delete_own_conversation(
    db: Session, workspace_id: UUID, user_id: UUID, conversation_id: UUID, audience: str,
) -> bool:
    """Deletes it with its messages and sources. False when it isn't theirs or doesn't exist."""
    removed = db.execute(
        delete(AIConversation).where(
            AIConversation.workspace_id == workspace_id,
            AIConversation.id == conversation_id,
            AIConversation.created_by == user_id,
            AIConversation.audience == audience,
        )
    ).rowcount
    if removed:
        db.commit()
    return bool(removed)


def ticket_numbers(db: Session, workspace_id: UUID, conversations: list[AIConversation]) -> dict[UUID, int]:
    """The number of the ticket each handed-over conversation became, by ticket id."""
    ids = [c.ticket_id for c in conversations if c.ticket_id is not None]
    if not ids:
        return {}
    rows = db.execute(select(Ticket.id, Ticket.number).where(Ticket.workspace_id == workspace_id, Ticket.id.in_(ids)))
    return {row.id: row.number for row in rows}
