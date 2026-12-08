"""Measure how well the assistant finds the right documents, and choose RAG_MIN_SIMILARITY.

Run from the server folder:

    python -m app.services.evaluate_rag                                  # list workspaces
    python -m app.services.evaluate_rag --workspace <id>                 # search only
    python -m app.services.evaluate_rag --workspace <id> --answers       # also answer, through the agent
    python -m app.services.evaluate_rag --workspace <id> --answers --audience CUSTOMER

Questions come from eval/questions.json (see eval/questions.example.json). Each
names the document titles that should answer it; an empty list means the
knowledge base should NOT answer it. Include both kinds: the threshold is a
balance between finding real answers and refusing questions the documents don't
cover.

Searching uses the API's restricted login and Row Level Security, so it sees
exactly what the assistant sees. Only its Gemini usage is saved, in
ai_usage_logs with no user (people's questions always have one), so the cost is
visible and counts towards the workspace's daily limit. Each question costs one
embedding call; with --answers, also the agent's calls (usually three: understand,
answer, check; at most five).

--audience CUSTOMER evaluates what customers get: only documents shared with
customers are searched, and the customer wording is used.
"""

import argparse
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.ai.agent import AgentReply, AgentTools, Call, run_agent
from app.ai.gemini import AIRejected, AIUnavailable, GeminiClient, gemini_from_settings
from app.ai.rag_chain import RagSettings
from app.ai.retriever import search_sections
from app.core.config import get_settings
from app.db.session import build_sqlalchemy_url
from app.db.workspace_context import use_workspace
from app.models import ai, knowledge, profile, support, workspace  # noqa: F401  (every table)
from app.models.ai import AIUsageLog
from app.models.knowledge import KnowledgeSource
from app.models.workspace import Workspace

DEFAULT_QUESTIONS = Path("eval/questions.json")
DEFAULT_THRESHOLDS = tuple(round(0.40 + 0.05 * step, 2) for step in range(9))  # 0.40 … 0.80
RETRY_WAIT_SECONDS = 20
RETRIES = 3


@dataclass(frozen=True)
class EvalQuestion:
    question: str
    # Lower-cased document titles that answer it; empty means it should not be answered.
    expect: frozenset[str]

    @property
    def answerable(self) -> bool:
        return bool(self.expect)


@dataclass(frozen=True)
class Scored:
    item: EvalQuestion
    # (document title, similarity), best first.
    sections: list[tuple[str, float]]

    def best_expected(self) -> float | None:
        scores = [similarity for title, similarity in self.sections if title.lower() in self.item.expect]
        return max(scores) if scores else None

    def best_other(self) -> float | None:
        scores = [similarity for title, similarity in self.sections if title.lower() not in self.item.expect]
        return max(scores) if scores else None

    def found(self, threshold: float) -> bool:
        best = self.best_expected()
        return best is not None and best >= threshold

    def top_is_expected(self, threshold: float) -> bool:
        return bool(self.sections) and self.sections[0][1] >= threshold and self.sections[0][0].lower() in self.item.expect

    def refused(self, threshold: float) -> bool:
        return not self.sections or self.sections[0][1] < threshold


@dataclass(frozen=True)
class ThresholdResult:
    threshold: float
    found: int
    top_first: int
    answerable: int
    refused: int
    unanswerable: int

    @property
    def score(self) -> float:
        """Finding and refusing weigh the same, whatever the number of each kind of question."""
        parts = []
        if self.answerable:
            parts.append(self.found / self.answerable)
        if self.unanswerable:
            parts.append(self.refused / self.unanswerable)
        return sum(parts) / len(parts) if parts else 0.0


def load_questions(path: Path) -> list[EvalQuestion]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"{path} not found. Copy eval/questions.example.json to {path} and write your own questions.") from None
    except json.JSONDecodeError as error:
        raise SystemExit(f"{path} is not valid JSON: {error}") from None
    if not isinstance(raw, list) or not raw:
        raise SystemExit(f"{path} must be a JSON list of questions.")
    questions = []
    for number, entry in enumerate(raw, start=1):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("question"), str)
            or not entry["question"].strip()
            or not isinstance(entry.get("expect"), list)
            or not all(isinstance(title, str) and title.strip() for title in entry["expect"])
        ):
            raise SystemExit(f'Question {number} in {path} needs "question" (text) and "expect" (a list of document titles, or []).')
        questions.append(EvalQuestion(entry["question"].strip(), frozenset(t.strip().lower() for t in entry["expect"])))
    return questions


def _visibility(audience: str) -> str | None:
    return "CUSTOMERS" if audience == "CUSTOMER" else None


def ready_titles(db: Session, workspace_id: UUID, audience: str = "STAFF") -> list[str]:
    """Titles of the Ready documents this audience's answers can come from."""
    query = select(KnowledgeSource.title).where(
        KnowledgeSource.workspace_id == workspace_id, KnowledgeSource.status == "READY"
    )
    if audience == "CUSTOMER":
        query = query.where(KnowledgeSource.visibility == "CUSTOMERS")
    return list(db.scalars(query.order_by(KnowledgeSource.title)))


def unknown_titles(questions: Sequence[EvalQuestion], titles: Sequence[str]) -> set[str]:
    """Expected titles that match no Ready document, usually a typo."""
    known = {title.lower() for title in titles}
    return {title for q in questions for title in q.expect if title not in known}


def _with_retries(call: Callable, sleep: Callable[[float], None]):
    """Free Gemini keys allow few calls a minute; wait and try again when told to slow down."""
    for attempt in range(RETRIES + 1):
        try:
            return call()
        except AIUnavailable:
            if attempt == RETRIES:
                raise
            sleep(RETRY_WAIT_SECONDS)


def _log_usage(db: Session, workspace_id: UUID, operation: str, model: str, generation=None) -> None:
    """Record one Gemini call made by this tool. No user: that marks it as an evaluation run."""
    db.add(AIUsageLog(
        id=uuid4(), workspace_id=workspace_id, user_id=None, operation=operation, model=model, item_count=1,
        input_tokens=generation.input_tokens if generation else None,
        output_tokens=generation.output_tokens if generation else None,
    ))
    db.commit()


def score_questions(
    db: Session, gemini: GeminiClient, workspace_id: UUID, questions: Sequence[EvalQuestion], *,
    top_k: int, sleep: Callable[[float], None] = time.sleep, audience: str = "STAFF",
) -> list[Scored]:
    results = []
    for item in questions:
        vector = _with_retries(lambda: gemini.embed_query(item.question), sleep)
        _log_usage(db, workspace_id, "EMBED_QUERY", gemini.embedding_model)
        # No threshold here: every score is needed to compare thresholds.
        sections = search_sections(
            db, workspace_id, vector, model=gemini.embedding_model, top_k=top_k, min_similarity=-1.0,
            visibility=_visibility(audience),
        )
        db.rollback()
        results.append(Scored(item, [(s.document_title, s.similarity) for s in sections]))
    return results


def sweep(scored: Sequence[Scored], thresholds: Sequence[float]) -> list[ThresholdResult]:
    answerable = [s for s in scored if s.item.answerable]
    unanswerable = [s for s in scored if not s.item.answerable]
    return [
        ThresholdResult(
            threshold=t,
            found=sum(s.found(t) for s in answerable),
            top_first=sum(s.top_is_expected(t) for s in answerable),
            answerable=len(answerable),
            refused=sum(s.refused(t) for s in unanswerable),
            unanswerable=len(unanswerable),
        )
        for t in sorted(thresholds)
    ]


def recommend(results: Sequence[ThresholdResult]) -> float:
    """The middle of the best-scoring run of thresholds, which leaves room for new wording either side."""
    best = max(r.score for r in results)
    winners = [r.threshold for r in results if abs(r.score - best) < 1e-9]
    # Use the first unbroken run of winners only.
    run = [winners[0]]
    ordered = [r.threshold for r in results]
    for value in winners[1:]:
        if ordered.index(value) == ordered.index(run[-1]) + 1:
            run.append(value)
        else:
            break
    return round((run[0] + run[-1]) / 2, 2)


@dataclass(frozen=True)
class AnswerCheck:
    item: EvalQuestion
    text: str
    outcome: str
    grounded: bool
    cited_titles: frozenset[str]
    # Whether the agent rewrote the search, and how many model calls it made.
    rewritten: bool = False
    model_calls: int = 0

    @property
    def found(self) -> bool:
        return self.outcome == "ANSWERED"

    @property
    def passed(self) -> bool:
        if not self.item.answerable:
            return not self.found
        return self.found and self.grounded and bool(self.cited_titles & self.item.expect)


def _log_calls(db: Session, workspace_id: UUID, calls: Sequence[Call]) -> None:
    for call in calls:
        db.add(AIUsageLog(
            id=uuid4(), workspace_id=workspace_id, user_id=None, operation=call.operation, model=call.model,
            item_count=1, input_tokens=call.input_tokens, output_tokens=call.output_tokens,
        ))
    db.commit()


def check_answers(
    db: Session, gemini: GeminiClient, rag: RagSettings, workspace_id: UUID, questions: Sequence[EvalQuestion], *,
    sleep: Callable[[float], None] = time.sleep, audience: str = "STAFF",
) -> list[AnswerCheck]:
    """Each question through the agent, as a new conversation, exactly as people would ask it."""

    def search(vector: list[float]):
        sections = search_sections(
            db, workspace_id, vector, model=gemini.embedding_model, top_k=rag.top_k,
            min_similarity=rag.min_similarity, visibility=_visibility(audience),
        )
        db.rollback()
        return sections

    checks = []
    for item in questions:
        def attempt() -> AgentReply:
            calls: list[Call] = [Call("EMBED_QUERY", gemini.embedding_model)]
            try:
                db.rollback()
                return run_agent(gemini, AgentTools(search=search), audience=audience, message=item.question, calls=calls)
            finally:
                # Every call is logged, including those of an attempt that failed part way.
                _log_calls(db, workspace_id, calls)

        reply = _with_retries(attempt, sleep)
        cited = frozenset(reply.sections[rank - 1].document_title.lower() for rank in reply.cited)
        checks.append(AnswerCheck(
            item, reply.text, reply.outcome, reply.grounded, cited,
            rewritten=reply.steps["rewritten"], model_calls=reply.steps["model_calls"],
        ))
    return checks


def _fmt(value: float | None) -> str:
    return "  -  " if value is None else f"{value:.2f}"


def _short(text: str, width: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 1] + "…"


def print_report(scored: Sequence[Scored], results: Sequence[ThresholdResult], current: float) -> float:
    print("\nPer question (similarity of the best section; higher is closer):")
    print(f"  {'question':<52} {'kind':<11} {'expected':>8} {'other':>6}  top result")
    for s in scored:
        kind = "answerable" if s.item.answerable else "off-topic"
        top = _short(s.sections[0][0], 30) if s.sections else "(nothing)"
        print(f"  {_short(s.item.question, 52):<52} {kind:<11} {_fmt(s.best_expected()):>8} {_fmt(s.best_other()):>6}  {top}")

    print("\nBy threshold:")
    print(f"  {'threshold':>9}  {'found':>9}  {'best first':>10}  {'refused':>9}  score")
    for r in results:
        marker = "  <- current" if abs(r.threshold - current) < 1e-9 else ""
        found = f"{r.found}/{r.answerable}" if r.answerable else "-"
        refused = f"{r.refused}/{r.unanswerable}" if r.unanswerable else "-"
        first = f"{r.top_first}/{r.answerable}" if r.answerable else "-"
        print(f"  {r.threshold:>9.2f}  {found:>9}  {first:>10}  {refused:>9}  {r.score:.2f}{marker}")

    choice = recommend(results)
    print(f"\nRecommended RAG_MIN_SIMILARITY={choice} (currently {current}).")
    if not any(r.unanswerable for r in results[:1]):
        print("Note: no off-topic questions (expect: []), so this cannot check that unrelated questions are refused.")
    if not any(r.answerable for r in results[:1]):
        print("Note: no answerable questions, so this cannot check that real questions are answered.")
    return choice


def print_answers(checks: Sequence[AnswerCheck], threshold: float) -> None:
    passed = sum(c.passed for c in checks)
    calls = sum(c.model_calls for c in checks)
    print(f"\nAnswers at RAG_MIN_SIMILARITY={threshold}: {passed}/{len(checks)} as expected ({calls} model calls).")
    for c in checks:
        verdict = "ok  " if c.passed else "MISS"
        kind = "answer" if c.item.answerable else "refuse"
        retried = ", rewritten" if c.rewritten else ""
        print(f"  {verdict} [{kind}] {_short(c.item.question, 52):<52} {c.outcome}{retried}")
        if not c.passed:
            print(f"         got: {_short(c.text, 100)}")


def _list_workspaces() -> None:
    settings = get_settings()
    if not settings.migration_database_url:
        raise SystemExit("Pass --workspace <id>. (Set MIGRATION_DATABASE_URL to list workspaces here.)")
    engine = create_engine(build_sqlalchemy_url(settings.migration_database_url))
    try:
        with Session(engine) as db:
            ready = (
                select(func.count())
                .where(KnowledgeSource.workspace_id == Workspace.id, KnowledgeSource.status == "READY")
                .scalar_subquery()
            )
            rows = db.execute(select(Workspace.id, Workspace.name, ready).order_by(Workspace.name)).all()
    finally:
        engine.dispose()
    print("Workspaces (id, Ready documents, name). Run again with --workspace <id>:")
    for workspace_id, name, count in rows:
        print(f"  {workspace_id}  {count:>3}  {name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--workspace", type=UUID, help="the workspace to search; omit to list workspaces")
    parser.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS, help=f"default {DEFAULT_QUESTIONS}")
    parser.add_argument("--answers", action="store_true", help="also write answers at --threshold and check them")
    parser.add_argument("--threshold", type=float, help="for --answers; default RAG_MIN_SIMILARITY")
    parser.add_argument(
        "--audience", choices=("STAFF", "CUSTOMER"), default="STAFF",
        help="CUSTOMER searches only documents shared with customers; default STAFF",
    )
    args = parser.parse_args()

    if args.workspace is None:
        _list_workspaces()
        return

    settings = get_settings()
    questions = load_questions(args.questions)
    gemini = gemini_from_settings()
    if gemini is None:
        raise SystemExit("Set GEMINI_API_KEY in server/.env first.")
    if not settings.database_url:
        raise SystemExit("Set DATABASE_URL in server/.env first.")

    engine = create_engine(build_sqlalchemy_url(settings.database_url))
    try:
        with Session(engine) as db:
            use_workspace(db, args.workspace)
            titles = ready_titles(db, args.workspace, args.audience)
            if not titles:
                shared = " shared with customers" if args.audience == "CUSTOMER" else ""
                raise SystemExit(f"This workspace has no Ready documents{shared} (or the id is wrong).")
            print(f"Searching {len(titles)} Ready document(s): {', '.join(titles)}")
            unknown = unknown_titles(questions, titles)
            if unknown:
                raise SystemExit(f"These expected titles match no Ready document: {', '.join(sorted(unknown))}")
            kinds = sum(q.answerable for q in questions)
            print(f"{len(questions)} question(s): {kinds} answerable, {len(questions) - kinds} off-topic.")

            try:
                scored = score_questions(
                    db, gemini, args.workspace, questions, top_k=settings.rag_top_k, audience=args.audience,
                )
                print_report(scored, sweep(scored, DEFAULT_THRESHOLDS), settings.rag_min_similarity)
                if args.answers:
                    threshold = settings.rag_min_similarity if args.threshold is None else args.threshold
                    rag = RagSettings(top_k=settings.rag_top_k, min_similarity=threshold)
                    checks = check_answers(db, gemini, rag, args.workspace, questions, audience=args.audience)
                    print_answers(checks, threshold)
            except (AIUnavailable, AIRejected) as error:
                raise SystemExit(f"Gemini refused or failed: {error}") from None
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
