from fastapi import APIRouter

from app.api.v1.endpoints.analytics import router as analytics_router
from app.api.v1.endpoints.assistant import router as assistant_router
from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.customers import router as customers_router
from app.api.v1.endpoints.health import router as health_router
from app.api.v1.endpoints.help import router as help_router
from app.api.v1.endpoints.invitations import router as invitations_router
from app.api.v1.endpoints.knowledge import router as knowledge_router
from app.api.v1.endpoints.members import router as members_router
from app.api.v1.endpoints.profiles import router as profiles_router
from app.api.v1.endpoints.ticket_ai import router as ticket_ai_router
from app.api.v1.endpoints.ticket_messages import router as ticket_messages_router
from app.api.v1.endpoints.tickets import assignees_router
from app.api.v1.endpoints.tickets import router as tickets_router
from app.api.v1.endpoints.workspaces import router as workspaces_router

api_router = APIRouter()
api_router.include_router(health_router, tags=["health"])
api_router.include_router(auth_router)
api_router.include_router(profiles_router)
api_router.include_router(invitations_router)
api_router.include_router(workspaces_router)
api_router.include_router(members_router)
api_router.include_router(customers_router)
api_router.include_router(tickets_router)
api_router.include_router(ticket_messages_router)
api_router.include_router(ticket_ai_router)
api_router.include_router(assignees_router)
api_router.include_router(knowledge_router)
api_router.include_router(assistant_router)
api_router.include_router(help_router)
api_router.include_router(analytics_router)
