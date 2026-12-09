"""The Analytics numbers: tickets, response times, the team's workload, and AI usage."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.ai import AIConversation, AIFeedback, AIMessage, AIUsageLog
from app.models.support import Ticket, TicketMessage
from test_tickets import api  # noqa: F401  (fixture)


def _get(api, days=30, role="OWNER", of="a", workspace=None):
    api.user = api.users[of, role]
    import asyncio

    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async def go():
        async with AsyncClient(transport=ASGITransport(app=app)) as client:
            return await client.get(f"http://test/api/v1/workspaces/{workspace or api.workspace}/analytics?days={days}")

    return asyncio.run(go())


def _age(api, number, *, created=None, resolved=None, status=None, assignee=None):
    """Move a ticket's times into the past (days ago)."""
    now = datetime.now(UTC)
    values = {}
    if created is not None:
        values["created_at"] = now - timedelta(days=created)
    if resolved is not None:
        values["resolved_at"] = now - timedelta(days=resolved)
    if status:
        values["status"] = status
    if assignee:
        values["assignee_id"] = assignee
    with Session(api.engine) as db:
        db.execute(update(Ticket).where(Ticket.number == number).values(**values))
        db.commit()


def _message(api, number, sender, visibility, created_days_ago, hours_after=0.0):
    with Session(api.engine) as db:
        ticket = db.query(Ticket).filter_by(number=number).one()
        db.add(TicketMessage(
            id=uuid4(), workspace_id=api.workspace, ticket_id=ticket.id, sender_type=sender, visibility=visibility,
            body="x", created_at=datetime.now(UTC) - timedelta(days=created_days_ago) + timedelta(hours=hours_after),
        ))
        db.commit()


def test_ticket_counts_cover_only_the_period_and_this_workspace(api):
    recent, older, ancient = (api.open(s)["number"] for s in ("Recent", "Older", "Ancient"))
    _age(api, older, created=5)
    _age(api, ancient, created=40)
    body = _get(api).json()
    assert body["period"]["days"] == 30
    assert body["tickets"]["created"] == 2
    assert body["tickets"]["open_now"] == 3
    assert body["tickets"]["by_status"]["OPEN"] == 3
    assert body["tickets"]["by_priority"]["MEDIUM"] == 2
    assert _get(api, 90).json()["tickets"]["created"] == 3
    assert _get(api, 7).json()["tickets"]["created"] == 2
    assert len(body["tickets"]["daily"]) == 30 and sum(d["created"] for d in body["tickets"]["daily"]) == 2
    # Another workspace sees none of this.
    other = api.call("POST", of="b", workspace=api.other, json={"customer_id": str(api.customers["b"]), "subject": "Mine"})
    assert other.status_code == 201
    assert _get(api, of="b", workspace=api.other).json()["tickets"]["created"] == 1


def test_response_and_resolution_times_are_averaged(api):
    first, second, third = (api.open(s)["number"] for s in ("A", "B", "C"))
    # Ticket A: opened 3 days ago, the team replied after 2 hours (an internal note and the customer don't count).
    _age(api, first, created=3)
    _message(api, first, "CUSTOMER", "PUBLIC", 3, 0.5)
    _message(api, first, "AGENT", "INTERNAL", 3, 0.7)
    _message(api, first, "AGENT", "PUBLIC", 3, 2.0)
    _message(api, first, "AGENT", "PUBLIC", 3, 9.0)
    # Ticket B: first reply after 4 hours; resolved after 30 hours.
    _age(api, second, created=2, resolved=2 - 30 / 24, status="RESOLVED")
    _message(api, second, "AGENT", "PUBLIC", 2, 4.0)
    # Ticket C: never answered.
    body = _get(api).json()["tickets"]
    assert body["answered"] == 2 and body["avg_first_response_hours"] == 3.0
    assert body["resolved"] == 1 and body["avg_resolution_hours"] == 30.0
    assert body["open_now"] == 2 and body["by_status"]["RESOLVED"] == 1


def test_an_empty_workspace_has_zeros_and_no_averages(api):
    body = _get(api).json()
    assert body["tickets"]["created"] == 0 and body["tickets"]["avg_first_response_hours"] is None
    assert body["tickets"]["avg_resolution_hours"] is None and body["agents"] == []
    assert body["ai"]["questions_staff"] == 0 and body["ai"]["outcomes"] == []


def test_the_team_workload_lists_open_and_resolved_tickets_per_person(api):
    a, b, c = (api.open(s)["number"] for s in ("A", "B", "C"))
    agent, admin = api.users["a", "AGENT"], api.users["a", "ADMIN"]
    _age(api, a, assignee=agent)
    _age(api, b, assignee=agent, resolved=1, status="RESOLVED")
    _age(api, c, assignee=admin)
    people = {p["name"]: (p["open"], p["resolved"]) for p in _get(api).json()["agents"]}
    assert people == {"Agent A": (1, 1), "Admin A": (1, 0)}


def _ai_rows(api):
    now = datetime.now(UTC)
    owner, customer = api.users["a", "OWNER"], api.users["a", "CUSTOMER"]
    conversation, answer = uuid4(), uuid4()
    with Session(api.engine) as db:
        for audience, operation, when, tokens in (
            ("STAFF", "EMBED_QUERY", now, None), ("STAFF", "EMBED_QUERY", now - timedelta(days=1), None),
            (None, "EMBED_QUERY", now, None),  # from before migration 0011: the team's
            ("CUSTOMER", "EMBED_QUERY", now, None), ("CUSTOMER", "GENERATE_ANSWER", now, (100, 10)),
            ("STAFF", "SUMMARIZE", now, (50, 5)), ("STAFF", "TOOL_REQUEST", now, None),
            ("STAFF", "EMBED_QUERY", now - timedelta(days=60), None),
        ):
            db.add(AIUsageLog(
                id=uuid4(), workspace_id=api.workspace, user_id=owner, operation=operation, model="m", audience=audience,
                created_at=when, input_tokens=tokens[0] if tokens else None, output_tokens=tokens[1] if tokens else None,
            ))
        db.add(AIConversation(id=conversation, workspace_id=api.workspace, created_by=customer, title="t", audience="CUSTOMER"))
        db.flush()
        db.add(AIMessage(
            id=answer, workspace_id=api.workspace, conversation_id=conversation, role="ASSISTANT", content="a",
            grounded=True, outcome="ANSWERED",
        ))
        db.add(AIMessage(
            id=uuid4(), workspace_id=api.workspace, conversation_id=conversation, role="ASSISTANT", content="b",
            grounded=False, outcome="NOT_FOUND",
        ))
        db.add(AIMessage(id=uuid4(), workspace_id=api.workspace, conversation_id=conversation, role="USER", content="q"))
        db.flush()
        db.add(AIFeedback(id=uuid4(), workspace_id=api.workspace, message_id=answer, user_id=customer, audience="CUSTOMER", rating="UP"))
        db.commit()


def test_ai_usage_is_split_by_who_asked_and_counts_only_the_period(api):
    _ai_rows(api)
    ai = _get(api).json()["ai"]
    assert (ai["questions_staff"], ai["questions_customer"]) == (3, 1)
    assert ai["summaries"] == 1 and ai["tool_requests"] == 1 and ai["reply_suggestions"] == 0
    assert ai["model_calls"] == 2  # the answer and the summary; embeddings and requests are not model calls
    assert (ai["input_tokens"], ai["output_tokens"]) == (150, 15)
    assert sorted((o["audience"], o["outcome"], o["count"]) for o in ai["outcomes"]) == [
        ("CUSTOMER", "ANSWERED", 1), ("CUSTOMER", "NOT_FOUND", 1),
    ]
    assert ai["feedback"] == [{"audience": "CUSTOMER", "rating": "UP", "count": 1}]
    assert len(ai["daily"]) == 30 and sum(d["staff"] for d in ai["daily"]) == 3
    # The older question appears only when the period is long enough.
    assert _get(api, 90).json()["ai"]["questions_staff"] == 4


def test_ai_numbers_are_for_owners_and_admins_and_analytics_for_staff(api):
    _ai_rows(api)
    assert _get(api, role="ADMIN").json()["ai"] is not None
    agent = _get(api, role="AGENT")
    assert agent.status_code == 200 and agent.json()["ai"] is None and "tickets" in agent.json()
    assert _get(api, role="CUSTOMER").status_code == 403
    assert _get(api, days=15).status_code == 422
    assert _get(api, of="b", workspace=api.workspace, role="OWNER").status_code == 404
