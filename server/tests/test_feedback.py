"""Thumbs up or down on answers, from staff and from customers."""

from sqlalchemy.orm import Session

from app.models.ai import AIFeedback
from test_help import REFUNDS, api  # noqa: F401  (the fixture)


def _answer(api, **kwargs):
    api.document(REFUNDS)
    return api.asked(**kwargs)["answer"]["id"]


def rate(api, message, body, *, person="CUSTOMER", base="help", **kwargs):
    return api.call("PUT", f"/messages/{message}/feedback", json=body, person=person, base=base, **kwargs)


def test_a_customer_can_rate_change_and_take_back_an_answer(api):
    message = _answer(api)
    assert rate(api, message, {"rating": "UP"}).json() == {"rating": "UP", "reason": None}
    changed = rate(api, message, {"rating": "DOWN", "reason": "INCOMPLETE"})
    assert changed.json() == {"rating": "DOWN", "reason": "INCOMPLETE"}
    rows = api.rows(AIFeedback)
    assert len(rows) == 1 and rows[0].audience == "CUSTOMER" and rows[0].rating == "DOWN"
    conversation = api.call("GET", "/conversations").json()["items"][0]["id"]
    shown = api.call("GET", f"/conversations/{conversation}").json()["messages"]
    assert shown[0]["feedback"] is None
    assert shown[1]["feedback"] == {"rating": "DOWN", "reason": "INCOMPLETE"}
    assert api.call("DELETE", f"/messages/{message}/feedback").status_code == 204
    assert api.rows(AIFeedback) == []
    assert api.call("GET", f"/conversations/{conversation}").json()["messages"][1]["feedback"] is None


def test_staff_rate_answers_in_the_assistant(api):
    api.document(REFUNDS)
    message = api.asked(person="AGENT", base="assistant")["answer"]["id"]
    assert rate(api, message, {"rating": "UP"}, person="AGENT", base="assistant").status_code == 200
    assert [f.audience for f in api.rows(AIFeedback)] == ["STAFF"]
    conversation = api.call("GET", "/conversations", person="AGENT", base="assistant").json()["items"][0]["id"]
    detail = api.call("GET", f"/conversations/{conversation}", person="AGENT", base="assistant").json()
    assert detail["messages"][1]["feedback"]["rating"] == "UP"


def test_a_reason_goes_only_with_a_thumbs_down_and_from_the_list(api):
    message = _answer(api)
    assert rate(api, message, {"rating": "UP", "reason": "OTHER"}).status_code == 422
    assert rate(api, message, {"rating": "DOWN", "reason": "Because I said so"}).status_code == 422
    assert rate(api, message, {"rating": "MAYBE"}).status_code == 422
    assert rate(api, message, {"rating": "UP", "comment": "hi"}).status_code == 422
    assert api.rows(AIFeedback) == []


def test_people_can_rate_only_their_own_answers(api):
    message = _answer(api)
    # Another customer, a member of another workspace's answer, and staff cannot rate it.
    assert rate(api, message, {"rating": "UP"}, person="CUSTOMER2").status_code == 404
    assert rate(api, message, {"rating": "UP"}, person="AGENT", base="assistant").status_code == 404
    assert api.call("DELETE", f"/messages/{message}/feedback", person="CUSTOMER2").status_code == 404
    assert rate(api, message, {"rating": "UP"}, person="CUSTOMER", of="b").status_code == 404
    assert api.rows(AIFeedback) == []


def test_a_question_cannot_be_rated(api):
    api.document(REFUNDS)
    question = api.asked()["question"]["id"]
    assert rate(api, question, {"rating": "UP"}).status_code == 404


def test_only_the_right_audience_can_rate_after_a_role_change(api):
    """An answer from the staff assistant cannot be rated through Get help, and the reverse."""
    api.document(REFUNDS)
    staff = api.asked(person="AGENT", base="assistant")["answer"]["id"]
    with Session(api.engine) as db:
        from sqlalchemy import text

        db.execute(
            text("UPDATE workspace_members SET role = 'CUSTOMER' WHERE user_id = :user"),
            {"user": api.users["a", "AGENT"].hex},
        )
        db.commit()
    assert rate(api, staff, {"rating": "UP"}, person="AGENT").status_code == 404


def test_each_person_has_their_own_rating_of_an_answer(api):
    message = _answer(api)
    assert rate(api, message, {"rating": "UP"}).status_code == 200
    conversation = api.call("GET", "/conversations").json()["items"][0]["id"]
    # Another person never sees it.
    assert api.call("GET", f"/conversations/{conversation}", person="CUSTOMER2").status_code == 404
    assert len(api.rows(AIFeedback)) == 1
