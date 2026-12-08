"""The Gemini wrapper, tested with a fake SDK client: no requests leave the machine."""

import math
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from google.genai import errors

from app.ai import gemini as gemini_module
from app.ai.gemini import AIRejected, AIUnavailable, GeminiClient, get_gemini, normalize
from app.core.config import Settings


class FakeModels:
    def __init__(self, dimensions=4):
        self.dimensions = dimensions
        self.embed_calls = []
        self.generate_calls = []
        self.error = None
        self.reply = SimpleNamespace(
            text=" Refunds take five days [1]. ",
            usage_metadata=SimpleNamespace(prompt_token_count=120, candidates_token_count=9),
            candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
        )

    def embed_content(self, *, model, contents, config):
        self.embed_calls.append((model, list(contents), config))
        if self.error:
            raise self.error
        return SimpleNamespace(embeddings=[
            SimpleNamespace(values=[3.0, 4.0] + [0.0] * (self.dimensions - 2)) for _ in contents
        ])

    def generate_content(self, *, model, contents, config):
        self.generate_calls.append((model, contents, config))
        if self.error:
            raise self.error
        return self.reply


@pytest.fixture
def fake():
    return FakeModels()


@pytest.fixture
def client(fake):
    return GeminiClient("key", "gemini-embedding-001", 4, "flash-model", client=SimpleNamespace(models=fake))


def _api_error(code):
    return errors.APIError(code, {"error": {"code": code, "message": "secret request details", "status": "X"}})


def test_vectors_are_normalized_to_unit_length(client):
    vector = client.embed_query("How long do refunds take?")
    assert vector == [0.6, 0.8, 0.0, 0.0]
    assert math.isclose(sum(v * v for v in vector), 1.0)


def test_documents_and_questions_use_their_own_task_types_and_the_agreed_size(client, fake):
    client.embed_documents(["a", "b"], title="Refund policy")
    client.embed_query("q")
    (_, texts, doc_config), (_, _, query_config) = fake.embed_calls
    assert texts == ["a", "b"]
    assert (doc_config.task_type, doc_config.title, doc_config.output_dimensionality) == ("RETRIEVAL_DOCUMENT", "Refund policy", 4)
    assert (query_config.task_type, query_config.title) == ("RETRIEVAL_QUERY", None)


def test_sections_are_sent_in_batches_of_100(client, fake):
    vectors = client.embed_documents([f"section {n}" for n in range(250)], title="Guide")
    assert [len(texts) for _, texts, _ in fake.embed_calls] == [100, 100, 50]
    assert len(vectors) == 250


def test_a_wrong_vector_size_is_refused_before_it_reaches_the_database(fake):
    client = GeminiClient("key", "m", 768, None, client=SimpleNamespace(models=fake))
    with pytest.raises(AIRejected, match="returned 4 values, but the database expects 768"):
        client.embed_query("q")


def test_a_missing_embedding_is_treated_as_temporary(client, fake):
    fake.embed_content = lambda **kwargs: SimpleNamespace(embeddings=[])
    with pytest.raises(AIUnavailable):
        client.embed_query("q")


def test_an_all_zero_vector_is_refused():
    with pytest.raises(AIRejected):
        normalize([0.0, 0.0])


@pytest.mark.parametrize(
    ("code", "kind", "message"),
    [
        (429, AIUnavailable, "busy"),
        (500, AIUnavailable, "busy"),
        (503, AIUnavailable, "busy"),
        (401, AIRejected, "Check the Gemini API key"),
        (403, AIRejected, "Check the Gemini API key"),
        (404, AIRejected, "model was not found"),
        (400, AIRejected, "could not handle"),
    ],
)
def test_gemini_errors_become_safe_messages(client, fake, code, kind, message):
    fake.error = _api_error(code)
    for call in (lambda: client.embed_query("q"), lambda: client.generate("s", "p")):
        with pytest.raises(kind) as raised:
            call()
        assert message in str(raised.value) and "secret" not in str(raised.value)


def test_network_failures_are_temporary(client, fake):
    fake.error = httpx.ConnectTimeout("timed out")
    with pytest.raises(AIUnavailable, match="could not be reached"):
        client.embed_query("q")


def test_answers_carry_text_and_token_counts(client, fake):
    answer = client.generate("Answer from the sources.", "Question and sources", max_output_tokens=500)
    assert (answer.text, answer.model, answer.input_tokens, answer.output_tokens, answer.finish_reason) == (
        "Refunds take five days [1].", "flash-model", 120, 9, "STOP"
    )
    model, contents, config = fake.generate_calls[0]
    assert (model, contents) == ("flash-model", "Question and sources")
    assert (config.system_instruction, config.temperature, config.max_output_tokens) == ("Answer from the sources.", 0.2, 500)


def test_answering_needs_a_configured_model(fake):
    client = GeminiClient("key", "m", 4, None, client=SimpleNamespace(models=fake))
    with pytest.raises(AIRejected, match="GEMINI_CHAT_MODEL"):
        client.generate("s", "p")
    assert fake.generate_calls == []


def test_endpoints_refuse_cleanly_without_a_key(monkeypatch):
    monkeypatch.setattr(gemini_module, "get_settings", lambda: Settings(_env_file=None))
    with pytest.raises(HTTPException) as error:
        get_gemini()
    assert error.value.status_code == 503


def test_the_key_is_hidden_when_settings_are_printed():
    settings = Settings(_env_file=None, gemini_api_key="AIza-secret")
    assert "AIza-secret" not in repr(settings) and "AIza-secret" not in str(settings.model_dump())


def test_the_real_client_never_retries_on_its_own():
    client = GeminiClient("key", "m", 4, None)
    options = client._client._api_client._http_options
    assert options.retry_options.attempts == 1 and options.timeout == gemini_module.TIMEOUT_MS
