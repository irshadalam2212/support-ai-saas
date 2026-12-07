"""Replies and notes, status, priority, assignment, history, and the customer's view."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.profile import Profile
from app.models.support import Customer
from app.models.workspace import WorkspaceMember
from test_tickets import api  # noqa: F401  (fixture)


def _open(api, subject="Help", role="OWNER", **fields):
    response = api.call("POST", role=role, json={"customer_id": str(api.customers["a"]), "subject": subject, **fields})
    assert response.status_code == 201, response.text
    return response.json()["number"]


def _say(api, number, body, visibility="PUBLIC", role="OWNER", **kwargs):
    payload = {"body": body} if visibility is None else {"body": body, "visibility": visibility}
    return api.call("POST", f"/{number}/messages", role=role, json=payload, **kwargs)


def _patch(api, number, role="OWNER", **fields):
    return api.call("PATCH", f"/{number}", role=role, json=fields)


def _customer_view_of(api):
    """The CUSTOMER member's email matches customer A's record, so it is theirs."""
    return api.customers["a"]


# Step 4: replies and internal notes


def test_replies_and_notes_are_kept_apart(api):
    number = _open(api)

    reply = _say(api, number, "  We are looking into it. ", role="AGENT")
    note = _say(api, number, "Escalate if this recurs", "INTERNAL", role="AGENT")
    customer = _say(api, number, "Thanks!", None, role="CUSTOMER")

    assert reply.status_code == note.status_code == customer.status_code == 201
    assert (reply.json()["body"], reply.json()["sender_type"], reply.json()["visibility"]) == ("We are looking into it.", "AGENT", "PUBLIC")
    assert note.json()["visibility"] == "INTERNAL"
    assert (customer.json()["sender_type"], customer.json()["visibility"]) == ("CUSTOMER", "PUBLIC")

    staff_sees = [m["body"] for m in api.call("GET", f"/{number}/messages").json()]
    customer_sees = [m["body"] for m in api.call("GET", f"/{number}/messages", role="CUSTOMER").json()]
    assert staff_sees == ["We are looking into it.", "Escalate if this recurs", "Thanks!"]
    assert customer_sees == ["We are looking into it.", "Thanks!"]


def test_staff_must_choose_visibility_and_customers_cannot_add_notes(api):
    number = _open(api)

    assert _say(api, number, "Which?", None, role="AGENT").status_code == 422
    assert _say(api, number, "Secret", "INTERNAL", role="CUSTOMER").status_code == 403
    assert _say(api, number, "Bad", "SECRET").status_code == 422
    assert api.call("GET", f"/{number}/messages").json() == []


@pytest.mark.parametrize("body", ["", "   ", "x" * 10_001])
def test_invalid_message_bodies_are_rejected(api, body):
    assert _say(api, _open(api), body).status_code == 422


def test_a_reply_updates_the_ticket_activity_time(api):
    number = _open(api)
    before = api.call("GET", f"/{number}").json()

    _say(api, number, "Hello")
    after = api.call("GET", f"/{number}").json()

    assert before["last_message_at"] is None and after["last_message_at"] is not None
    assert after["updated_at"] >= before["updated_at"]


def test_customers_see_staff_names_but_not_their_emails(api):
    number = _open(api)
    _say(api, number, "Hi", role="AGENT")
    _patch(api, number, assignee_id=str(api.users["a", "AGENT"]))

    staff = api.call("GET", f"/{number}/messages").json()[0]["sender"]
    customer = api.call("GET", f"/{number}/messages", role="CUSTOMER").json()[0]["sender"]
    detail = api.call("GET", f"/{number}", role="CUSTOMER").json()

    assert staff["email"] == "agent@a.test"
    assert (customer["name"], customer["email"]) == ("Agent A", None)
    assert detail["assignee"]["email"] is None and detail["created_by"]["email"] is None


# Step 5: status, priority, assignment, and history


def test_status_changes_set_times_and_record_history(api):
    number = _open(api)

    resolved = _patch(api, number, status="RESOLVED").json()
    assert resolved["resolved_at"] and resolved["closed_at"] is None
    closed = _patch(api, number, status="CLOSED").json()
    assert closed["closed_at"] and closed["resolved_at"]
    reopened = _patch(api, number, status="IN_PROGRESS").json()
    assert reopened["closed_at"] is None and reopened["resolved_at"] is None
    assert _patch(api, number, status="IN_PROGRESS").status_code == 200  # no change

    history = [(e["event_type"], e["old_value"], e["new_value"]) for e in api.call("GET", f"/{number}/events").json()]
    assert history == [
        ("CREATED", None, "OPEN"),
        ("STATUS_CHANGED", "OPEN", "RESOLVED"),
        ("STATUS_CHANGED", "RESOLVED", "CLOSED"),
        ("STATUS_CHANGED", "CLOSED", "IN_PROGRESS"),
    ]


def test_only_managers_reopen_closed_tickets(api):
    number = _open(api)
    _patch(api, number, status="CLOSED")

    agent = _patch(api, number, role="AGENT", status="OPEN")
    admin = _patch(api, number, role="ADMIN", status="OPEN")

    assert agent.status_code == 403 and agent.json()["detail"] == "Only owners and admins can reopen a closed ticket"
    assert admin.status_code == 200 and admin.json()["status"] == "OPEN"


def test_priority_changes_are_recorded(api):
    number = _open(api)

    response = _patch(api, number, role="AGENT", priority="URGENT")

    assert response.json()["priority"] == "URGENT"
    events = api.call("GET", f"/{number}/events").json()
    assert (events[-1]["event_type"], events[-1]["old_value"], events[-1]["new_value"]) == ("PRIORITY_CHANGED", "MEDIUM", "URGENT")
    assert events[-1]["actor"]["name"] == "Agent A"


def test_managers_assign_any_staff_member(api):
    number = _open(api)

    to_agent = _patch(api, number, role="ADMIN", assignee_id=str(api.users["a", "AGENT"]))
    to_customer = _patch(api, number, assignee_id=str(api.users["a", "CUSTOMER"]))
    to_outsider = _patch(api, number, assignee_id=str(api.users["b", "AGENT"]))
    unassigned = _patch(api, number, assignee_id=None)

    assert to_agent.json()["assignee"]["name"] == "Agent A"
    assert to_customer.status_code == to_outsider.status_code == 422
    assert unassigned.json()["assignee"] is None
    events = [e for e in api.call("GET", f"/{number}/events").json() if e["event_type"] == "ASSIGNEE_CHANGED"]
    assert [(e["old_assignee"] and e["old_assignee"]["name"], e["new_assignee"] and e["new_assignee"]["name"]) for e in events] == [
        (None, "Agent A"), ("Agent A", None),
    ]


def test_agents_assign_only_themselves(api):
    number = _open(api)
    me, other = str(api.users["a", "AGENT"]), str(api.users["a", "ADMIN"])

    assert _patch(api, number, role="AGENT", assignee_id=other).status_code == 403
    assert _patch(api, number, role="AGENT", assignee_id=me).status_code == 200
    assert _patch(api, number, role="AGENT", assignee_id=None).status_code == 200  # drop their own
    _patch(api, number, assignee_id=other)
    assert _patch(api, number, role="AGENT", assignee_id=None).status_code == 403  # someone else's
    assert _patch(api, number, role="AGENT", assignee_id=me).json()["assignee"]["id"] == me  # take it over


@pytest.mark.parametrize("body", [{}, {"status": None}, {"priority": None}, {"status": "DONE"}, {"subject": "x"}])
def test_invalid_updates_are_rejected(api, body):
    assert api.call("PATCH", f"/{_open(api)}", json=body).status_code == 422


# Step 6: the customer's own view


def test_a_customer_opens_a_request_with_a_first_message(api):
    response = api.call("POST", role="CUSTOMER", json={"subject": "Refund please", "message": "Order 42 arrived broken"})

    assert response.status_code == 201, response.text
    ticket = response.json()
    assert (ticket["customer"]["id"], ticket["priority"], ticket["status"]) == (str(_customer_view_of(api)), "MEDIUM", "OPEN")
    messages = api.call("GET", f"/{ticket['number']}/messages", role="CUSTOMER").json()
    assert [(m["sender_type"], m["visibility"], m["body"]) for m in messages] == [("CUSTOMER", "PUBLIC", "Order 42 arrived broken")]
    assert ticket["last_message_at"] is not None


@pytest.mark.parametrize(
    "body",
    [
        {"subject": "No message"},
        {"subject": "Chosen customer", "message": "x", "customer_id": str(uuid4())},
        {"subject": "Chosen priority", "message": "x", "priority": "URGENT"},
    ],
)
def test_customers_cannot_choose_customer_or_priority_and_must_describe(api, body):
    assert api.call("POST", role="CUSTOMER", json=body).status_code == 422


def test_staff_cannot_send_a_first_message_when_opening(api):
    body = {"customer_id": str(api.customers["a"]), "subject": "x", "message": "hi"}
    assert api.call("POST", json=body).status_code == 422


def test_customers_see_only_their_own_tickets(api):
    mine = _open(api)
    other_customer = api._customer(api.workspace, "a", name="Someone Else", email="else@a.test")
    other = api.call("POST", json={"customer_id": str(other_customer), "subject": "Not yours"}).json()["number"]

    listing = api.call("GET", role="CUSTOMER").json()
    assert [t["number"] for t in listing["items"]] == [mine]
    for path in (f"/{other}", f"/{other}/messages"):
        assert api.call("GET", path, role="CUSTOMER").status_code == 404
    assert _say(api, other, "Sneaky", None, role="CUSTOMER").status_code == 404
    assert api.call("GET", params={"customer_id": str(other_customer)}, role="CUSTOMER").json()["items"] == []


def test_customers_cannot_change_tickets_or_read_history(api):
    number = _open(api)

    assert _patch(api, number, role="CUSTOMER", status="CLOSED").status_code == 403
    assert api.call("GET", f"/{number}/events", role="CUSTOMER").status_code == 403


@pytest.mark.parametrize("waiting", ["WAITING_FOR_CUSTOMER", "RESOLVED"])
def test_a_customer_reply_reopens_a_waiting_or_resolved_ticket(api, waiting):
    number = _open(api)
    _patch(api, number, status=waiting)

    _say(api, number, "Still broken", None, role="CUSTOMER")

    ticket = api.call("GET", f"/{number}").json()
    assert (ticket["status"], ticket["resolved_at"]) == ("OPEN", None)
    last = api.call("GET", f"/{number}/events").json()[-1]
    assert (last["event_type"], last["old_value"], last["new_value"], last["actor"]["name"]) == ("STATUS_CHANGED", waiting, "OPEN", "Customer A")


def test_staff_replies_and_notes_do_not_change_status(api):
    number = _open(api)
    _patch(api, number, status="WAITING_FOR_CUSTOMER")

    _say(api, number, "Any update?")
    _say(api, number, "Chased", "INTERNAL")

    assert api.call("GET", f"/{number}").json()["status"] == "WAITING_FOR_CUSTOMER"


def test_closed_tickets_accept_internal_notes_only(api):
    number = _open(api)
    _patch(api, number, status="CLOSED")

    staff_reply = _say(api, number, "One more thing")
    customer_reply = _say(api, number, "Hello?", None, role="CUSTOMER")
    note = _say(api, number, "Closed as duplicate", "INTERNAL")

    assert (staff_reply.status_code, customer_reply.status_code, note.status_code) == (409, 409, 201)
    assert customer_reply.json()["detail"] == "This request is closed."


def test_a_customer_without_a_record_gets_one_when_they_first_ask(api):
    # A customer member whose email matches no record yet.
    newcomer = uuid4()
    with Session(api.engine) as db:
        db.add(Profile(id=newcomer, email="new@a.test", full_name="New Person"))
        db.flush()
        db.add(WorkspaceMember(workspace_id=api.workspace, user_id=newcomer, role="CUSTOMER"))
        db.commit()
    api.users["a", "NEWCOMER"] = newcomer

    assert api.call("GET", role="NEWCOMER").json()["total"] == 0
    with Session(api.engine) as db:
        assert db.query(Customer).filter_by(email="new@a.test").count() == 0  # reading creates nothing

    created = api.call("POST", role="NEWCOMER", json={"subject": "Hi", "message": "First time"})

    assert created.status_code == 201
    assert (created.json()["customer"]["name"], created.json()["customer"]["email"]) == ("New Person", "new@a.test")
    with Session(api.engine) as db:
        record = db.query(Customer).filter_by(email="new@a.test").one()
        assert record.profile_id == newcomer


def test_a_record_linked_to_another_account_is_not_taken_over(api):
    with Session(api.engine) as db:
        record = db.get(Customer, api.customers["a"])
        record.profile_id = api.users["a", "OWNER"]
        db.commit()

    response = api.call("GET", role="CUSTOMER")

    assert response.status_code == 409
    assert "linked to another account" in response.json()["detail"]


def test_list_of_assignees_is_staff_only(api):
    import asyncio

    from httpx import ASGITransport, AsyncClient

    from app.main import app

    def assignees(role):
        api.user = api.users["a", role]

        async def go():
            async with AsyncClient(transport=ASGITransport(app=app)) as client:
                return await client.get(f"http://test/api/v1/workspaces/{api.workspace}/assignees")

        return asyncio.run(go())

    staff = assignees("AGENT")
    assert staff.status_code == 200
    assert sorted(person["role"] for person in staff.json()) == ["ADMIN", "AGENT", "OWNER"]
    assert assignees("CUSTOMER").status_code == 403
