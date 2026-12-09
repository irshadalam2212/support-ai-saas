"""Thumbs up or down on an assistant answer, from the person who was given it."""

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.ai import AIConversation, AIFeedback, AIMessage


def _own_answer(db: Session, workspace_id: UUID, user_id: UUID, audience: str, message_id: UUID) -> bool:
    """Only an answer in the person's own conversation, started where they are now."""
    return db.scalar(
        select(AIMessage.id)
        .join(
            AIConversation,
            (AIConversation.workspace_id == AIMessage.workspace_id) & (AIConversation.id == AIMessage.conversation_id),
        )
        .where(
            AIMessage.workspace_id == workspace_id,
            AIMessage.id == message_id,
            AIMessage.role == "ASSISTANT",
            AIConversation.created_by == user_id,
            AIConversation.audience == audience,
        )
    ) is not None


def _existing(db: Session, workspace_id: UUID, user_id: UUID, message_id: UUID) -> AIFeedback | None:
    return db.scalar(
        select(AIFeedback).where(
            AIFeedback.workspace_id == workspace_id, AIFeedback.message_id == message_id, AIFeedback.user_id == user_id
        )
    )


def save_feedback(
    db: Session, workspace_id: UUID, user_id: UUID, audience: str, message_id: UUID, rating: str, reason: str | None,
) -> AIFeedback | None:
    """Adds or replaces the person's rating. None when it isn't their answer."""
    if not _own_answer(db, workspace_id, user_id, audience, message_id):
        return None
    for attempt in range(2):
        row = _existing(db, workspace_id, user_id, message_id)
        if row is None:
            row = AIFeedback(
                id=uuid4(), workspace_id=workspace_id, message_id=message_id, user_id=user_id, audience=audience,
                rating=rating, reason=reason,
            )
            db.add(row)
        else:
            row.rating, row.reason, row.updated_at = rating, reason, datetime.now(UTC)
        try:
            db.commit()
            return row
        except IntegrityError:
            # The same person rated at the same moment (two tabs): the second one replaces it.
            db.rollback()
    return None


def remove_feedback(db: Session, workspace_id: UUID, user_id: UUID, audience: str, message_id: UUID) -> bool:
    """Takes back the rating. False when it isn't the person's answer."""
    if not _own_answer(db, workspace_id, user_id, audience, message_id):
        return False
    db.execute(
        delete(AIFeedback).where(
            AIFeedback.workspace_id == workspace_id, AIFeedback.message_id == message_id, AIFeedback.user_id == user_id
        )
    )
    db.commit()
    return True


def feedback_by_message(
    db: Session, workspace_id: UUID, user_id: UUID, message_ids: Sequence[UUID],
) -> dict[UUID, AIFeedback]:
    if not message_ids:
        return {}
    rows = db.scalars(
        select(AIFeedback).where(
            AIFeedback.workspace_id == workspace_id,
            AIFeedback.user_id == user_id,
            AIFeedback.message_id.in_(list(message_ids)),
        )
    )
    return {row.message_id: row for row in rows}
