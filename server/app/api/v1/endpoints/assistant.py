"""The AI assistant: questions answered from the workspace's knowledge base, with sources.

Staff only (owners, admins, agents). Each person sees only their own conversations.
Replies come from the agent (app/ai/agent.py), without the handover to a ticket
that customers get.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.ai.gemini import GeminiClient, get_gemini
from app.ai.rag_chain import AssistantError, RagSettings, answer_question
from app.api.deps import WorkspaceAccess, require_workspace_scope
from app.core.config import get_settings
from app.db.session import get_db
from app.models.ai import AIFeedback, AIMessage, AIMessageSource
from app.schemas.assistant import (
    AnswerSource,
    FeedbackRequest,
    FeedbackResponse,
    AskRequest,
    AskResponse,
    AssistantMessage,
    ConversationDetail,
    ConversationListResponse,
    ConversationSummary,
)
from app.services.feedback import feedback_by_message, remove_feedback, save_feedback
from app.services.conversations import (
    delete_own_conversation,
    messages_with_sources,
    own_conversation,
    recent_conversations,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/assistant", tags=["assistant"])

staff_access = require_workspace_scope("OWNER", "ADMIN", "AGENT")


def get_rag_settings() -> RagSettings:
    settings = get_settings()
    return RagSettings(
        top_k=settings.rag_top_k,
        min_similarity=settings.rag_min_similarity,
        daily_limit=settings.ai_daily_question_limit,
        customer_daily_limit=settings.ai_customer_workspace_daily_limit,
    )


def _message(message: AIMessage, sources: list[AIMessageSource], feedback: AIFeedback | None = None) -> AssistantMessage:
    return AssistantMessage(
        id=message.id,
        role=message.role,
        content=message.content,
        grounded=message.grounded,
        outcome=message.outcome,
        created_at=message.created_at,
        feedback=FeedbackResponse(rating=feedback.rating, reason=feedback.reason) if feedback else None,
        sources=[
            AnswerSource(
                rank=s.rank, cited=s.cited, similarity=round(s.similarity, 4), document_title=s.document_title,
                excerpt=s.excerpt, location=s.location or {}, source_id=s.source_id, chunk_id=s.chunk_id,
            )
            for s in sorted(sources, key=lambda s: s.rank)
        ],
    )


@router.post("/ask", response_model=AskResponse, summary="Ask a question about the knowledge base")
def ask(
    payload: AskRequest,
    access: WorkspaceAccess = Depends(staff_access),
    gemini: GeminiClient = Depends(get_gemini),
    rag: RagSettings = Depends(get_rag_settings),
    db: Session = Depends(get_db),
) -> AskResponse:
    try:
        conversation, question, answer, sources = answer_question(
            db, gemini, rag,
            workspace_id=access.workspace.id,
            user_id=access.membership.user_id,
            question=payload.question,
            conversation_id=payload.conversation_id,
            source_ids=payload.source_ids,
        )
    except AssistantError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from None
    return AskResponse(
        conversation_id=conversation.id,
        question=_message(question, []),
        answer=_message(answer, sources),
    )


@router.get("/conversations", response_model=ConversationListResponse, summary="Your recent conversations")
def list_conversations(
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> ConversationListResponse:
    rows = recent_conversations(db, access.workspace.id, access.membership.user_id, "STAFF")
    return ConversationListResponse(items=[
        ConversationSummary(id=c.id, title=c.title, created_at=c.created_at, updated_at=c.updated_at) for c in rows
    ])


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail, summary="One of your conversations")
def get_conversation(
    conversation_id: UUID,
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> ConversationDetail:
    conversation = own_conversation(db, access.workspace.id, access.membership.user_id, conversation_id, "STAFF")
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    messages, by_message = messages_with_sources(db, access.workspace.id, conversation.id)
    ratings = feedback_by_message(db, access.workspace.id, access.membership.user_id, [m.id for m in messages])
    return ConversationDetail(
        id=conversation.id,
        title=conversation.title,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        messages=[_message(m, by_message.get(m.id, []), ratings.get(m.id)) for m in messages],
    )


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete one of your conversations, with its messages and sources",
)
def delete_conversation(
    conversation_id: UUID,
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> None:
    if not delete_own_conversation(db, access.workspace.id, access.membership.user_id, conversation_id, "STAFF"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")


@router.put(
    "/messages/{message_id}/feedback",
    response_model=FeedbackResponse,
    summary="Rate one of your answers (replaces an earlier rating)",
)
def rate_answer(
    message_id: UUID,
    payload: FeedbackRequest,
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> FeedbackResponse:
    row = save_feedback(
        db, access.workspace.id, access.membership.user_id, "STAFF", message_id, payload.rating, payload.reason
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Answer not found")
    return FeedbackResponse(rating=row.rating, reason=row.reason)


@router.delete(
    "/messages/{message_id}/feedback", status_code=status.HTTP_204_NO_CONTENT, summary="Take back your rating",
)
def take_back_rating(
    message_id: UUID,
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> None:
    if not remove_feedback(db, access.workspace.id, access.membership.user_id, "STAFF", message_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Answer not found")
