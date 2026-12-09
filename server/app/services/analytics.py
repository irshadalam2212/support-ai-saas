"""Numbers for the Analytics page, worked out from tickets, messages and AI usage already stored.

Days are UTC days. Averages are read from at most MAX_ROWS tickets of the period, newest first.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, case, func, literal_column, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.ai import AIConversation, AIFeedback, AIMessage, AIUsageLog
from app.models.profile import Profile
from app.models.support import TICKET_CATEGORIES, TICKET_PRIORITIES, TICKET_STATUSES, Ticket, TicketMessage
from app.models.workspace import WorkspaceMember
from app.schemas.analytics import (
    AgentLoad,
    AIDay,
    AIUsage,
    AnalyticsResponse,
    FeedbackCount,
    OutcomeCount,
    Period,
    TicketDay,
    TicketTotals,
)
from app.services.tickets import STAFF_ROLES

MAX_ROWS = 20_000
OPEN_STATUSES = ("OPEN", "IN_PROGRESS", "WAITING_FOR_CUSTOMER")
TOP_AGENTS = 10


def _day_of(db: Session, column: ColumnElement) -> ColumnElement:
    """The UTC calendar day of a timestamp."""
    if db.get_bind().dialect.name == "postgresql":
        return func.date(func.timezone(literal_column("'UTC'"), column))
    return func.date(column)


def _as_date(value) -> date:
    return value if isinstance(value, date) and not isinstance(value, datetime) else date.fromisoformat(str(value)[:10])


def _naive(moment: datetime) -> datetime:
    return moment.replace(tzinfo=None) if moment.tzinfo else moment


def _hours(pairs: list[tuple[datetime, datetime]]) -> float | None:
    spans = [(_naive(end) - _naive(start)).total_seconds() for start, end in pairs if end is not None and start is not None]
    spans = [s for s in spans if s >= 0]
    return round(sum(spans) / len(spans) / 3600, 1) if spans else None


def _days(start: datetime, end: datetime) -> list[date]:
    first, last = start.date(), end.date()
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _tickets(db: Session, workspace_id: UUID, start: datetime, end: datetime) -> TicketTotals:
    in_workspace = Ticket.workspace_id == workspace_id
    created_in = and_(in_workspace, Ticket.created_at >= start)
    resolved_in = and_(in_workspace, Ticket.resolved_at >= start)

    by_status = dict.fromkeys(TICKET_STATUSES, 0)
    by_status.update(db.execute(select(Ticket.status, func.count()).where(in_workspace).group_by(Ticket.status)).all())
    by_priority = dict.fromkeys(TICKET_PRIORITIES, 0)
    by_priority.update(db.execute(select(Ticket.priority, func.count()).where(created_in).group_by(Ticket.priority)).all())
    by_category = dict.fromkeys(TICKET_CATEGORIES, 0)
    uncategorised = 0
    for category, count in db.execute(select(Ticket.category, func.count()).where(created_in).group_by(Ticket.category)):
        if category is None:
            uncategorised = count
        else:
            by_category[category] = count

    # Each expression is built once and used in both places, so the database sees the same text.
    created_day, resolved_day = _day_of(db, Ticket.created_at), _day_of(db, Ticket.resolved_at)
    created_by_day = {
        _as_date(day): n for day, n in db.execute(select(created_day, func.count()).where(created_in).group_by(created_day))
    }
    resolved_by_day = {
        _as_date(day): n for day, n in db.execute(select(resolved_day, func.count()).where(resolved_in).group_by(resolved_day))
    }

    first_replies = db.execute(
        select(Ticket.created_at, func.min(TicketMessage.created_at))
        .join(
            TicketMessage,
            and_(
                TicketMessage.workspace_id == Ticket.workspace_id,
                TicketMessage.ticket_id == Ticket.id,
                TicketMessage.sender_type == "AGENT",
                TicketMessage.visibility == "PUBLIC",
            ),
        )
        .where(created_in)
        .group_by(Ticket.id, Ticket.created_at)
        .order_by(Ticket.created_at.desc())
        .limit(MAX_ROWS)
    ).all()
    resolutions = db.execute(
        select(Ticket.created_at, Ticket.resolved_at).where(resolved_in).order_by(Ticket.resolved_at.desc()).limit(MAX_ROWS)
    ).all()

    return TicketTotals(
        created=sum(created_by_day.values()),
        resolved=sum(resolved_by_day.values()),
        open_now=sum(by_status[s] for s in OPEN_STATUSES),
        by_status=by_status,
        by_priority=by_priority,
        by_category=by_category,
        uncategorised=uncategorised,
        avg_first_response_hours=_hours([(a, b) for a, b in first_replies]),
        answered=len(first_replies),
        avg_resolution_hours=_hours([(a, b) for a, b in resolutions]),
        daily=[
            TicketDay(date=day, created=created_by_day.get(day, 0), resolved=resolved_by_day.get(day, 0))
            for day in _days(start, end)
        ],
    )


def _agents(db: Session, workspace_id: UUID, start: datetime) -> list[AgentLoad]:
    """Team members with their open tickets now and tickets resolved in the period."""
    open_now = func.count(Ticket.id).filter(Ticket.status.in_(OPEN_STATUSES))
    resolved = func.count(Ticket.id).filter(Ticket.resolved_at >= start)
    rows = db.execute(
        select(Profile, open_now, resolved)
        .select_from(WorkspaceMember)
        .join(Profile, Profile.id == WorkspaceMember.user_id)
        .outerjoin(
            Ticket, and_(Ticket.workspace_id == WorkspaceMember.workspace_id, Ticket.assignee_id == WorkspaceMember.user_id)
        )
        .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role.in_(STAFF_ROLES))
        .group_by(Profile.id)
        .order_by((open_now + resolved).desc(), func.lower(func.coalesce(Profile.full_name, Profile.email)), Profile.id)
        .limit(TOP_AGENTS)
    ).all()
    return [
        AgentLoad(user_id=p.id, name=p.full_name, email=p.email, open=o, resolved=r) for p, o, r in rows if o or r
    ]


def _ai(db: Session, workspace_id: UUID, start: datetime, end: datetime) -> AIUsage:
    usage = and_(AIUsageLog.workspace_id == workspace_id, AIUsageLog.created_at >= start)

    def audience_of(column):
        # Rows from before migration 0011 have no audience; they were the team's.
        return case((column == "CUSTOMER", "CUSTOMER"), else_="STAFF")

    asked = and_(usage, AIUsageLog.operation == "EMBED_QUERY")
    day = _day_of(db, AIUsageLog.created_at)
    by_day: dict[date, dict[str, int]] = {}
    who = audience_of(AIUsageLog.audience)
    for when, audience, n in db.execute(select(day, who, func.count()).where(asked).group_by(day, who)):
        by_day.setdefault(_as_date(when), {})[audience] = n

    def count(operation: str) -> int:
        return db.scalar(select(func.count()).where(usage, AIUsageLog.operation == operation)) or 0

    outcomes = db.execute(
        select(AIConversation.audience, AIMessage.outcome, func.count())
        .join(
            AIConversation,
            and_(AIConversation.workspace_id == AIMessage.workspace_id, AIConversation.id == AIMessage.conversation_id),
        )
        .where(
            AIMessage.workspace_id == workspace_id, AIMessage.created_at >= start, AIMessage.role == "ASSISTANT",
            AIMessage.outcome.is_not(None),
        )
        .group_by(AIConversation.audience, AIMessage.outcome)
        .order_by(AIConversation.audience, AIMessage.outcome)
    ).all()
    feedback = db.execute(
        select(AIFeedback.audience, AIFeedback.rating, func.count())
        .where(AIFeedback.workspace_id == workspace_id, AIFeedback.created_at >= start)
        .group_by(AIFeedback.audience, AIFeedback.rating)
        .order_by(AIFeedback.audience, AIFeedback.rating)
    ).all()
    handovers = db.scalar(
        select(func.count()).where(
            AIConversation.workspace_id == workspace_id, AIConversation.audience == "CUSTOMER",
            AIConversation.ticket_id.is_not(None), AIConversation.updated_at >= start,
        )
    ) or 0
    calls = db.scalar(
        select(func.count()).where(
            usage, AIUsageLog.operation.not_in(("TOOL_REQUEST", "EMBED_DOCUMENT", "EMBED_QUERY", "EMBED_REWRITE", "EMBED_TOOL"))
        )
    ) or 0
    tokens = db.execute(
        select(func.coalesce(func.sum(AIUsageLog.input_tokens), 0), func.coalesce(func.sum(AIUsageLog.output_tokens), 0)).where(usage)
    ).one()
    return AIUsage(
        questions_staff=sum(v.get("STAFF", 0) for v in by_day.values()),
        questions_customer=sum(v.get("CUSTOMER", 0) for v in by_day.values()),
        daily=[AIDay(date=d, staff=by_day.get(d, {}).get("STAFF", 0), customer=by_day.get(d, {}).get("CUSTOMER", 0)) for d in _days(start, end)],
        outcomes=[OutcomeCount(audience=a, outcome=o, count=n) for a, o, n in outcomes],
        feedback=[FeedbackCount(audience=a, rating=r, count=n) for a, r, n in feedback],
        handovers=handovers,
        tool_requests=count("TOOL_REQUEST"),
        summaries=count("SUMMARIZE"),
        reply_suggestions=count("SUGGEST_REPLY"),
        classifications=count("CLASSIFY"),
        model_calls=calls,
        input_tokens=int(tokens[0]),
        output_tokens=int(tokens[1]),
    )


def build_analytics(db: Session, workspace_id: UUID, days: int, *, include_ai: bool, now: datetime | None = None) -> AnalyticsResponse:
    end = now or datetime.now(UTC)
    # The period is whole UTC days, ending today.
    start = (end - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return AnalyticsResponse(
        period=Period(days=days, start=start, end=end),
        tickets=_tickets(db, workspace_id, start, end),
        agents=_agents(db, workspace_id, start),
        ai=_ai(db, workspace_id, start, end) if include_ai else None,
    )
