"""Ticket endpoints on real PostgreSQL, with the restricted role and Row Level Security."""

from uuid import uuid4

from sqlalchemy import text

from test_pg_api import api  # noqa: F401  (fixture: the real routes using the restricted role)


def _setup(api):
    owner = api.signed_up()
    workspace_id = api.workspace(owner)
    base = f"/workspaces/{workspace_id}"
    customer = api.call(owner, "POST", f"{base}/customers", {"name": "C", "email": f"{uuid4().hex}@pg.test"})
    assert customer.status_code == 201, customer.text
    return owner, workspace_id, f"{base}/tickets", customer.json()["id"]


def test_tickets_work_under_row_level_security(api, database):
    owner, workspace_id, base, customer_id = _setup(api)

    created = api.call(owner, "POST", base, {"customer_id": customer_id, "subject": "Help", "priority": "HIGH"})
    listing = api.call(owner, "GET", f"{base}?status=OPEN&priority=HIGH&q=help")
    detail = api.call(owner, "GET", f"{base}/1")

    assert created.status_code == 201, created.text
    assert created.json()["number"] == 1
    assert listing.json()["total"] == 1
    assert detail.json()["customer"]["id"] == customer_id
    with database.owner.connect() as connection:
        events = connection.execute(
            text("SELECT event_type FROM public.ticket_events WHERE workspace_id = :w"), {"w": workspace_id}
        ).scalars().all()
        counter = connection.scalar(
            text("SELECT last_ticket_number FROM public.workspaces WHERE id = :w"), {"w": workspace_id}
        )
    assert (events, counter) == (["CREATED"], 1)


def test_simultaneous_tickets_get_distinct_numbers(api):
    owner, _, base, customer_id = _setup(api)
    request = (owner, "POST", base, {"customer_id": customer_id, "subject": "Rush"})

    responses = api.run(*[request] * 8)

    assert [r.status_code for r in responses] == [201] * 8
    assert sorted(r.json()["number"] for r in responses) == list(range(1, 9))


def test_tickets_stay_inside_their_workspace(api):
    owner_a, _, base_a, customer_a = _setup(api)
    owner_b, _, base_b, customer_b = _setup(api)
    api.call(owner_a, "POST", base_a, {"customer_id": customer_a, "subject": "A only"})

    assert api.call(owner_b, "GET", base_b).json()["total"] == 0
    assert api.call(owner_b, "GET", f"{base_b}/1").status_code == 404
    assert api.call(owner_b, "POST", base_b, {"customer_id": customer_a, "subject": "x"}).status_code == 404
    assert api.call(owner_b, "GET", base_a).status_code == 404
    assert api.call(owner_a, "GET", base_a).json()["items"][0]["subject"] == "A only"
