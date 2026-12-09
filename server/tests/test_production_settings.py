from app.core.config import Settings, production_problems

GOOD = dict(
    environment="production",
    database_url="postgresql://u:p@db/x",
    supabase_url="https://x.supabase.co",
    supabase_publishable_key="pk",
    supabase_secret_key="sk",
    redis_url="redis://redis:6379/0",
    gemini_api_key="g",
    gemini_chat_model="gemini-2.5-flash",
    cors_origins=["https://app.example.com"],
    frontend_base_url="https://app.example.com",
)


def settings(**changes) -> Settings:
    return Settings(_env_file=None, **{**GOOD, **changes})


def test_a_complete_production_setup_has_no_problems() -> None:
    assert production_problems(settings()) == []


def test_development_is_never_checked() -> None:
    assert production_problems(Settings(_env_file=None)) == []


def test_each_missing_secret_is_named() -> None:
    problems = production_problems(settings(database_url=None, gemini_api_key=None, redis_url=None))
    assert problems == [
        "DATABASE_URL is not set",
        "REDIS_URL is not set",
        "GEMINI_API_KEY is not set",
    ]


def test_localhost_or_plain_http_addresses_are_refused() -> None:
    assert "CORS_ORIGINS still contains a localhost address" in production_problems(
        settings(cors_origins=["http://localhost:5173"])
    )
    assert "CORS_ORIGINS must use https://" in production_problems(
        settings(cors_origins=["http://app.example.com"])
    )
    assert production_problems(settings(frontend_base_url="http://localhost:5173"))
