from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# server/.env, wherever the API or Alembic is started from.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    app_name: str = "SupportAI API"
    environment: str = "development"
    # The interactive API pages (/docs, /redoc, /openapi.json). Turn off on a public server.
    enable_docs: bool = True
    api_v1_prefix: str = "/api/v1"
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: list[str] = ["http://localhost:5173"]
    database_url: str | None = None
    # Used by Alembic only. Needed once database_url is a restricted login.
    migration_database_url: str | None = None
    supabase_url: str | None = None
    supabase_publishable_key: str | None = None
    # Server-only key for private Storage. Never sent to the browser or used to check logins.
    supabase_secret_key: SecretStr | None = None
    supabase_storage_bucket: str = "knowledge-sources"
    # Celery's queue for background document processing (Upstash gives a rediss:// URL).
    redis_url: SecretStr | None = None
    # Gemini, for embeddings and answers. The vector size is fixed by the database
    # column; changing model or size needs a migration and re-embedding.
    gemini_api_key: SecretStr | None = None
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 768
    gemini_chat_model: str | None = None
    rag_top_k: int = 6
    rag_min_similarity: float = 0.5
    ai_daily_question_limit: int = 500
    # Questions one customer can ask in any 24 hours (on top of the workspace limit).
    ai_customer_daily_limit: int = 50
    # Questions all customers of a workspace can ask together in any 24 hours. Kept
    # apart from ai_daily_question_limit, so customers cannot use up the team's questions.
    ai_customer_workspace_daily_limit: int = 500
    # Ticket summaries, suggested replies and classification, per workspace in any 24 hours.
    ai_tools_daily_limit: int = 200
    # Optional cheaper model for the agent's short steps (understanding, checking).
    gemini_fast_model: str | None = None
    frontend_base_url: str = "http://localhost:5173"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_secure: bool = False
    smtp_starttls: bool = True
    email_from: str | None = None

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )


# Settings a production server cannot work without. Checked at startup so a missing
# secret stops the deployment instead of failing on the first request that needs it.
PRODUCTION_REQUIRED = (
    "database_url",
    "supabase_url",
    "supabase_publishable_key",
    "supabase_secret_key",
    "redis_url",
    "gemini_api_key",
    "gemini_chat_model",
)


def production_problems(settings: Settings) -> list[str]:
    """What is wrong with the settings of a production server; empty when nothing is."""
    if settings.environment.lower() != "production":
        return []
    problems = [f"{name.upper()} is not set" for name in PRODUCTION_REQUIRED if not getattr(settings, name)]
    if not settings.cors_origins:
        problems.append("CORS_ORIGINS is empty")
    elif any(_is_local(origin) for origin in settings.cors_origins):
        problems.append("CORS_ORIGINS still contains a localhost address")
    elif any(not origin.startswith("https://") for origin in settings.cors_origins):
        problems.append("CORS_ORIGINS must use https://")
    if _is_local(settings.frontend_base_url) or not settings.frontend_base_url.startswith("https://"):
        problems.append("FRONTEND_BASE_URL must be the public https:// address of the website")
    return problems


def _is_local(url: str) -> bool:
    return any(host in url for host in ("localhost", "127.0.0.1", "0.0.0.0"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
