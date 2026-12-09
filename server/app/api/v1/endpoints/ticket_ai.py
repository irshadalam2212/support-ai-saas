"""AI help on one ticket for the support team: summary, suggested reply, suggested priority and category.

Staff only. Customers never see any of it, because it can draw on internal notes. Nothing
here changes the ticket (apart from saving the summary and the latest suggestion) or sends anything.
"""

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from app.ai.gemini import GeminiClient, get_gemini
from app.ai.rag_chain import AssistantError
from app.api.deps import WorkspaceAccess
from app.api.v1.endpoints.tickets import staff_access
from app.core.config import get_settings
from app.db.session import get_db
from app.schemas.ticket_ai import ClassificationResponse, ReplySuggestionResponse, TicketSummaryResponse
from app.services import ticket_ai
from app.services.ticket_ai import ToolSettings
from app.services.tickets import find_ticket, get_viewer

router = APIRouter(prefix="/workspaces/{workspace_id}/tickets/{ticket_number}/ai", tags=["ticket-ai"])

TicketNumber = Path(ge=1, le=2_147_483_647)


def get_tool_settings() -> ToolSettings:
    settings = get_settings()
    return ToolSettings(
        top_k=settings.rag_top_k, min_similarity=settings.rag_min_similarity, daily_limit=settings.ai_tools_daily_limit
    )


def _run(call):
    try:
        return call()
    except AssistantError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from None


@router.get("/summary", response_model=TicketSummaryResponse, summary="The saved summary of a ticket (staff)")
def get_summary(
    ticket_number: int = TicketNumber,
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> TicketSummaryResponse:
    viewer = get_viewer(db, access)
    return ticket_ai.summary_state(db, viewer, find_ticket(db, viewer, ticket_number))


@router.post("/summary", response_model=TicketSummaryResponse, summary="Write or refresh a ticket's summary (staff)")
def write_summary(
    ticket_number: int = TicketNumber,
    access: WorkspaceAccess = Depends(staff_access),
    gemini: GeminiClient = Depends(get_gemini),
    tools: ToolSettings = Depends(get_tool_settings),
    db: Session = Depends(get_db),
) -> TicketSummaryResponse:
    viewer = get_viewer(db, access)
    return _run(lambda: ticket_ai.summarize(db, gemini, tools, viewer, ticket_number))


@router.post(
    "/reply-suggestion", response_model=ReplySuggestionResponse, summary="A draft reply to the customer (staff; not saved or sent)",
)
def reply_suggestion(
    ticket_number: int = TicketNumber,
    access: WorkspaceAccess = Depends(staff_access),
    gemini: GeminiClient = Depends(get_gemini),
    tools: ToolSettings = Depends(get_tool_settings),
    db: Session = Depends(get_db),
) -> ReplySuggestionResponse:
    viewer = get_viewer(db, access)
    return _run(lambda: ticket_ai.suggest_reply(db, gemini, tools, viewer, ticket_number))


@router.get(
    "/classification", response_model=ClassificationResponse, summary="The last suggested priority and category (staff)",
)
def get_classification(
    ticket_number: int = TicketNumber,
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> ClassificationResponse:
    viewer = get_viewer(db, access)
    return ticket_ai.classification_state(db, viewer, find_ticket(db, viewer, ticket_number))


@router.post(
    "/classification", response_model=ClassificationResponse, summary="Suggest a priority and category (staff; changes nothing)",
)
def suggest_classification(
    ticket_number: int = TicketNumber,
    access: WorkspaceAccess = Depends(staff_access),
    gemini: GeminiClient = Depends(get_gemini),
    tools: ToolSettings = Depends(get_tool_settings),
    db: Session = Depends(get_db),
) -> ClassificationResponse:
    viewer = get_viewer(db, access)
    return _run(lambda: ticket_ai.classify(db, gemini, tools, viewer, ticket_number))
