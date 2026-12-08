"""Get help on real PostgreSQL with the restricted role: replies, ticket status, and handover.

These replies need no vector search (asking for a person, asking about a ticket),
so they run without pgvector too.
"""

import pytest
from sqlalchemy import text

from app.ai.gemini import get_gemini
from app.main import app
from fake_gemini import FakeGemini
from test_pg_api import ATTEMPTS, api  # noqa: F401  (fixture: the real routes using the restricted role)


@pytest.fixture
def gemini():
    fake = FakeGemini()
    app.dependency_overrides[get_gemini] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_gemini, None)


def _workspace(api):
    owner = api.signed_up()
    workspace_id = api.workspace(owner)
    agent = api.join(owner, workspace_id, "AGENT")
    customer = api.join(owner, workspace_id, "CUSTOMER")
    return owner, agent, customer, workspace_id


def _ask_for_a_person(api, gemini, customer, workspace_id) -> str:
    gemini.understand.append({"intent": "WANTS_HUMAN"})
    response = api.call(customer, "POST", f"/workspaces/{workspace_id}/help/ask", {"question": "Can I talk to someone?"})
    assert response.status_code == 200, response.text
    assert response.json()["answer"]["outcome"] == "HANDOVER" and response.json()["handover_offered"] is True
    return response.json()["conversation_id"]


def test_a_customer_conversation_becomes_a_ticket_with_the_restricted_role(api, gemini, database):
    _owner, agent, customer, workspace_id = _workspace(api)
    conversation = _ask_for_a_person(api, gemini, customer, workspace_id)

    response = api.call(
        customer, "POST", f"/workspaces/{workspace_id}/help/conversations/{conversation}/handover",
        {"message": "My order never arrived."},
    )
    assert response.status_code == 201, response.text
    number = response.json()["ticket_number"]

    tickets = f"/workspaces/{workspace_id}/tickets/{number}"
    assert api.call(customer, "GET", tickets).json()["subject"] == "Can I talk to someone?"
    assert [m["body"] for m in api.call(customer, "GET", f"{tickets}/messages").json()] == ["My order never arrived."]
    staff_view = api.call(agent, "GET", f"{tickets}/messages").json()
    assert [(m["sender_type"], m["visibility"]) for m in staff_view] == [("CUSTOMER", "PUBLIC"), ("SYSTEM", "INTERNAL")]
    assert "Customer: Can I talk to someone?" in staff_view[1]["body"]

    detail = api.call(customer, "GET", f"/workspaces/{workspace_id}/help/conversations/{conversation}").json()
    assert detail["ticket_number"] == number and detail["handover_offered"] is False
    with database.owner.connect() as connection:
        row = connection.execute(
            text(
                "SELECT m.outcome, m.steps ->> 'intent' AS intent, c.ticket_id IS NOT NULL AS linked "
                "FROM public.ai_messages m JOIN public.ai_conversations c ON c.id = m.conversation_id "
                "WHERE c.id = :c AND m.role = 'ASSISTANT'"
            ),
            {"c": conversation},
        ).one()
    assert (row.outcome, row.intent, row.linked) == ("HANDOVER", "WANTS_HUMAN", True)


@pytest.mark.parametrize("attempt", range(ATTEMPTS))
def test_confirming_twice_at_once_opens_one_ticket(api, gemini, database, attempt):
    _owner, _agent, customer, workspace_id = _workspace(api)
    conversation = _ask_for_a_person(api, gemini, customer, workspace_id)
    path = f"/workspaces/{workspace_id}/help/conversations/{conversation}/handover"

    responses = api.run(
        (customer, "POST", path, {"message": "First"}),
        (customer, "POST", path, {"message": "Second"}),
    )

    assert sorted(r.status_code for r in responses) == [201, 409]
    with database.owner.connect() as connection:
        count = connection.scalar(text("SELECT count(*) FROM public.tickets WHERE workspace_id = :w"), {"w": workspace_id})
    assert count == 1


def test_ticket_status_reads_only_the_customers_own_tickets(api, gemini):
    owner, _agent, customer, workspace_id = _workspace(api)
    base = f"/workspaces/{workspace_id}"
    mine = api.call(customer, "POST", f"{base}/tickets", {"subject": "Kettle", "message": "Broken"}).json()["number"]
    other = api.call(owner, "POST", f"{base}/customers", {"name": "Other", "email": "other@help.test"}).json()["id"]
    theirs = api.call(owner, "POST", f"{base}/tickets", {"customer_id": other, "subject": "Secret"}).json()["number"]

    gemini.understand.extend([
        {"intent": "TICKET_STATUS", "ticket_number": mine},
        {"intent": "TICKET_STATUS", "ticket_number": theirs},
    ])
    first = api.call(customer, "POST", f"{base}/help/ask", {"question": f"Ticket {mine}?"}).json()["answer"]["content"]
    second = api.call(customer, "POST", f"{base}/help/ask", {"question": f"Ticket {theirs}?"}).json()["answer"]["content"]
    assert first.startswith(f"Ticket #{mine} “Kettle” is open")
    assert second.startswith(f"I couldn't find ticket #{theirs}") and "Secret" not in second


def test_staff_cannot_use_get_help_and_customers_cannot_use_the_staff_assistant(api, gemini):
    _owner, agent, customer, workspace_id = _workspace(api)
    assert api.call(agent, "POST", f"/workspaces/{workspace_id}/help/ask", {"question": "Hi?"}).status_code == 403
    assert api.call(customer, "POST", f"/workspaces/{workspace_id}/assistant/ask", {"question": "Hi?"}).status_code == 403
