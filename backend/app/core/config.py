"""Application configuration loaded from environment variables / .env file."""

from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import SecretStr, computed_field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "Multi-Vendor Marketplace API"
    ENVIRONMENT: str = "development"
    DEBUG: bool = False

    # PostgreSQL
    POSTGRES_USER: str = "marketplace"
    POSTGRES_PASSWORD: str = "marketplace"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "marketplace_db"

    # SQLAlchemy engine
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10

    # Auth: JWT access tokens (required secret, no default; generate with
    # python -c "import secrets; print(secrets.token_urlsafe(64))")
    JWT_SECRET_KEY: SecretStr
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    # Opaque refresh tokens and one-time email tokens
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    EMAIL_VERIFICATION_EXPIRE_HOURS: int = 24
    PASSWORD_RESET_EXPIRE_MINUTES: int = 30

    # Refresh-token cookie: Secure must be true in production (HTTPS only)
    COOKIE_SECURE: bool = False
    # Browser origins allowed to call the API with credentials (comma-separated)
    CORS_ORIGINS: str = "http://localhost:3000"

    # Email (Resend). Empty API key = sending is skipped and a warning is logged.
    RESEND_API_KEY: SecretStr = SecretStr("")
    RESEND_FROM_EMAIL: str = ""
    FRONTEND_BASE_URL: str = "http://localhost:3000"

    # Per-IP rate limits on auth endpoints (in-memory; one process only)
    RATE_LIMIT_ENABLED: bool = True

    # Business time zone: timestamps are stored in UTC, but "today" in the admin
    # statistics means today here. Any IANA name, e.g. Asia/Kolkata or Europe/London.
    APP_TIMEZONE: str = "Asia/Kolkata"

    @field_validator("APP_TIMEZONE")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        ZoneInfo(value)  # raises at startup for a misspelt zone, not on first request
        return value

    @property
    def app_timezone(self) -> ZoneInfo:
        return ZoneInfo(self.APP_TIMEZONE)

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def DATABASE_URL(self) -> str:
        """Async SQLAlchemy URL (asyncpg driver); special characters are escaped."""
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
        ).render_as_string(hide_password=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
