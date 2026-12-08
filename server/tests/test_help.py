"""Get help: the customer assistant, its limits, ticket status, and handing over to the team."""

import asyncio
import hashlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.ai.agent import HANDOVER, NOT_FOUND
from app.ai.gemini import get_gemini
from app.ai.rag_chain import RagSettings
from app.api.deps import get_current_claims
from app.api.v1.endpoints.assistant import get_rag_settings
from app.api.v1.endpoints.help import TRANSCRIPT_CUT, get_customer_daily_limit, transcript
from app.db.session import get_db
from app.main import app
from app.models.ai import AIConversation, AIMessage, AIUsageLog
from app.models.knowledge import DocumentChunk, KnowledgeSource
from app.models.profile import Profile
from app.models.support import Customer, Ticket, TicketEvent, TicketMessage
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.ticket import MAX_MESSAGE_LENGTH
from fake_gemini import FakeGemini, word_vector
from sqlite_db import create_sqlite_engine

PEOPLE = ("OWNER", "AGENT", "CUSTOMER", "CUSTOMER2")
REFUNDS = "Refunds take five working days after the return arrives."
INTERNAL = "Refunds take five working days, but staff may approve exceptions for VIP customers."


class Api:
    def __init__(self):
        self.engine = create_sqlite_engine()
        self.gemini = FakeGemini()
        self.rag = RagSettings(top_k=6, min_similarity=0.3)
        self.daily_limit = 50
        self.users = {}
        self.user = None
        self.workspace = self._workspace("a")
        self.other = self._workspace("b")

    def session(self):
        with Session(self.engine, autoflush=False) as db:
            yield db

    def _workspace(self, slug):
        workspace_id = uuid4()
        with Session(self.engine) as db:
            for person in PEOPLE:
                user_id = uuid4()
                self.users[slug, person] = user_id
                db.add(Profile(id=user_id, email=f"{person.lower()}@{slug}.test", full_name=f"{person.title()} {slug}"))
            db.flush()
            db.add(Workspace(id=workspace_id, name=slug, slug=slug, created_by=self.users[slug, "OWNER"]))
            db.flush()
            for person in PEOPLE:
                role = "CUSTOMER" if person.startswith("CUSTOMER") else person
                db.add(WorkspaceMember(workspace_id=workspace_id, user_id=self.users[slug, person], role=role))
            db.commit()
        return workspace_id

    def document(self, *sections, title="Help centre", visibility="CUSTOMERS", workspace=None):
        workspace = workspace or self.workspace
        source_id = uuid4()
        with Session(self.engine) as db:
            db.add(KnowledgeSource(
                id=source_id, workspace_id=workspace, title=title, file_name="help.md",
                storage_path=f"{workspace}/{source_id}/help.md", mime_type="text/markdown", size_bytes=100,
                content_sha256=hashlib.sha256(source_id.bytes).hexdigest(), status="READY", visibility=visibility,
            ))
            db.flush()
            for index, content in enumerate(sections):
                db.add(DocumentChunk(
                    id=uuid4(), workspace_id=workspace, source_id=source_id, chunk_index=index, content=content,
                    char_count=len(content), chunk_metadata={"headings": ["Refunds"]},
                    embedding=word_vector(content), embedding_model="gemini-embedding-001",
                ))
            db.commit()
        return source_id

    def customer_record(self, person="CUSTOMER", workspace=None, slug="a"):
        """The signed-in customer's own record, linked to their account."""
        customer_id = uuid4()
        with Session(self.engine) as db:
            db.add(Customer(
                id=customer_id, workspace_id=workspace or self.workspace, name=person.title(),
                email=f"{person.lower()}@{slug}.test", profile_id=self.users[slug, person],
            ))
            db.commit()
        return customer_id

    def ticket(self, customer_id, number, subject="Broken kettle", status="OPEN", updated_at=None):
        with Session(self.engine) as db:
            db.add(Ticket(
                id=uuid4(), workspace_id=self.workspace, number=number, customer_id=customer_id, subject=subject,
                status=status, priority="MEDIUM", updated_at=updated_at or datetime(2026, 12, 1, tzinfo=UTC),
            ))
            db.commit()

    def call(self, method, path, *, person="CUSTOMER", of="a", base="help", **kwargs):
        self.user = self.users[of, person]
        workspace = self.other if of == "b" else self.workspace

        async def go():
            async with AsyncClient(transport=ASGITransport(app=app)) as client:
                return await client.request(method, f"http://test/api/v1/workspaces/{workspace}/{base}{path}", **kwargs)

        return asyncio.run(go())

    def ask(self, question="How long do refunds take?", conversation_id=None, **kwargs):
        body = {"question": question}
        if conversation_id:
            body["conversation_id"] = str(conversation_id)
        return self.call("POST", "/ask", json=body, **kwargs)

    def asked(self, *args, **kwargs):
        response = self.ask(*args, **kwargs)
        assert response.status_code == 200, response.text
        return response.json()

    def hand_over(self, conversation_id, message="Please help me with my refund.", **kwargs):
        return self.call("POST", f"/conversations/{conversation_id}/handover", json={"message": message}, **kwargs)

    def rows(self, model):
        with Session(self.engine) as db:
            return db.scalars(select(model)).all()


@pytest.fixture
def api():
    instance = Api()
    app.dependency_overrides[get_current_claims] = lambda: {"sub": str(instance.user)}
    app.dependency_overrides[get_db] = instance.session
    app.dependency_overrides[get_gemini] = lambda: instance.gemini
    app.dependency_overrides[get_rag_settings] = lambda: instance.rag
    app.dependency_overrides[get_customer_daily_limit] = lambda: instance.daily_limit
    yield instance
    app.dependency_overrides.clear()
    instance.engine.dispose()


# Answers


def test_customers_get_answers_only_from_documents_shared_with_them(api):
    api.document(REFUNDS, title="Refund policy")
    api.document(INTERNAL, title="Staff handbook", visibility="INTERNAL")
    body = api.asked()
    answer = body["answer"]
    assert answer["outcome"] == "ANSWERED" and answer["content"] == "Refunds take five working days [1]."
    assert answer["sources"] == [{"rank": 1, "document_title": "Refund policy", "location": {"headings": ["Refunds"]}}]
    assert body["handover_offered"] is False and body["ticket_number"] is None
    [(system, prompt)] = api.gemini.generate_calls
    assert "VIP" not in prompt and "Staff handbook" not in prompt
    assert "customers" in system and "Never promise refunds" in system
    [reply] = [m for m in api.rows(AIMessage) if m.role == "ASSISTANT"]
    assert reply.steps["audience"] == "CUSTOMER"


def test_staff_only_documents_alone_give_not_found_and_offer_the_team(api):
    api.document(INTERNAL, visibility="INTERNAL")
    body = api.asked()
    assert body["answer"]["outcome"] == "NOT_FOUND" and body["answer"]["content"] == NOT_FOUND["CUSTOMER"]
    assert body["answer"]["sources"] == [] and body["handover_offered"] is True
    assert api.gemini.generate_calls == []


def test_customers_see_only_cited_documents_and_no_excerpts(api):
    api.document(REFUNDS, "Refunds for sale items are not possible.", title="Refund policy")
    api.gemini.answer = "Five working days [2]."
    [source] = api.asked()["answer"]["sources"]
    assert source == {"rank": 2, "document_title": "Refund policy", "location": {"headings": ["Refunds"]}}


def test_an_unverified_answer_is_not_shown_and_the_team_is_offered(api):
    api.document(REFUNDS)
    api.gemini.verdicts = [{"supported": False}]
    body = api.asked()
    assert body["answer"]["outcome"] == "UNVERIFIED" and "five working days" not in body["answer"]["content"]
    assert body["answer"]["sources"] == [] and body["handover_offered"] is True


def test_asking_for_a_person_offers_the_handover(api):
    api.gemini.understand = [{"intent": "WANTS_HUMAN"}]
    body = api.asked("Can I talk to someone?")
    assert body["answer"]["outcome"] == "HANDOVER" and body["answer"]["content"] == HANDOVER
    assert body["handover_offered"] is True
    # Offering is all it does: no ticket until the customer confirms.
    assert api.rows(Ticket) == []


@pytest.mark.parametrize("person", ["OWNER", "AGENT"])
def test_staff_use_the_staff_assistant_not_get_help(api, person):
    assert api.ask(person=person).status_code == 403


def test_people_outside_the_workspace_cannot_ask(api):
    api.user = api.users["b", "CUSTOMER"]

    async def go():
        async with AsyncClient(transport=ASGITransport(app=app)) as client:
            return await client.post(f"http://test/api/v1/workspaces/{api.workspace}/help/ask", json={"question": "Hi?"})

    # The workspace is not revealed to people outside it.
    assert asyncio.run(go()).status_code == 404
    assert api.rows(AIUsageLog) == []


@pytest.mark.parametrize("body", [{"question": "  "}, {"question": "x" * 2001}, {"question": "Hi?", "source_ids": [str(uuid4())]}])
def test_bad_questions_are_refused(api, body):
    assert api.call("POST", "/ask", json=body).status_code == 422
    assert api.rows(AIUsageLog) == []


# Limits


def test_each_customer_has_a_daily_limit(api):
    api.daily_limit = 2
    api.asked()
    api.asked()
    response = api.ask()
    assert response.status_code == 429
    assert response.json()["detail"].startswith("You've reached today's limit for questions.")
    # Other customers have their own allowance.
    assert api.ask(person="CUSTOMER2").status_code == 200
    assert len([u for u in api.rows(AIUsageLog) if u.operation == "EMBED_QUERY"]) == 3


def test_customers_cannot_use_up_the_teams_questions(api):
    api.rag = RagSettings(top_k=6, min_similarity=0.3, daily_limit=1, customer_daily_limit=2)
    api.asked()
    api.asked(person="CUSTOMER2")
    response = api.ask()
    assert response.status_code == 429
    assert response.json()["detail"].startswith("This workspace has reached its daily limit")
    # The team's own allowance is untouched, and counted apart.
    assert api.ask(person="AGENT", base="assistant").status_code == 200
    assert api.ask(person="OWNER", base="assistant").status_code == 429
    audiences = sorted(u.audience for u in api.rows(AIUsageLog) if u.operation == "EMBED_QUERY")
    assert audiences == ["CUSTOMER", "CUSTOMER", "STAFF"]
    # Every call is labelled with who it answered.
    assert {u.audience for u in api.rows(AIUsageLog)} == {"CUSTOMER", "STAFF"}


def test_older_usage_without_an_audience_counts_as_the_teams(api):
    api.rag = RagSettings(top_k=6, min_similarity=0.3, daily_limit=1, customer_daily_limit=5)
    with Session(api.engine) as db:
        db.add(AIUsageLog(
            id=uuid4(), workspace_id=api.workspace, user_id=api.users["a", "OWNER"], operation="EMBED_QUERY",
            model="gemini-embedding-001", item_count=1,
        ))
        db.commit()
    assert api.ask(person="AGENT", base="assistant").status_code == 429
    assert api.ask().status_code == 200


def test_staff_conversations_stay_off_get_help_after_a_role_change(api):
    """An agent made a customer must not read, continue or hand over answers from staff documents."""
    api.document(INTERNAL, visibility="INTERNAL")
    staff = api.asked(person="AGENT", base="assistant")["conversation_id"]
    with Session(api.engine) as db:
        db.execute(
            text("UPDATE workspace_members SET role = 'CUSTOMER' WHERE user_id = :user"),
            {"user": api.users["a", "AGENT"].hex},
        )
        db.commit()
    api.customer_record("AGENT")
    assert api.call("GET", "/conversations", person="AGENT").json()["items"] == []
    assert api.call("GET", f"/conversations/{staff}", person="AGENT").status_code == 404
    assert api.ask(conversation_id=staff, person="AGENT").status_code == 404
    assert api.hand_over(staff, person="AGENT").status_code == 404
    assert api.call("DELETE", f"/conversations/{staff}", person="AGENT").status_code == 404
    assert len(api.rows(AIConversation)) == 1
    # Their customer conversations start afresh.
    fresh = api.asked(person="AGENT")
    assert fresh["conversation_id"] != staff
    assert {c.audience for c in api.rows(AIConversation)} == {"STAFF", "CUSTOMER"}


def test_customer_conversations_stay_off_the_staff_assistant_after_a_role_change(api):
    mine = api.asked()["conversation_id"]
    with Session(api.engine) as db:
        db.execute(
            text("UPDATE workspace_members SET role = 'AGENT' WHERE user_id = :user"),
            {"user": api.users["a", "CUSTOMER"].hex},
        )
        db.commit()
    assert api.call("GET", "/conversations", base="assistant").json()["items"] == []
    assert api.call("GET", f"/conversations/{mine}", base="assistant").status_code == 404
    assert api.ask(conversation_id=mine, base="assistant").status_code == 404
    assert api.call("DELETE", f"/conversations/{mine}", base="assistant").status_code == 404


# Conversations


def test_customers_see_only_their_own_conversations(api):
    mine = api.asked()["conversation_id"]
    theirs = api.asked(person="CUSTOMER2")["conversation_id"]
    listed = api.call("GET", "/conversations").json()["items"]
    assert [c["id"] for c in listed] == [mine] and listed[0]["ticket_number"] is None
    assert api.call("GET", f"/conversations/{theirs}").status_code == 404
    assert api.ask(conversation_id=theirs).status_code == 404
    assert api.call("DELETE", f"/conversations/{theirs}").status_code == 404
    # Staff do not see customers' conversations in their own assistant either.
    assert api.call("GET", "/conversations", person="OWNER", base="assistant").json()["items"] == []


def test_a_conversation_shows_replies_and_whether_the_team_is_offered(api):
    api.document(INTERNAL, visibility="INTERNAL")
    conversation = api.asked()["conversation_id"]
    detail = api.call("GET", f"/conversations/{conversation}").json()
    assert [m["role"] for m in detail["messages"]] == ["USER", "ASSISTANT"]
    assert detail["messages"][1]["outcome"] == "NOT_FOUND"
    assert detail["handover_offered"] is True and detail["ticket_number"] is None


def test_follow_ups_keep_the_conversation_and_its_history(api):
    api.document(REFUNDS)
    first = api.asked()["conversation_id"]
    api.gemini.steps.clear()
    second = api.asked("And for sale items?", conversation_id=first)
    assert second["conversation_id"] == first
    assert api.gemini.steps[0][2].startswith('<history>\n<turn role="asker">\nHow long do refunds take?')


def test_customers_can_delete_their_conversation(api):
    conversation = api.asked()["conversation_id"]
    assert api.call("DELETE", f"/conversations/{conversation}").status_code == 204
    # Messages go with it on PostgreSQL (tested in tests/postgres).
    assert api.rows(AIConversation) == []
    assert api.call("GET", f"/conversations/{conversation}").status_code == 404


# Ticket status


def test_a_customer_can_ask_about_one_of_their_tickets(api):
    mine = api.customer_record()
    api.ticket(mine, 7, subject="Broken kettle", status="IN_PROGRESS")
    api.gemini.understand = [{"intent": "TICKET_STATUS", "ticket_number": 7}]
    answer = api.asked("What's happening with ticket 7?")["answer"]
    assert answer["outcome"] == "TICKET_STATUS"
    assert answer["content"] == "Ticket #7 “Broken kettle” is being worked on. It was last updated on 1 Dec 2026."
    assert api.gemini.query_calls == []


def test_another_customers_ticket_is_never_described(api):
    api.customer_record()
    someone_else = api.customer_record(person="CUSTOMER2")
    api.ticket(someone_else, 8, subject="Their private matter")
    api.gemini.understand = [{"intent": "TICKET_STATUS", "ticket_number": 8}]
    content = api.asked("Status of ticket 8?")["answer"]["content"]
    assert content.startswith("I couldn't find ticket #8 among your tickets.") and "private" not in content


def test_without_a_number_the_customer_gets_their_open_tickets(api):
    mine = api.customer_record()
    for number, status in ((1, "OPEN"), (2, "WAITING_FOR_CUSTOMER"), (3, "RESOLVED"), (4, "CLOSED"), (5, "IN_PROGRESS"), (6, "OPEN")):
        api.ticket(mine, number, subject=f"Request {number}", status=status, updated_at=datetime(2026, 12, number, tzinfo=UTC))
    api.gemini.understand = [{"intent": "TICKET_STATUS", "ticket_number": None}]
    content = api.asked("How are my tickets doing?")["answer"]["content"]
    assert content == (
        "Your open tickets:\n\n"
        "- #6 “Request 6”: open and waiting for the support team, last updated 6 Dec 2026\n"
        "- #5 “Request 5”: being worked on, last updated 5 Dec 2026\n"
        "- #2 “Request 2”: waiting for your reply, last updated 2 Dec 2026"
    )


def test_a_customer_without_a_record_has_no_tickets(api):
    api.gemini.understand = [{"intent": "TICKET_STATUS"}]
    content = api.asked("Any news on my tickets?")["answer"]["content"]
    assert content.startswith("You don't have any open tickets.")


# Handover


def test_confirming_the_handover_opens_one_ticket_with_the_conversation(api):
    api.document(INTERNAL, visibility="INTERNAL")
    conversation = api.asked("How long do refunds take?")["conversation_id"]
    response = api.hand_over(conversation, "  My refund hasn't arrived after two weeks.  ")
    assert response.status_code == 201, response.text
    assert response.json() == {"conversation_id": conversation, "ticket_number": 1}

    [ticket] = api.rows(Ticket)
    [customer] = api.rows(Customer)
    assert customer.profile_id == api.users["a", "CUSTOMER"] and customer.email == "customer@a.test"
    assert (ticket.number, ticket.subject, ticket.status, ticket.priority) == (1, "How long do refunds take?", "OPEN", "MEDIUM")
    assert ticket.customer_id == customer.id and ticket.created_by == api.users["a", "CUSTOMER"]
    assert [e.event_type for e in api.rows(TicketEvent)] == ["CREATED"]
    public, note = sorted(api.rows(TicketMessage), key=lambda m: m.created_at)
    assert (public.sender_type, public.visibility, public.body) == ("CUSTOMER", "PUBLIC", "My refund hasn't arrived after two weeks.")
    assert public.sender_user_id == api.users["a", "CUSTOMER"]
    assert (note.sender_type, note.visibility, note.sender_user_id) == ("SYSTEM", "INTERNAL", None)
    assert note.body == (
        "Conversation with the AI assistant before this ticket was opened:\n\n"
        f"Customer: How long do refunds take?\n\nAssistant: {NOT_FOUND['CUSTOMER']}"
    )
    [saved] = api.rows(AIConversation)
    assert saved.ticket_id == ticket.id

    detail = api.call("GET", f"/conversations/{conversation}").json()
    assert detail["ticket_number"] == 1 and detail["handover_offered"] is False
    assert api.call("GET", "/conversations").json()["items"][0]["ticket_number"] == 1
    # Later replies in the conversation no longer offer it.
    assert api.asked("Anything else?", conversation_id=conversation)["handover_offered"] is False


def test_the_customer_sees_their_message_but_not_the_internal_transcript(api):
    conversation = api.asked()["conversation_id"]
    api.hand_over(conversation)
    customer_view = api.call("GET", "/1/messages", base="tickets").json()
    assert [m["body"] for m in customer_view] == ["Please help me with my refund."]
    staff_view = api.call("GET", "/1/messages", person="AGENT", base="tickets").json()
    assert [m["sender_type"] for m in staff_view] == ["CUSTOMER", "SYSTEM"]


def test_an_existing_customer_record_is_used(api):
    mine = api.customer_record()
    api.hand_over(api.asked()["conversation_id"])
    [ticket] = api.rows(Ticket)
    assert ticket.customer_id == mine and len(api.rows(Customer)) == 1


def test_a_conversation_is_handed_over_only_once(api):
    conversation = api.asked()["conversation_id"]
    assert api.hand_over(conversation).status_code == 201
    again = api.hand_over(conversation)
    assert again.status_code == 409
    assert again.json()["detail"] == "This conversation was already passed to the support team as ticket #1."
    assert len(api.rows(Ticket)) == 1


def test_tickets_are_numbered_with_the_workspaces_other_tickets(api):
    api.ticket(api.customer_record(), 1)
    with Session(api.engine) as db:
        db.execute(text("UPDATE public.workspaces SET last_ticket_number = 1 WHERE id = :id"), {"id": api.workspace.hex})
        db.commit()
    assert api.hand_over(api.asked()["conversation_id"]).json()["ticket_number"] == 2


def test_nobody_can_hand_over_someone_elses_conversation(api):
    theirs = api.asked(person="CUSTOMER2")["conversation_id"]
    assert api.hand_over(theirs).status_code == 404
    assert api.hand_over(theirs, person="AGENT").status_code == 403
    assert api.hand_over(uuid4()).status_code == 404
    assert api.rows(Ticket) == []


@pytest.mark.parametrize("body", [{"message": " "}, {"message": "x" * (MAX_MESSAGE_LENGTH + 1)}, {}, {"message": "Hi", "priority": "URGENT"}])
def test_bad_handover_requests_are_refused(api, body):
    conversation = api.asked()["conversation_id"]
    assert api.call("POST", f"/conversations/{conversation}/handover", json=body).status_code == 422
    assert api.rows(Ticket) == []


def test_deleting_a_handed_over_conversation_keeps_the_ticket(api):
    conversation = api.asked()["conversation_id"]
    api.hand_over(conversation)
    assert api.call("DELETE", f"/conversations/{conversation}").status_code == 204
    assert len(api.rows(Ticket)) == 1 and len(api.rows(TicketMessage)) == 2


def test_a_long_conversation_keeps_its_newest_messages_in_the_note():
    messages = [
        AIMessage(role="USER" if i % 2 == 0 else "ASSISTANT", content=f"Message {i} " + "x" * 3000) for i in range(8)
    ]
    note = transcript(messages)
    assert len(note) <= MAX_MESSAGE_LENGTH
    assert TRANSCRIPT_CUT in note and "Message 7" in note and "Message 0" not in note
    assert note.index("Message 6") < note.index("Message 7")


def test_one_huge_message_is_cut_to_fit():
    note = transcript([AIMessage(role="USER", content="y" * 20000)])
    assert len(note) <= MAX_MESSAGE_LENGTH and note.endswith("…")
