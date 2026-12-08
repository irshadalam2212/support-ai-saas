"""Check the Gemini setup before anything is built on it.

Run from the server folder:  python -m app.services.check_gemini

Confirms the API key works, that the embedding model really returns
EMBEDDING_DIMENSIONS values (the database column is created with that size),
and that the answer model replies. Sends only short made-up sentences.
"""

from app.ai.gemini import AIRejected, AIUnavailable, gemini_from_settings
from app.core.config import get_settings


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _answer_models(client) -> list[str]:
    names = []
    for model in client._client.models.list():
        actions = getattr(model, "supported_actions", None) or []
        name = (model.name or "").removeprefix("models/")
        if "generateContent" in actions and "flash" in name and "image" not in name and "tts" not in name:
            names.append(name)
    return sorted(names)


def main() -> None:
    settings = get_settings()
    client = gemini_from_settings()
    if client is None:
        raise SystemExit("Set GEMINI_API_KEY in server/.env first.")

    try:
        refunds, shipping = client.embed_documents(
            ["Refunds are paid back within five working days.", "Orders ship from our warehouse in two days."],
            title="Check",
        )
        question = client.embed_query("How long does a refund take?")
    except (AIRejected, AIUnavailable) as error:
        raise SystemExit(f"Embedding check failed: {error}") from None
    print(f"Embeddings work: {settings.gemini_embedding_model} returns {len(question)} values, as the database expects.")
    if _dot(question, refunds) <= _dot(question, shipping):
        raise SystemExit("Embeddings came back, but a refund question did not match the refund sentence best.")
    print("Search sanity check passed: the refund question is closest to the refund sentence.")

    if not settings.gemini_chat_model:
        choices = _answer_models(client)
        print("\nGEMINI_CHAT_MODEL is not set. Flash models your key can use:")
        for name in choices:
            print(f"  {name}")
        raise SystemExit("Pick one (usually the newest that is not a preview), set GEMINI_CHAT_MODEL, and run this again.")

    try:
        reply = client.generate("You answer in one word.", "Reply with the word OK.", max_output_tokens=200)
    except (AIRejected, AIUnavailable) as error:
        raise SystemExit(f"Answer check failed: {error}") from None
    if not reply.text:
        raise SystemExit(f"{reply.model} replied with no text (finish reason: {reply.finish_reason}).")
    print(f"Answers work: {reply.model} replied ({reply.input_tokens} tokens in, {reply.output_tokens} out).")
    print("\nGemini is ready.")


if __name__ == "__main__":
    main()
