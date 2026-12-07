"""Replies, notes, changes, and the customer's view on real PostgreSQL with the restricted role."""

from sqlalchemy import text

from test_pg_api import api  # noqa: F401  (fixture: the real routes using the restricted role)


def _workspace_with_customer(api):
    owner = api.signed_up()
    workspace_id = api.workspace(owner)
    agent = api.join(owner, workspace_id, "AGENT")
    customer = api.join(owner, workspace_id, "CUSTOMER")
    return owner, agent, customer, f"/workspaces/{workspace_id}/tickets", workspace_id


def test_the_full_ticket_workflow(api, database):
    owner, agent, customer, base, workspace_id = _workspace_with_customer(api)

    opened = api.call(customer, "POST", base, {"subject": "Broken", "message": "It does not start"})
    assert opened.status_code == 201, opened.text
    number = opened.json()["number"]
    path = f"{base}/{number}"

    steps = [
        (agent, "PATCH", path, {"assignee_id": agent["id"], "status": "IN_PROGRESS"}, 200),
        (agent, "POST", f"{path}/messages", {"body": "Try a restart", "visibility": "PUBLIC"}, 201),
        (agent, "POST", f"{path}/messages", {"body": "Likely firmware", "visibility": "INTERNAL"}, 201),
        (agent, "PATCH", path, {"status": "WAITING_FOR_CUSTOMER", "priority": "HIGH"}, 200),
        (customer, "POST", f"{path}/messages", {"body": "Still broken"}, 201),
        (owner, "PATCH", path, {"status": "CLOSED"}, 200),
        (agent, "PATCH", path, {"status": "OPEN"}, 403),
        (owner, "PATCH", path, {"status": "OPEN"}, 200),
    ]
    for user, method, url, body, expected in steps:
        response = api.call(user, method, url, body)
        assert response.status_code == expected, f"{method} {url} {body}: {response.text}"

    staff_view = [m["body"] for m in api.call(agent, "GET", f"{path}/messages").json()]
    customer_view = [m["body"] for m in api.call(customer, "GET", f"{path}/messages").json()]
    assert staff_view == ["It does not start", "Try a restart", "Likely firmware", "Still broken"]
    assert customer_view == ["It does not start", "Try a restart", "Still broken"]

    history = [(e["event_type"], e["new_value"]) for e in api.call(owner, "GET", f"{path}/events").json()]
    assert ("STATUS_CHANGED", "OPEN") in history and ("PRIORITY_CHANGED", "HIGH") in history
    assert history.count(("STATUS_CHANGED", "OPEN")) == 2  # customer reply, then the owner's reopen
    with database.owner.connect() as connection:
        linked = connection.scalar(
            text("SELECT count(*) FROM public.customers WHERE workspace_id = :w AND profile_id = :p"),
            {"w": workspace_id, "p": customer["id"]},
        )
    assert linked == 1


def test_customers_are_confined_to_their_own_tickets(api):
    owner, _, customer, base, workspace_id = _workspace_with_customer(api)
    other = api.call(owner, "POST", f"/workspaces/{workspace_id}/customers", {"name": "Other", "email": "other@pg.test"})
    theirs = api.call(owner, "POST", base, {"customer_id": other.json()["id"], "subject": "Not yours"}).json()["number"]
    mine = api.call(customer, "POST", base, {"subject": "Mine", "message": "Hi"}).json()["number"]

    assert [t["number"] for t in api.call(customer, "GET", base).json()["items"]] == [mine]
    for method, url, body in (
        ("GET", f"{base}/{theirs}", None),
        ("GET", f"{base}/{theirs}/messages", None),
        ("POST", f"{base}/{theirs}/messages", {"body": "x"}),
    ):
        assert api.call(customer, method, url, body).status_code == 404, url
    for method, url, body in (
        ("PATCH", f"{base}/{mine}", {"status": "CLOSED"}),
        ("GET", f"{base}/{mine}/events", None),
        ("GET", f"/workspaces/{workspace_id}/assignees", None),
        ("GET", f"/workspaces/{workspace_id}/customers", None),
    ):
        assert api.call(customer, method, url, body).status_code == 403, url


def test_simultaneous_replies_are_all_kept(api):
    owner, agent, customer, base, _ = _workspace_with_customer(api)
    number = api.call(customer, "POST", base, {"subject": "Busy", "message": "First"}).json()["number"]
    path = f"{base}/{number}/messages"

    responses = api.run(*(
        (agent if i % 2 else customer, "POST", path, {"body": f"Reply {i}", **({"visibility": "PUBLIC"} if i % 2 else {})})
        for i in range(6)
    ))

    assert [r.status_code for r in responses] == [201] * 6
    assert len(api.call(owner, "GET", path).json()) == 7
