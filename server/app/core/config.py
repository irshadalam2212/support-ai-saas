from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# server/.env, wherever the API or Alembic is started from.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    app_name: str = "SupportAI API"
    environment: str = "development"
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
