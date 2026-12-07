import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.api.deps import get_current_claims
from app.db.session import get_db
from app.main import app
from app.models.profile import Profile
from app.models.support import Customer, Ticket, TicketEvent
from app.models.workspace import Workspace, WorkspaceMember
from sqlite_db import create_sqlite_engine

ROLES = ("OWNER", "ADMIN", "AGENT", "CUSTOMER")


class Api:
    """The real routes and queries on an in-memory database; only sign-in is replaced."""

    def __init__(self):
        self.engine = create_sqlite_engine()
        self.users = {}
        self.user = None
        self.workspace = self._workspace("a")
        self.other = self._workspace("b")
        self.customers = {slug: self._customer(ws, slug) for slug, ws in (("a", self.workspace), ("b", self.other))}

    def session(self):
        with Session(self.engine, autoflush=False) as db:
            yield db

    def _workspace(self, slug):
        workspace_id = uuid4()
        with Session(self.engine) as db:
            for role in ROLES:
                user_id = uuid4()
                self.users[slug, role] = user_id
                db.add(Profile(id=user_id, email=f"{role.lower()}@{slug}.test", full_name=f"{role.title()} {slug.upper()}"))
            db.flush()
            db.add(Workspace(id=workspace_id, name=slug, slug=slug, created_by=self.users[slug, "OWNER"]))
            db.flush()
            for role in ROLES:
                db.add(WorkspaceMember(workspace_id=workspace_id, user_id=self.users[slug, role], role=role))
            db.commit()
        return workspace_id

    def _customer(self, workspace_id, slug, name=None, email=None):
        customer_id = uuid4()
        with Session(self.engine) as db:
            db.add(Customer(
                id=customer_id, workspace_id=workspace_id,
                name=name or f"Customer {slug.upper()}", email=email or f"customer@{slug}.test",
            ))
            db.commit()
        return customer_id

    def call(self, method, path="", *, role="OWNER", of="a", workspace=None, **kwargs):
        self.user = self.users[of, role]

        async def go():
            base = f"http://test/api/v1/workspaces/{workspace or self.workspace}/tickets"
            async with AsyncClient(transport=ASGITransport(app=app)) as client:
                return await client.request(method, base + path, **kwargs)

        return asyncio.run(go())

    def open(self, subject="Help", customer=None, **fields):
        body = {"customer_id": str(customer or self.customers["a"]), "subject": subject, **fields}
        response = self.call("POST", json=body)
        assert response.status_code == 201, response.text
        return response.json()


@pytest.fixture
def api():
    instance = Api()
    app.dependency_overrides[get_current_claims] = lambda: {"sub": str(instance.user)}
    app.dependency_overrides[get_db] = instance.session
    yield instance
    app.dependency_overrides.clear()
    instance.engine.dispose()


def test_create_numbers_tickets_per_workspace_and_records_history(api):
    first = api.call("POST", role="AGENT", json={"customer_id": str(api.customers["a"]), "subject": "  Login fails "})
    second = api.open("Billing", priority="HIGH")
    elsewhere = api.call(
        "POST", of="b", workspace=api.other, json={"customer_id": str(api.customers["b"]), "subject": "Other"}
    )

    assert first.status_code == 201
    body = first.json()
    assert (body["number"], body["subject"], body["status"], body["priority"]) == (1, "Login fails", "OPEN", "MEDIUM")
    assert body["customer"]["email"] == "customer@a.test" and body["customer"]["phone"] is None
    assert body["created_by"] == {"id": str(api.users["a", "AGENT"]), "name": "Agent A", "email": "agent@a.test"}
    assert body["assignee"] is None
    assert (second["number"], second["priority"]) == (2, "HIGH")
    assert elsewhere.json()["number"] == 1
    with Session(api.engine) as db:
        events = db.query(TicketEvent).filter_by(workspace_id=api.workspace).all()
        assert sorted((e.event_type, e.new_value) for e in events) == [("CREATED", "OPEN")] * 2
        assert {e.actor_id for e in events} == {api.users["a", "AGENT"], api.users["a", "OWNER"]}


def test_missing_or_malformed_customer_is_rejected(api):
    for body in ({}, {"subject": "No customer"}, {"customer_id": "not-a-uuid", "subject": "x"}):
        assert api.call("POST", json=body).status_code == 422


@pytest.mark.parametrize(
    "fields",
    [
        {"subject": "   "},
        {"subject": "x" * 201},
        {"subject": "x", "priority": "SOON"},
        # Status, number, and assignee cannot be chosen when opening a ticket.
        {"subject": "x", "status": "CLOSED"},
        {"subject": "x", "number": 99},
        {"subject": "x", "assignee_id": str(uuid4())},
    ],
)
def test_invalid_tickets_are_rejected(api, fields):
    body = {"customer_id": str(api.customers["a"]), **fields}
    assert api.call("POST", json=body).status_code == 422


def test_a_customer_from_another_workspace_cannot_be_used(api):
    response = api.call("POST", json={"customer_id": str(api.customers["b"]), "subject": "Sneaky"})

    assert response.status_code == 404
    assert response.json()["detail"] == "Customer not found"
    with Session(api.engine) as db:
        assert db.query(Ticket).count() == 0


@pytest.mark.parametrize(("role", "allowed"), [("OWNER", True), ("ADMIN", True), ("AGENT", True), ("CUSTOMER", False)])
def test_only_staff_can_use_tickets(api, role, allowed):
    ticket = api.open()
    responses = [
        api.call("GET", role=role),
        api.call("GET", f"/{ticket['number']}", role=role),
        api.call("POST", role=role, json={"customer_id": str(api.customers["a"]), "subject": "x"}),
    ]
    expected = [200, 200, 201] if allowed else [403, 403, 403]
    assert [r.status_code for r in responses] == expected


def test_detail_by_number_stays_inside_the_workspace(api):
    ticket = api.open("Mine")
    theirs = api.call(
        "POST", of="b", workspace=api.other, json={"customer_id": str(api.customers["b"]), "subject": "Theirs"}
    ).json()

    assert api.call("GET", "/1").json()["subject"] == "Mine"
    assert api.call("GET", "/1", of="b", workspace=api.other).json()["subject"] == "Theirs"
    assert api.call("GET", "/2").status_code == 404
    assert api.call("GET", f"/{ticket['number']}", of="b").status_code == 404  # not a member
    assert {"customer", "created_by"} <= set(theirs)
    for bad in ("/0", "/abc", "/-1"):
        assert api.call("GET", bad).status_code == 422


def _set(api, number, **values):
    with Session(api.engine) as db:
        db.execute(update(Ticket).where(Ticket.workspace_id == api.workspace, Ticket.number == number).values(**values))
        db.commit()


def test_filters_search_and_sorting(api):
    bob = api._customer(api.workspace, "a", name="Bob Ray", email="bob@initech.test")
    api.open("Login fails")                       # 1
    api.open("Refund 100%", customer=bob, priority="URGENT")  # 2
    api.open("Slow page", priority="LOW")         # 3
    api.open("Invoice copy", customer=bob, priority="HIGH")   # 4
    _set(api, 2, status="RESOLVED")
    _set(api, 3, assignee_id=api.users["a", "AGENT"], status="IN_PROGRESS")
    _set(api, 4, assignee_id=api.users["a", "OWNER"])
    start = datetime(2026, 1, 1, tzinfo=UTC)
    for number, days in ((1, 3), (2, 1), (3, 4), (4, 2)):
        _set(api, number, updated_at=start + timedelta(days=days))

    def numbers(role="OWNER", **params):
        response = api.call("GET", role=role, params=params)
        assert response.status_code == 200, response.text
        return [item["number"] for item in response.json()["items"]]

    assert numbers() == [3, 1, 4, 2]
    assert numbers(sort="-created_at") == [4, 3, 2, 1]
    assert numbers(sort="created_at") == [1, 2, 3, 4]
    assert numbers(sort="priority") == [2, 4, 1, 3]
    assert numbers(status=["OPEN"]) == [1, 4]
    assert numbers(status=["OPEN", "RESOLVED"]) == [1, 4, 2]
    assert numbers(priority=["HIGH", "URGENT"]) == [4, 2]
    assert numbers(assignee="unassigned") == [1, 2]
    assert numbers(assignee="me") == [4]
    assert numbers(role="AGENT", assignee="me") == [3]
    assert numbers(assignee=str(api.users["a", "AGENT"])) == [3]
    assert numbers(customer_id=str(bob)) == [4, 2]
    assert numbers(q="LOGIN") == [1]
    assert numbers(q="initech") == [4, 2]
    assert numbers(q="bob ray") == [4, 2]
    assert numbers(q="#3") == [3]
    assert numbers(q="3") == [3]
    assert numbers(q="%") == [2]
    assert numbers(q="nothing") == []


def test_pagination_and_list_shape(api):
    for index in range(7):
        api.open(f"Ticket {index}")
    _set(api, 2, assignee_id=api.users["a", "ADMIN"])

    page = api.call("GET", params={"page": 2, "page_size": 3, "sort": "created_at"}).json()

    assert (page["total"], page["page"], page["page_size"]) == (7, 2, 3)
    assert [item["number"] for item in page["items"]] == [4, 5, 6]
    first = api.call("GET", params={"sort": "created_at", "page_size": 2}).json()["items"]
    assert first[1]["assignee"] == {"id": str(api.users["a", "ADMIN"]), "name": "Admin A", "email": "admin@a.test"}
    assert set(first[0]["customer"]) == {"id", "name", "email"}
    assert api.call("GET", params={"page": 9}).json()["items"] == []


@pytest.mark.parametrize(
    "params",
    [{"page": 0}, {"page_size": 101}, {"sort": "subject"}, {"status": "DONE"}, {"priority": "SOON"},
     {"assignee": "someone"}, {"customer_id": "nope"}, {"q": "x" * 201}],
)
def test_invalid_list_parameters_are_rejected(api, params):
    assert api.call("GET", params=params).status_code == 422


def test_another_workspaces_tickets_never_appear(api):
    api.open("Ours")
    api.call("POST", of="b", workspace=api.other, json={"customer_id": str(api.customers["b"]), "subject": "Theirs"})

    ours = api.call("GET").json()
    assert [item["subject"] for item in ours["items"]] == ["Ours"]
    assert api.call("GET", params={"customer_id": str(api.customers["b"])}).json()["items"] == []
    assert api.call("GET", of="b").status_code == 404


def test_customer_id_returned_is_a_uuid(api):
    ticket = api.open()
    assert UUID(ticket["id"]) and UUID(ticket["customer"]["id"]) == api.customers["a"]
