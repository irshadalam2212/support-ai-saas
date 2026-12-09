"""Analytics for the support team: ticket volume and response times, and (owners and admins) AI usage."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceAccess, require_workspace_scope
from app.db.session import get_db
from app.schemas.analytics import AnalyticsResponse
from app.services.analytics import build_analytics
from app.services.tickets import MANAGER_ROLES, STAFF_ROLES

router = APIRouter(prefix="/workspaces/{workspace_id}/analytics", tags=["analytics"])

PERIODS = (7, 30, 90)
staff_access = require_workspace_scope(*STAFF_ROLES)


@router.get("", response_model=AnalyticsResponse, summary="Ticket and AI numbers for the last 7, 30 or 90 days (staff)")
def get_analytics(
    days: int = Query(default=30, description="7, 30 or 90"),
    access: WorkspaceAccess = Depends(staff_access),
    db: Session = Depends(get_db),
) -> AnalyticsResponse:
    if days not in PERIODS:
        raise HTTPException(status_code=422, detail="days must be 7, 30 or 90")
    return build_analytics(db, access.workspace.id, days, include_ai=access.membership.role in MANAGER_ROLES)
