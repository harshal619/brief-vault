from functools import lru_cache
from urllib.parse import urlsplit

from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-insecure-secret-replace-in-every-real-environment"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # The application connects as lawit_app, which owns no tables. Connecting
    # as the owner would silently bypass every RLS policy — see CLAUDE.md.
    database_url: str = "postgresql+psycopg://lawit_app@127.0.0.1:5433/lawit"

    # Migrations run as the owner. Kept separate so the app credential can
    # never be used to alter schema, and the owner is never used to serve.
    migration_database_url: str = "postgresql+psycopg://postgres@127.0.0.1:5433/lawit"

    # HS256 needs >= 32 bytes (RFC 7518 3.2). This default exists so tests
    # and local dev run without setup; `validate()` refuses to let it reach
    # production.
    jwt_secret: str = DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 12 * 60

    # Every DATE in this product is an Indian local date. See architecture doc.
    db_timezone: str = "Asia/Kolkata"

    debug: bool = False

    # Bounds the body before it reaches a parser.
    max_request_bytes: int = 2 * 1024 * 1024
    # Upload routes get their own, much larger ceiling — the cost model
    # assumes ~20MB average files, so 2MB would reject nearly everything.
    max_upload_bytes: int = 100 * 1024 * 1024

    # Explicit origins for the frontend. Vite's dev server by default.
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # Password policy. NIST SP 800-63B favours length over composition
    # rules, so there are no "must contain a symbol" requirements here.
    # The ceiling is bcrypt's, not a choice.
    password_min_length: int = 10

    # eCourts aggregator. No vendor chosen yet (gap 36) — with these unset
    # the fixture provider is used, so dev and tests never make a paid call.
    aggregator_base_url: str = ""
    aggregator_api_key: str = ""
    # Hard timeout: this call sits inside a user request, so a hanging
    # aggregator must become a fast error, not a held worker thread.
    aggregator_timeout_seconds: float = 8.0

    # Storage. With no bucket configured we fall back to the local backend,
    # which is what dev and tests use.
    s3_bucket: str = ""
    aws_region: str = "ap-south-1"
    local_storage_root: str = ".storage"
    presigned_url_ttl_seconds: int = 300

    def validate_for_production(self) -> None:
        """Refuse to serve real traffic with development defaults.

        Called at app startup. A forgotten JWT secret is the kind of thing
        that reaches production precisely because nothing complains.
        """
        if self.debug:
            return
        problems = []
        if self.jwt_secret == DEV_JWT_SECRET:
            problems.append("JWT_SECRET is still the development default")
        if len(self.jwt_secret.encode()) < 32:
            problems.append("JWT_SECRET must be at least 32 bytes for HS256")
        # Parse the username rather than substring-matching the URL: a
        # substring check passes for `postgresql://postgres@host/lawit_app_db`,
        # which is exactly the mistake this guard exists to catch.
        # Connecting as the owner bypasses every RLS policy, silently.
        username = urlsplit(self.database_url).username
        if username != "lawit_app":
            problems.append(
                f"DATABASE_URL must connect as lawit_app, not {username!r} "
                "— the table owner bypasses RLS silently"
            )
        if problems:
            raise RuntimeError("Unsafe configuration: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
