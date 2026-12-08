"""The assistant agent: one reply to one message, as a small LangGraph graph.

    understand ─┬─ QUESTION ──> search ──> answer ──> verify ──> ANSWERED or UNVERIFIED
                │                 │  ▲        │
                │       nothing found │      not in sources
                │                 ▼  │        │
                │               rewrite <─────┘   (once; then NOT_FOUND)
                ├─ CHAT ──────────> a fixed friendly reply
                ├─ UNCLEAR ───────> a question back (CLARIFY)
                ├─ WANTS_HUMAN ───> offer to hand over to the team (customers only)
                └─ TICKET_STATUS ─> ticket_status tool (customers only)

Limits: at most five model calls per message (usually three), each with the
client's 30 second timeout, and 60 seconds in all. Every model call is added to
`calls` as it happens, so the caller can log usage even when a later step fails.

The agent saves nothing and holds no database transaction; the caller's tools do
the searching, and the caller stores the reply.
"""

import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from app.ai.agent_prompts import (
    REWRITE_SYSTEM,
    VERIFY_SYSTEM,
    parse_json,
    rewrite_prompt,
    understand_prompt,
    understand_system,
    verify_prompt,
)
from app.ai.gemini import AIUnavailable, GeminiClient, Generation
from app.ai.prompts import (
    NOT_IN_SOURCES,
    PromptSource,
    Turn,
    answer_system_prompt,
    build_prompt,
    clean_citations,
    describe_location,
)
from app.ai.retriever import RetrievedSection

logger = logging.getLogger(__name__)

Audience = Literal["STAFF", "CUSTOMER"]

TIME_BUDGET_SECONDS = 60.0
# A model call is not started with less time than this left.
MIN_CALL_SECONDS = 5.0
MAX_QUERY_CHARS = 500
MAX_CLARIFY_CHARS = 300
INTENTS = ("QUESTION", "CHAT", "UNCLEAR", "WANTS_HUMAN", "TICKET_STATUS")
CUSTOMER_ONLY_INTENTS = ("WANTS_HUMAN", "TICKET_STATUS")

NOT_FOUND = {
    "STAFF": (
        "I couldn't find this in the knowledge base. Try rephrasing the question, "
        "or add a document that covers it."
    ),
    "CUSTOMER": (
        "I couldn't find an answer to that. You can rephrase your question, "
        "or I can pass it to our support team."
    ),
}
UNVERIFIED = {
    "STAFF": (
        "I found related sections but couldn't confirm an answer from them, so I'm not showing one. "
        "Check the sections below, or rephrase the question."
    ),
    "CUSTOMER": (
        "I'm not able to give you a reliable answer to this. "
        "I can pass your question to our support team instead."
    ),
}
CHAT_REPLIES = {
    "GREETING": "Hello! What can I help you with?",
    "THANKS": "You're welcome. Is there anything else I can help with?",
    "GOODBYE": "Goodbye, and thanks for getting in touch.",
}
CLARIFY_FALLBACK = "Could you tell me a little more about what you need help with?"
HANDOVER = (
    "I can pass this conversation to our support team. Confirm below and a ticket will be "
    "created for you, so someone from the team can reply."
)


@dataclass(frozen=True)
class Call:
    """One model call, for the usage log. EMBED_QUERY is logged before the agent starts."""

    operation: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass
class AgentTools:
    """What the agent may use. The caller decides what each one can see."""

    # A query vector in; the closest sections this person may see, best first.
    search: Callable[[list[float]], list[RetrievedSection]]
    # A ticket number (or None for their recent tickets) in; a reply about the
    # asker's own tickets out. None for staff.
    ticket_status: Callable[[int | None], str] | None = None


@dataclass(frozen=True)
class AgentReply:
    outcome: str
    text: str
    grounded: bool
    cited: frozenset[int]
    # The sections the reply is based on, for an ANSWERED, UNVERIFIED, or NOT_FOUND reply.
    sections: list[RetrievedSection]
    # The answer model, when one was used.
    model: str | None
    # How the reply was reached. No text from the person or the documents.
    steps: dict[str, Any]


class AgentState(TypedDict, total=False):
    intent: str
    query: str
    clarify: str
    chat_kind: str
    ticket_number: int | None
    sections: list[RetrievedSection]
    searches: list[dict[str, Any]]
    rewritten: bool
    draft: str
    cited: frozenset[int]
    answer_model: str
    outcome: str
    text: str
    verified: bool | None


_TICKET_NUMBER = re.compile(r"#?\s*(\d{1,9})")


def _ticket_number(value: Any) -> int | None:
    """A ticket number from the model: 12, "12", or "#12". Anything else is no number."""
    if isinstance(value, str):
        match = _TICKET_NUMBER.fullmatch(value.strip())
        value = int(match.group(1)) if match else None
    if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 10**9:
        return value
    return None


def _prompt_sources(sections: Sequence[RetrievedSection]) -> list[PromptSource]:
    return [PromptSource(s.document_title, describe_location(s.metadata), s.content) for s in sections]


def run_agent(
    gemini: GeminiClient,
    tools: AgentTools,
    *,
    audience: Audience,
    message: str,
    history: Sequence[Turn] = (),
    calls: list[Call],
    clock: Callable[[], float] = time.monotonic,
) -> AgentReply:
    """Reply to one message. Gemini errors propagate (AIUnavailable, AIRejected)."""
    started = clock()
    customer = audience == "CUSTOMER"

    def generate(operation: str, system: str, prompt: str, *, fast: bool, json_output: bool) -> Generation:
        if clock() - started > TIME_BUDGET_SECONDS - MIN_CALL_SECONDS:
            raise AIUnavailable("The assistant took too long to reply. Try again in a moment.")
        model = gemini.fast_model if fast else gemini.chat_model
        generation = gemini.generate(system, prompt, model=model, json_output=json_output)
        calls.append(Call(operation, generation.model, generation.input_tokens, generation.output_tokens))
        return generation

    # -- nodes -------------------------------------------------------------

    def understand(state: AgentState) -> AgentState:
        generation = generate(
            "UNDERSTAND", understand_system(audience), understand_prompt(message, history), fast=True, json_output=True,
        )
        result = parse_json(generation.text) or {}
        intent = result.get("intent")
        if intent not in INTENTS or (intent in CUSTOMER_ONLY_INTENTS and not customer):
            intent = "QUESTION"
        if intent == "TICKET_STATUS" and tools.ticket_status is None:
            intent = "QUESTION"
        query = result.get("search_query")
        query = query.strip()[:MAX_QUERY_CHARS] if isinstance(query, str) and query.strip() else message
        clarify = result.get("clarifying_question")
        clarify = clarify.strip() if isinstance(clarify, str) else ""
        number = _ticket_number(result.get("ticket_number"))
        update: AgentState = {
            "intent": intent, "query": query, "ticket_number": number, "searches": [], "rewritten": False,
            "sections": [], "verified": None,
        }
        if intent == "CHAT":
            update.update(outcome="CHAT", text=CHAT_REPLIES.get(result.get("chat_kind"), CHAT_REPLIES["GREETING"]))
        elif intent == "UNCLEAR":
            # Shown as is, so kept short and only when it really is a question.
            usable = 0 < len(clarify) <= MAX_CLARIFY_CHARS and clarify.endswith("?")
            update.update(outcome="CLARIFY", text=clarify if usable else CLARIFY_FALLBACK)
        elif intent == "WANTS_HUMAN":
            update.update(outcome="HANDOVER", text=HANDOVER)
        return update

    def ticket(state: AgentState) -> AgentState:
        return {"outcome": "TICKET_STATUS", "text": tools.ticket_status(state.get("ticket_number"))}

    def search(state: AgentState) -> AgentState:
        retry = state["rewritten"]
        vector = gemini.embed_query(state["query"])
        if retry:
            calls.append(Call("EMBED_REWRITE", gemini.embedding_model, None, None))
        sections = tools.search(vector)
        searches = [*state["searches"], {"found": len(sections), "best": round(sections[0].similarity, 4) if sections else None}]
        # A retry that finds nothing keeps the first search's sections to show.
        return {"sections": sections or state["sections"], "searches": searches}

    def answer(state: AgentState) -> AgentState:
        sections = state["sections"]
        generation = generate(
            "GENERATE_ANSWER", answer_system_prompt(audience),
            build_prompt(message, _prompt_sources(sections), history), fast=False, json_output=False,
        )
        raw = generation.text.strip()
        if not raw or raw.strip(".") == NOT_IN_SOURCES:
            return {"draft": "", "answer_model": generation.model}
        text, cited = clean_citations(raw.replace(NOT_IN_SOURCES, "").strip(), len(sections))
        return {"draft": text, "cited": frozenset(cited), "answer_model": generation.model}

    def rewrite(state: AgentState) -> AgentState:
        generation = generate("REWRITE", REWRITE_SYSTEM, rewrite_prompt(state["query"]), fast=True, json_output=True)
        result = parse_json(generation.text) or {}
        query = result.get("search_query")
        query = query.strip()[:MAX_QUERY_CHARS] if isinstance(query, str) else ""
        if not query or query.casefold() == state["query"].casefold():
            # Nothing new to search for.
            return {"rewritten": True, "outcome": "NOT_FOUND", "text": NOT_FOUND[audience]}
        return {"rewritten": True, "query": query}

    def verify(state: AgentState) -> AgentState:
        generation = generate(
            "VERIFY", VERIFY_SYSTEM, verify_prompt(_prompt_sources(state["sections"]), state["draft"]),
            fast=True, json_output=True,
        )
        result = parse_json(generation.text)
        # Only an explicit yes counts: an unreadable check is treated as a failed one.
        supported = bool(result) and result.get("supported") is True
        if not supported:
            logger.info("Assistant answer not shown: the check found it unsupported or could not read the check")
            return {"verified": False, "outcome": "UNVERIFIED", "text": UNVERIFIED[audience]}
        return {"verified": True, "outcome": "ANSWERED", "text": state["draft"]}

    def not_found(state: AgentState) -> AgentState:
        return {"outcome": "NOT_FOUND", "text": NOT_FOUND[audience]}

    # -- routes ------------------------------------------------------------

    def after_understand(state: AgentState) -> str:
        if state["intent"] == "QUESTION":
            return "search"
        if state["intent"] == "TICKET_STATUS":
            return "ticket"
        return END

    def after_search(state: AgentState) -> str:
        if state["searches"][-1]["found"]:
            return "answer"
        return "not_found" if state["rewritten"] else "rewrite"

    def after_answer(state: AgentState) -> str:
        if state["draft"]:
            return "verify"
        return "not_found" if state["rewritten"] else "rewrite"

    def after_rewrite(state: AgentState) -> str:
        return END if state.get("outcome") else "search"

    graph = StateGraph(AgentState)
    for name, node in (
        ("understand", understand), ("ticket", ticket), ("search", search), ("answer", answer),
        ("rewrite", rewrite), ("verify", verify), ("not_found", not_found),
    ):
        graph.add_node(name, node)
    graph.add_edge(START, "understand")
    graph.add_conditional_edges("understand", after_understand, ["search", "ticket", END])
    graph.add_conditional_edges("search", after_search, ["answer", "rewrite", "not_found"])
    graph.add_conditional_edges("answer", after_answer, ["verify", "rewrite", "not_found"])
    graph.add_conditional_edges("rewrite", after_rewrite, ["search", END])
    for name in ("ticket", "verify", "not_found"):
        graph.add_edge(name, END)

    state: AgentState = graph.compile().invoke({})
    outcome = state["outcome"]
    sections = state.get("sections", []) if outcome in ("ANSWERED", "UNVERIFIED", "NOT_FOUND") else []
    cited = state.get("cited", frozenset()) if outcome == "ANSWERED" else frozenset()
    steps = {
        "audience": audience,
        "intent": state["intent"],
        "searches": state.get("searches", []),
        "rewritten": state.get("rewritten", False),
        "verified": state.get("verified"),
        # Generation calls only; searches (embeddings) are not counted.
        "model_calls": sum(1 for c in calls if not c.operation.startswith("EMBED_")),
        "ms": round((clock() - started) * 1000),
    }
    return AgentReply(
        outcome=outcome,
        text=state["text"],
        grounded=outcome == "ANSWERED" and bool(cited),
        cited=cited,
        sections=sections,
        model=state.get("answer_model"),
        steps=steps,
    )
