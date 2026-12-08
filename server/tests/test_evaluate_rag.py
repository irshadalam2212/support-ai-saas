"""The evaluation tool: question files, scoring, threshold choice, and that it saves nothing."""

import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.gemini import AIUnavailable
from app.ai.rag_chain import RagSettings
from app.models.ai import AIConversation, AIMessage, AIUsageLog
from app.models.knowledge import DocumentChunk, KnowledgeSource
from app.models.profile import Profile
from app.models.workspace import Workspace
from app.services import evaluate_rag
from app.services.evaluate_rag import (
    EvalQuestion,
    Scored,
    ThresholdResult,
    check_answers,
    load_questions,
    ready_titles,
    recommend,
    score_questions,
    sweep,
    unknown_titles,
)
from fake_gemini import FakeGemini, word_vector
from sqlite_db import create_sqlite_engine

EXAMPLE = Path(__file__).resolve().parents[1] / "eval" / "questions.example.json"


def q(question, *expect):
    return EvalQuestion(question, frozenset(t.lower() for t in expect))


@pytest.fixture
def db():
    engine = create_sqlite_engine()
    with Session(engine) as session:
        yield session
    engine.dispose()


def _workspace(db):
    owner, workspace_id = uuid4(), uuid4()
    db.add(Profile(id=owner, email=f"{owner}@t.test"))
    db.flush()
    db.add(Workspace(id=workspace_id, name="W", slug=workspace_id.hex, created_by=owner))
    db.commit()
    return workspace_id


def _document(db, workspace_id, title, *sections, status="READY"):
    source_id = uuid4()
    db.add(KnowledgeSource(
        id=source_id, workspace_id=workspace_id, title=title, file_name="f.md", storage_path=f"{workspace_id}/{source_id}/f.md",
        mime_type="text/markdown", size_bytes=1, content_sha256=hashlib.sha256(source_id.bytes).hexdigest(), status=status,
    ))
    db.flush()
    for index, content in enumerate(sections):
        db.add(DocumentChunk(
            id=uuid4(), workspace_id=workspace_id, source_id=source_id, chunk_index=index, content=content,
            char_count=len(content), chunk_metadata={}, embedding=word_vector(content), embedding_model="gemini-embedding-001",
        ))
    db.commit()


# Question files


def test_the_example_file_is_valid():
    questions = load_questions(EXAMPLE)
    assert len(questions) == 7
    assert questions[0] == q("How long does a refund take?", "refund policy")
    assert questions[3].expect == {"refund policy", "shipping"}
    assert sum(not item.answerable for item in questions) == 3


def test_titles_are_matched_without_case_or_spaces(tmp_path):
    path = tmp_path / "q.json"
    path.write_text(json.dumps([{"question": "  Hi? ", "expect": ["  Refund Policy "]}]), encoding="utf-8")
    assert load_questions(path) == [q("Hi?", "refund policy")]


@pytest.mark.parametrize("content", [
    "not json",
    "[]",
    '{"question": "x", "expect": []}',
    '[{"question": "", "expect": []}]',
    '[{"question": "x"}]',
    '[{"question": "x", "expect": "Refund policy"}]',
    '[{"question": "x", "expect": [""]}]',
])
def test_bad_question_files_are_explained(tmp_path, content):
    path = tmp_path / "q.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        load_questions(path)
    assert str(path) in str(stopped.value)


def test_a_missing_file_points_to_the_example(tmp_path):
    with pytest.raises(SystemExit, match="questions.example.json"):
        load_questions(tmp_path / "missing.json")


def test_unknown_titles_are_reported():
    questions = [q("a", "Refund policy"), q("b", "Refnd policy"), q("c")]
    assert unknown_titles(questions, ["Refund Policy", "Shipping"]) == {"refnd policy"}


# Scoring and thresholds


def test_scores_come_from_this_workspace_and_ready_documents_only(db):
    workspace_id, other = _workspace(db), _workspace(db)
    _document(db, workspace_id, "Refund policy", "Refunds take five working days.")
    _document(db, workspace_id, "Shipping", "Shipping takes ten days by courier.")
    _document(db, workspace_id, "Draft", "Refunds take five working days.", status="PROCESSING")
    _document(db, other, "Refund policy B", "Refunds take five working days.")
    gemini = FakeGemini()

    assert ready_titles(db, workspace_id) == ["Refund policy", "Shipping"]
    [refunds, offtopic] = score_questions(
        db, gemini, workspace_id, [q("How long do refunds take?", "Refund policy"), q("Capital of France?")], top_k=6
    )
    assert [title for title, _ in refunds.sections] == ["Refund policy", "Shipping"]
    assert refunds.best_expected() > 0.4 > refunds.best_other()
    assert refunds.found(0.4) and refunds.top_is_expected(0.4) and not refunds.found(0.99)
    assert offtopic.refused(0.1) and offtopic.best_expected() is None
    assert gemini.query_calls == ["How long do refunds take?", "Capital of France?"]
    assert gemini.generate_calls == []
    usage = db.scalars(select(AIUsageLog)).all()
    assert [(u.operation, u.user_id, u.workspace_id) for u in usage] == [("EMBED_QUERY", None, workspace_id)] * 2


def test_sweep_counts_found_and_refused_at_each_threshold():
    scored = [
        Scored(q("a", "Doc"), [("Doc", 0.72), ("Other", 0.5)]),
        Scored(q("b", "Doc"), [("Other", 0.61), ("Doc", 0.58)]),
        Scored(q("c"), [("Doc", 0.55)]),
        Scored(q("d"), []),
    ]
    by = {r.threshold: r for r in sweep(scored, [0.5, 0.6, 0.7, 0.8])}
    assert (by[0.5].found, by[0.5].top_first, by[0.5].refused) == (2, 1, 1)
    assert (by[0.6].found, by[0.6].top_first, by[0.6].refused) == (1, 1, 2)
    assert (by[0.8].found, by[0.8].refused) == (0, 2)
    assert by[0.6].score == pytest.approx((1 / 2 + 2 / 2) / 2)
    assert (by[0.5].answerable, by[0.5].unanswerable) == (2, 2)


def _results(*scores):
    # found/refused chosen so each threshold gets the given score with 10 of each question kind.
    return [
        ThresholdResult(round(0.4 + 0.05 * i, 2), found=int(s * 10), top_first=0, answerable=10, refused=int(s * 10), unanswerable=10)
        for i, s in enumerate(scores)
    ]


@pytest.mark.parametrize(("scores", "expected"), [
    ((0.5, 0.7, 0.9, 0.7), 0.5),            # a single best
    ((0.5, 0.9, 0.9, 0.9, 0.6), 0.5),       # the middle of a run
    ((0.9, 0.9, 0.6), 0.43),                # the middle (0.425), rounded to 2 places
    ((0.9, 0.5, 0.9), 0.4),                 # two separate runs: the first
])
def test_recommend_picks_the_middle_of_the_best_run(scores, expected):
    assert recommend(_results(*scores)) == expected


def test_score_needs_only_one_kind_of_question():
    assert ThresholdResult(0.5, 3, 3, 4, 0, 0).score == 0.75
    assert ThresholdResult(0.5, 0, 0, 0, 1, 2).score == 0.5


# Gemini slowing us down


def test_slow_down_answers_are_retried_after_a_wait(db, monkeypatch):
    workspace_id = _workspace(db)
    gemini = FakeGemini()
    calls = {"n": 0}
    original = gemini.embed_query

    def flaky(text):
        calls["n"] += 1
        if calls["n"] < 3:
            raise AIUnavailable("429")
        return original(text)

    gemini.embed_query = flaky
    waits = []
    score_questions(db, gemini, workspace_id, [q("x")], top_k=6, sleep=waits.append)
    assert waits == [evaluate_rag.RETRY_WAIT_SECONDS] * 2


def test_it_gives_up_after_the_last_retry(db):
    workspace_id = _workspace(db)
    gemini = FakeGemini()
    gemini.error = AIUnavailable("429")
    waits = []
    with pytest.raises(AIUnavailable):
        score_questions(db, gemini, workspace_id, [q("x")], top_k=6, sleep=waits.append)
    assert len(waits) == evaluate_rag.RETRIES


# Answers


def test_answers_are_checked_against_what_was_expected_and_only_usage_is_saved(db):
    workspace_id = _workspace(db)
    _document(db, workspace_id, "Refund policy", "Refunds take five working days.")
    _document(db, workspace_id, "Shipping", "Shipping takes ten days by courier.")
    gemini = FakeGemini()
    rag = RagSettings(top_k=6, min_similarity=0.3)
    questions = [
        q("How long do refunds take?", "Refund policy"),     # answered, cites [1] = Refund policy
        q("How long does shipping take?", "Refund policy"),  # cites the wrong document
        q("Capital of France?"),                             # nothing close: refused without the model
        q("Do refunds take long?"),                          # should be refused but gets answered
    ]
    checks = check_answers(db, gemini, rag, workspace_id, questions, sleep=lambda _s: None)
    assert [c.passed for c in checks] == [True, False, True, False]
    assert checks[0].cited_titles == {"refund policy"} and checks[1].cited_titles == {"shipping"}
    assert not checks[2].found and checks[2].outcome == "NOT_FOUND"
    assert [c.outcome for c in checks] == ["ANSWERED", "ANSWERED", "NOT_FOUND", "ANSWERED"]
    assert len(gemini.generate_calls) == 3
    # Answered: understand, answer, check. Refused: understand, then a rewrite that found nothing new.
    assert [c.model_calls for c in checks] == [3, 3, 2, 3]

    for model in (AIConversation, AIMessage):
        assert db.scalar(select(func.count()).select_from(model)) == 0
    usage = db.scalars(select(AIUsageLog)).all()
    assert sorted(u.operation for u in usage) == sorted(
        ["EMBED_QUERY"] * 4 + ["UNDERSTAND"] * 4 + ["GENERATE_ANSWER"] * 3 + ["VERIFY"] * 3 + ["REWRITE"]
    )
    assert {u.user_id for u in usage} == {None} and {u.workspace_id for u in usage} == {workspace_id}
    assert {u.input_tokens for u in usage if u.operation == "GENERATE_ANSWER"} == {250}


def test_answers_that_fail_the_check_count_as_not_answered(db):
    workspace_id = _workspace(db)
    _document(db, workspace_id, "Refund policy", "Refunds take five working days.")
    gemini = FakeGemini()
    gemini.verdicts = [{"supported": False}]
    [check] = check_answers(
        db, gemini, RagSettings(top_k=6, min_similarity=0.3), workspace_id,
        [q("How long do refunds take?", "Refund policy")], sleep=lambda _s: None,
    )
    assert check.outcome == "UNVERIFIED" and not check.passed


def test_the_customer_audience_uses_only_shared_documents(db):
    workspace_id = _workspace(db)
    _document(db, workspace_id, "Refund policy", "Refunds take five working days.")
    assert evaluate_rag.ready_titles(db, workspace_id, "CUSTOMER") == []
    gemini = FakeGemini()
    [check] = check_answers(
        db, gemini, RagSettings(top_k=6, min_similarity=0.3), workspace_id,
        [q("How long do refunds take?", "Refund policy")], sleep=lambda _s: None, audience="CUSTOMER",
    )
    assert check.outcome == "NOT_FOUND" and gemini.generate_calls == []
    scored = score_questions(db, gemini, workspace_id, [q("How long do refunds take?")], top_k=6, audience="CUSTOMER")
    assert scored[0].sections == []


def test_a_failed_attempt_is_retried_and_its_calls_are_still_logged(db):
    workspace_id = _workspace(db)
    _document(db, workspace_id, "Refund policy", "Refunds take five working days.")
    gemini = FakeGemini()
    original = gemini.generate
    failures = [AIUnavailable("429")]

    def flaky(system, prompt, **kwargs):
        if "You check an answer" in system and failures:
            raise failures.pop()
        return original(system, prompt, **kwargs)

    gemini.generate = flaky
    waits = []
    [check] = check_answers(
        db, gemini, RagSettings(top_k=6, min_similarity=0.3), workspace_id,
        [q("How long do refunds take?", "Refund policy")], sleep=waits.append,
    )
    assert check.passed and waits == [evaluate_rag.RETRY_WAIT_SECONDS]
    usage = sorted(u.operation for u in db.scalars(select(AIUsageLog)).all())
    # First try: embed, understand, answer (the check failed). Second try: all four.
    assert usage == sorted(["EMBED_QUERY"] * 2 + ["UNDERSTAND"] * 2 + ["GENERATE_ANSWER"] * 2 + ["VERIFY"])
