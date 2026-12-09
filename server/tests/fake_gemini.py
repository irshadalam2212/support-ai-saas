"""A stand-in for GeminiClient: no network, predictable answers.

Embeddings are built from the words in the text (each word adds to a few fixed
positions), so texts that share words really are close, and search tests mean
something without calling Google.

The agent's steps are told apart by their instructions. Unless a test scripts
them, they behave like a model that understands every message as a plain
question (searching for it as written), finds no better wording when asked to
rewrite, and confirms every answer. Answers are `answer` unless `answers` is
scripted.
"""

import hashlib
import json
import math
import re

from app.ai.agent_prompts import REWRITE_SYSTEM, VERIFY_SYSTEM
from app.ai.gemini import Generation
from app.ai.ticket_prompts import CLASSIFY_SYSTEM, REPLY_SYSTEM, SUMMARY_SYSTEM
from app.models.knowledge import EMBEDDING_DIMENSIONS

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "is", "are", "of", "to", "in", "and", "or", "how", "what", "do", "does", "for", "on", "we", "our", "you", "your", "it", "be", "can", "i", "my"}
_QUESTION = re.compile(r"<question>\n(.*)\n</question>\s*$", re.DOTALL)


def word_vector(text: str, dimensions: int = EMBEDDING_DIMENSIONS) -> list[float]:
    values = [0.0] * dimensions
    for word in _WORD.findall(text.lower()):
        if word in _STOP:
            continue
        word = word[:-1] if word.endswith("s") and len(word) > 3 else word
        digest = hashlib.sha256(word.encode()).digest()
        for i in range(3):
            values[int.from_bytes(digest[4 * i:4 * i + 4], "big") % dimensions] += 1.0
    length = math.sqrt(sum(v * v for v in values))
    if length == 0:
        values[0] = 1.0
        return values
    return [v / length for v in values]


def step_of(system: str) -> str:
    """Which agent step a call is: understand, rewrite, verify, or answer."""
    if system.startswith("You sort messages"):
        return "understand"
    if system == REWRITE_SYSTEM:
        return "rewrite"
    if system == VERIFY_SYSTEM:
        return "verify"
    if system == SUMMARY_SYSTEM:
        return "summarize"
    if system == REPLY_SYSTEM:
        return "suggest"
    if system == CLASSIFY_SYSTEM:
        return "classify"
    return "answer"


class FakeGemini:
    def __init__(
        self, embedding_model="gemini-embedding-001", chat_model="fake-flash", dimensions=EMBEDDING_DIMENSIONS,
        fast_model=None,
    ):
        self.embedding_model = embedding_model
        self.chat_model = chat_model
        self.fast_model = fast_model or chat_model
        self.dimensions = dimensions
        self.document_calls: list[tuple[list[str], str]] = []
        self.query_calls: list[str] = []
        # Answer calls only, as (system, prompt).
        self.generate_calls: list[tuple[str, str]] = []
        # Every generate call, as (step, model, prompt).
        self.steps: list[tuple[str, str, str]] = []
        self.error: Exception | None = None
        # Fails only this step ("understand", "answer", "rewrite", "verify", or "embed").
        self.fail_step: str | None = None
        self.answer = "Refunds take five working days [1]."
        self.answer_tokens = (250, 12)
        # Scripted replies per step, used in order; the defaults apply once a list runs out.
        self.answers: list[str] = []
        self.understand: list[dict | str] = []
        self.rewrites: list[dict | str] = []
        self.verdicts: list[dict | str] = []
        # The ticket tools' scripted replies, used the same way.
        self.summaries: list[str] = []
        self.suggestions: list[dict | str] = []
        self.classifications: list[dict | str] = []

    def embed_documents(self, texts, title):
        self.document_calls.append((list(texts), title))
        if self.error:
            raise self.error
        return [word_vector(text, self.dimensions) for text in texts]

    def embed_query(self, text):
        self.query_calls.append(text)
        if self.error and self.fail_step in (None, "embed"):
            raise self.error
        return word_vector(text, self.dimensions)

    def _reply(self, step: str, prompt: str) -> str:
        def scripted(queue: list) -> str | None:
            if not queue:
                return None
            value = queue.pop(0)
            return value if isinstance(value, str) else json.dumps(value)

        if step == "understand":
            match = _QUESTION.search(prompt)
            return scripted(self.understand) or json.dumps(
                {"intent": "QUESTION", "search_query": match.group(1) if match else ""}
            )
        if step == "rewrite":
            match = _QUESTION.search(prompt)
            return scripted(self.rewrites) or json.dumps({"search_query": match.group(1) if match else ""})
        if step == "summarize":
            return scripted(self.summaries) or "The customer asks about a refund. Nothing has been promised yet."
        if step == "suggest":
            return scripted(self.suggestions) or json.dumps(
                {"draft": "Thanks for getting in touch. Refunds take five working days.", "sources_used": [1]}
            )
        if step == "classify":
            return scripted(self.classifications) or json.dumps({"priority": "MEDIUM", "category": "BILLING"})
        if step == "verify":
            return scripted(self.verdicts) or json.dumps({"supported": True, "unsupported_count": 0})
        return scripted(self.answers) or self.answer

    def generate(self, system, prompt, *, max_output_tokens=1024, model=None, json_output=False):
        step = step_of(system)
        model = model or self.chat_model
        self.steps.append((step, model, prompt))
        if step == "answer":
            self.generate_calls.append((system, prompt))
        if self.error and self.fail_step in (None, step):
            raise self.error
        tokens = self.answer_tokens if step == "answer" else (100, 10)
        return Generation(
            text=self._reply(step, prompt), model=model, input_tokens=tokens[0], output_tokens=tokens[1],
            finish_reason="STOP",
        )

    def step_names(self) -> list[str]:
        return [step for step, _model, _prompt in self.steps]
