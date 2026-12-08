"""The only place that talks to Gemini.

Embeddings and answers go through GeminiClient, so the rest of the code (and its
tests, which use a fake) never depends on the SDK. Errors are sorted into two
kinds with messages that are safe to show: AIUnavailable for temporary problems
worth retrying, AIRejected for problems retrying will not fix.
"""

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from fastapi import HTTPException, status
from google import genai
from google.genai import errors, types

from app.core.config import get_settings

logger = logging.getLogger(__name__)

EMBED_BATCH_SIZE = 100
TIMEOUT_MS = 30_000


class AIUnavailable(Exception):
    """Temporary: rate limits, Google-side errors, timeouts. Retrying may help."""


class AIRejected(Exception):
    """Permanent: a bad key, an unknown model, a refused request. Retrying will not help."""


@dataclass(frozen=True)
class Generation:
    text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    finish_reason: str | None


def normalize(values: Sequence[float]) -> list[float]:
    """Unit length, so cosine similarity is meaningful for shortened embeddings."""
    length = math.sqrt(sum(v * v for v in values))
    if length == 0:
        raise AIRejected("The AI service returned an empty embedding.")
    return [v / length for v in values]


def _translate(error: Exception, action: str) -> Exception:
    if isinstance(error, errors.APIError):
        code = error.code
        # Logs the status only: error bodies can echo the request.
        logger.warning("Gemini %s failed with HTTP %s", action, code)
        if code in (408, 429) or code >= 500:
            return AIUnavailable("The AI service is busy right now. Try again in a moment.")
        if code in (401, 403):
            return AIRejected("The AI service rejected the request. Check the Gemini API key and quota.")
        if code == 404:
            return AIRejected("The configured Gemini model was not found. Check the model names in server/.env.")
        return AIRejected("The AI service could not handle this request.")
    logger.warning("Gemini %s failed: %s", action, type(error).__name__)
    return AIUnavailable("The AI service could not be reached. Try again in a moment.")


class GeminiClient:
    def __init__(
        self,
        api_key: str,
        embedding_model: str,
        dimensions: int,
        chat_model: str | None,
        client: genai.Client | None = None,
        fast_model: str | None = None,
    ):
        self.embedding_model = embedding_model
        self.dimensions = dimensions
        self.chat_model = chat_model
        # For the agent's short steps (understanding and checking); the answer model when not set.
        self.fast_model = fast_model or chat_model
        self._client = client or genai.Client(
            api_key=api_key,
            # Retries are ours: the worker waits between tries, and questions fail fast.
            http_options=types.HttpOptions(timeout=TIMEOUT_MS, retry_options=types.HttpRetryOptions(attempts=1)),
        )

    def _embed(self, texts: list[str], task_type: str, title: str | None = None) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH_SIZE):
            batch = texts[start:start + EMBED_BATCH_SIZE]
            try:
                response = self._client.models.embed_content(
                    model=self.embedding_model,
                    contents=batch,
                    config=types.EmbedContentConfig(
                        task_type=task_type, title=title, output_dimensionality=self.dimensions
                    ),
                )
            except Exception as error:
                raise _translate(error, "embedding") from None
            embeddings = response.embeddings or []
            if len(embeddings) != len(batch):
                raise AIUnavailable("The AI service returned an incomplete answer. Try again in a moment.")
            for embedding in embeddings:
                values = embedding.values or []
                if len(values) != self.dimensions:
                    raise AIRejected(
                        f"The embedding model returned {len(values)} values, but the database expects "
                        f"{self.dimensions}. Check EMBEDDING_DIMENSIONS."
                    )
                vectors.append(normalize(values))
        return vectors

    def embed_documents(self, texts: list[str], title: str) -> list[list[float]]:
        """One document's sections. The title gives the model context for each section."""
        return self._embed(texts, "RETRIEVAL_DOCUMENT", title=title or None)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "RETRIEVAL_QUERY")[0]

    def generate(
        self, system: str, prompt: str, *, max_output_tokens: int = 1024, model: str | None = None,
        json_output: bool = False,
    ) -> Generation:
        """One reply. `model` defaults to the answer model; `json_output` asks for a JSON object."""
        model = model or self.chat_model
        if not model:
            raise AIRejected("No answer model is configured. Set GEMINI_CHAT_MODEL in server/.env.")
        try:
            response = self._client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    temperature=0.0 if json_output else 0.2,
                    max_output_tokens=max_output_tokens,
                    response_mime_type="application/json" if json_output else None,
                ),
            )
        except Exception as error:
            raise _translate(error, "answer") from None
        usage = response.usage_metadata
        candidate = (response.candidates or [None])[0]
        return Generation(
            text=(response.text or "").strip(),
            model=model,
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
            finish_reason=str(candidate.finish_reason.name) if candidate and candidate.finish_reason else None,
        )


@lru_cache
def _client(
    api_key: str, embedding_model: str, dimensions: int, chat_model: str | None, fast_model: str | None,
) -> GeminiClient:
    return GeminiClient(api_key, embedding_model, dimensions, chat_model, fast_model=fast_model)


def gemini_from_settings() -> GeminiClient | None:
    settings = get_settings()
    if settings.gemini_api_key is None:
        return None
    return _client(
        settings.gemini_api_key.get_secret_value(),
        settings.gemini_embedding_model,
        settings.embedding_dimensions,
        settings.gemini_chat_model,
        settings.gemini_fast_model,
    )


def get_gemini() -> GeminiClient:
    """FastAPI dependency. Endpoints that need Gemini refuse cleanly when it isn't set up."""
    client = gemini_from_settings()
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The AI assistant is not configured on the server.",
        )
    return client
