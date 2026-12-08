"""A stand-in for GeminiClient: no network, predictable answers.

Embeddings are built from the words in the text (each word adds to a few fixed
positions), so texts that share words really are close, and search tests mean
something without calling Google.
"""

import hashlib
import math
import re

from app.ai.gemini import Generation
from app.models.knowledge import EMBEDDING_DIMENSIONS

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "is", "are", "of", "to", "in", "and", "or", "how", "what", "do", "does", "for", "on", "we", "our", "you", "your", "it", "be", "can", "i", "my"}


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


class FakeGemini:
    def __init__(self, embedding_model="gemini-embedding-001", chat_model="fake-flash", dimensions=EMBEDDING_DIMENSIONS):
        self.embedding_model = embedding_model
        self.chat_model = chat_model
        self.dimensions = dimensions
        self.document_calls: list[tuple[list[str], str]] = []
        self.query_calls: list[str] = []
        self.generate_calls: list[tuple[str, str]] = []
        self.error: Exception | None = None
        self.answer = "Refunds take five working days [1]."
        self.answer_tokens = (250, 12)

    def embed_documents(self, texts, title):
        self.document_calls.append((list(texts), title))
        if self.error:
            raise self.error
        return [word_vector(text, self.dimensions) for text in texts]

    def embed_query(self, text):
        self.query_calls.append(text)
        if self.error:
            raise self.error
        return word_vector(text, self.dimensions)

    def generate(self, system, prompt, *, max_output_tokens=1024):
        self.generate_calls.append((system, prompt))
        if self.error:
            raise self.error
        return Generation(
            text=self.answer, model=self.chat_model, input_tokens=self.answer_tokens[0],
            output_tokens=self.answer_tokens[1], finish_reason="STOP",
        )
