from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (or a .env file in development).

    Secrets are never hard-coded: the defaults below are only usable when ENV=development
    and `validate_production` refuses to start otherwise.
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "Fidelia"
    ENV: Literal["development", "test", "production"] = "development"
    LOG_LEVEL: str = "INFO"

    DATABASE_URL: str = "postgresql+psycopg://fidelia:fidelia_dev@localhost:5432/fidelia"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 10
    REDIS_URL: str = "redis://localhost:6379/0"

    # Used for HMAC signing of QR codes, unsubscribe links, etc.
    SECRET_KEY: str = "dev-only-secret-change-me-dev-only-secret-change-me"
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt integration secrets stored in DB.
    ENCRYPTION_KEY: str = "u2vYyL6p0Q0n0vYz2y9WcO6s9H9JmWbQ0bXq3x6n7lE="

    PUBLIC_BASE_URL: str = "http://localhost:5173"  # where the SPA / public pages live
    API_BASE_URL: str = "http://localhost:8000"  # public URL of the API (used by Apple Wallet)
    CORS_ORIGINS: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    SESSION_TTL_HOURS: int = 12
    SESSION_COOKIE_NAME: str = "fid_session"
    CSRF_COOKIE_NAME: str = "fid_csrf"
    COOKIE_SECURE: bool = False
    COOKIE_DOMAIN: str | None = None

    UPLOAD_DIR: str = "./data/uploads"
    MAX_UPLOAD_BYTES: int = 2 * 1024 * 1024

    # Bootstrap superadmin (created by `python -m app.cli create-superadmin` or on seed)
    SUPERADMIN_EMAIL: str | None = None

    # ---- Apple Wallet (platform-wide) ----
    APPLE_PASS_TYPE_ID: str | None = None
    APPLE_TEAM_ID: str | None = None
    APPLE_PASS_CERT_PATH: str | None = None  # PEM certificate
    APPLE_PASS_KEY_PATH: str | None = None  # PEM private key
    APPLE_PASS_KEY_PASSWORD: str | None = None
    APPLE_WWDR_CERT_PATH: str | None = None  # Apple WWDR G4 PEM
    APPLE_APNS_HOST: str = "https://api.push.apple.com"

    # ---- Google Wallet (platform-wide) ----
    GOOGLE_WALLET_ISSUER_ID: str | None = None
    GOOGLE_WALLET_SERVICE_ACCOUNT_FILE: str | None = None

    # ---- Messaging (platform default providers; tenants may override later) ----
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_FROM: str | None = None
    SMTP_STARTTLS: bool = True

    TWILIO_ACCOUNT_SID: str | None = None
    TWILIO_AUTH_TOKEN: str | None = None
    TWILIO_FROM: str | None = None

    WHATSAPP_TOKEN: str | None = None
    WHATSAPP_PHONE_NUMBER_ID: str | None = None
    WHATSAPP_API_VERSION: str = "v21.0"

    # ---- Stripe ----
    STRIPE_SECRET_KEY: str | None = None
    STRIPE_WEBHOOK_SECRET: str | None = None

    # ---- AI ----
    AI_PROVIDER: str = "anthropic"
    AI_API_KEY: str | None = None
    AI_MODEL: str = "claude-opus-5-5"
    AI_EFFORT: str = "medium"  # low | medium | high
    AI_TIMEOUT_SECONDS: float = 90.0
    # Monthly platform-wide AI budget in micro-euros (None = no cap). Per-tenant caps come from plan limits.
    AI_MONTHLY_BUDGET_MICROS: int | None = None

    # ---- Rate limits (requests per window) ----
    RATE_LIMIT_LOGIN: str = "10/300"  # 10 attempts per 5 min per IP+email
    RATE_LIMIT_PUBLIC_REGISTER: str = "20/3600"  # per IP per business

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    def validate_production(self) -> None:
        if self.ENV != "production":
            return
        problems = []
        if "dev-only" in self.SECRET_KEY or len(self.SECRET_KEY) < 32:
            problems.append("SECRET_KEY")
        if self.ENCRYPTION_KEY == Settings.model_fields["ENCRYPTION_KEY"].default:
            problems.append("ENCRYPTION_KEY")
        if not self.COOKIE_SECURE:
            problems.append("COOKIE_SECURE must be true")
        if problems:
            raise RuntimeError(f"Insecure production configuration: {', '.join(problems)}")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
