"""Application settings loaded from environment variables and local `.env` files."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime configuration for the Talent Market Scout Agent."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Adzuna Job Search API configuration
    adzuna_app_id: SecretStr | None = Field(default=None, alias="ADZUNA_APP_ID")
    adzuna_app_key: SecretStr | None = Field(default=None, alias="ADZUNA_APP_KEY")
    adzuna_country: str = Field(default="in", alias="ADZUNA_COUNTRY")
    adzuna_results_per_page: int = Field(
        default=50, ge=1, le=50, alias="ADZUNA_RESULTS_PER_PAGE"
    )
    adzuna_max_pages: int = Field(default=5, ge=1, le=20, alias="ADZUNA_MAX_PAGES")
    adzuna_timeout_seconds: float = Field(
        default=20.0, gt=0.0, le=120.0, alias="ADZUNA_TIMEOUT_SECONDS"
    )
    adzuna_base_url: str = Field(
        default="https://api.adzuna.com/v1/api/jobs",
        alias="ADZUNA_BASE_URL",
    )
    adzuna_max_retries: int = Field(default=2, ge=0, le=5, alias="ADZUNA_MAX_RETRIES")
    adzuna_retry_backoff_seconds: float = Field(
        default=0.5, ge=0.0, le=10.0, alias="ADZUNA_RETRY_BACKOFF_SECONDS"
    )

    # LLM & LangChain tool-calling configuration (Groq default; Gemini & OpenAI optional)
    llm_provider: Literal["groq", "google", "gemini", "openai"] = Field(
        default="groq", alias="LLM_PROVIDER"
    )
    groq_model: str = Field(default="openai/gpt-oss-120b", alias="GROQ_MODEL")
    groq_api_key: SecretStr | None = Field(default=None, alias="GROQ_API_KEY")
    groq_base_url: str = Field(
        default="https://api.groq.com/openai/v1", alias="GROQ_BASE_URL"
    )

    google_model: str = Field(default="gemini-2.5-flash", alias="GOOGLE_MODEL")
    google_api_key: SecretStr | None = Field(default=None, alias="GOOGLE_API_KEY")
    gemini_api_key: SecretStr | None = Field(default=None, alias="GEMINI_API_KEY")

    llm_model: str = Field(default="gpt-4o-mini", alias="LLM_MODEL")
    openai_api_key: SecretStr | None = Field(default=None, alias="OPENAI_API_KEY")

    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0, alias="LLM_TEMPERATURE")
    llm_timeout_seconds: float = Field(
        default=30.0, gt=0.0, le=120.0, alias="LLM_TIMEOUT_SECONDS"
    )
    llm_max_tool_rounds: int = Field(default=3, ge=1, le=10, alias="LLM_MAX_TOOL_ROUNDS")
    fetch_execution_mode: Literal["direct_provider", "llm_tool_calling"] = Field(
        default="direct_provider", alias="FETCH_EXECUTION_MODE"
    )

    # Provider selection & general scout defaults
    jobs_api_provider: Literal["adzuna"] = Field(
        default="adzuna", alias="JOBS_API_PROVIDER"
    )
    default_currency: str = Field(default="INR", alias="DEFAULT_CURRENCY")
    target_posting_count: int = Field(default=25, ge=1, alias="TARGET_POSTING_COUNT")
    min_sufficient_postings: int = Field(
        default=25, ge=1, alias="MIN_SUFFICIENT_POSTINGS"
    )
    max_raw_postings: int = Field(default=50, ge=1, le=250, alias="MAX_RAW_POSTINGS")
    max_search_retries: int = Field(default=2, ge=0, le=5, alias="MAX_SEARCH_RETRIES")
    max_search_attempts: int = Field(default=3, ge=1, le=6, alias="MAX_SEARCH_ATTEMPTS")
    max_http_requests: int = Field(default=5, ge=1, le=25, alias="MAX_HTTP_REQUESTS")
    analysis_batch_size: int = Field(
        default=200, ge=1, le=1000, alias="ANALYSIS_BATCH_SIZE"
    )

    # Deployment persistence & public API safety controls
    database_url: SecretStr | None = Field(default=None, alias="DATABASE_URL")
    require_durable_checkpointer: bool = Field(
        default=False, alias="REQUIRE_DURABLE_CHECKPOINTER"
    )
    app_allow_live: bool = Field(default=False, alias="APP_ALLOW_LIVE")
    live_enforce_single_http_request: bool = Field(
        default=False, alias="LIVE_ENFORCE_SINGLE_HTTP_REQUEST"
    )
    public_live_max_results: int = Field(
        default=25, ge=1, le=50, alias="PUBLIC_LIVE_MAX_RESULTS"
    )
    live_rate_limit_max_requests: int = Field(
        default=10, ge=1, le=1000, alias="LIVE_RATE_LIMIT_MAX_REQUESTS"
    )
    live_rate_limit_window_seconds: int = Field(
        default=60, ge=1, le=3600, alias="LIVE_RATE_LIMIT_WINDOW_SECONDS"
    )

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_llm_provider(cls, value: object) -> str:
        cleaned = str(value or "").strip().lower()
        return cleaned if cleaned else "groq"

    @field_validator("adzuna_country")
    @classmethod
    def _normalize_country(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if len(cleaned) != 2 or not cleaned.isalpha():
            raise ValueError("ADZUNA_COUNTRY must be a 2-letter ISO country code.")
        return cleaned

    @field_validator(
        "adzuna_app_id",
        "adzuna_app_key",
        "groq_api_key",
        "openai_api_key",
        "google_api_key",
        "gemini_api_key",
        "database_url",
        mode="before",
    )
    @classmethod
    def _blank_secret_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("default_currency")
    @classmethod
    def _normalize_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha():
            raise ValueError("DEFAULT_CURRENCY must be a 3-letter ISO currency code.")
        return cleaned

    def has_adzuna_credentials(self) -> bool:
        """Return True when both Adzuna app ID and app key are configured."""
        app_id = self.adzuna_app_id.get_secret_value().strip() if self.adzuna_app_id else ""
        app_key = self.adzuna_app_key.get_secret_value().strip() if self.adzuna_app_key else ""
        return bool(app_id and app_key)

    def has_groq_credentials(self) -> bool:
        """Return True when GROQ_API_KEY is configured."""
        key = self.groq_api_key.get_secret_value().strip() if self.groq_api_key else ""
        return bool(key)

    def get_google_api_key(self) -> SecretStr | None:
        """Return GOOGLE_API_KEY if set, otherwise fall back to GEMINI_API_KEY."""
        if self.google_api_key and self.google_api_key.get_secret_value().strip():
            return self.google_api_key
        if self.gemini_api_key and self.gemini_api_key.get_secret_value().strip():
            return self.gemini_api_key
        return None

    def has_google_credentials(self) -> bool:
        """Return True when GOOGLE_API_KEY or GEMINI_API_KEY is configured."""
        return self.get_google_api_key() is not None

    def has_openai_credentials(self) -> bool:
        """Return True when OPENAI_API_KEY is configured."""
        key = self.openai_api_key.get_secret_value().strip() if self.openai_api_key else ""
        return bool(key)

    def has_database_url(self) -> bool:
        """Return True when a non-empty DATABASE_URL is configured."""
        url = self.database_url.get_secret_value().strip() if self.database_url else ""
        return bool(url)

    def get_postgres_dsn(self) -> str | None:
        """Return a psycopg-compatible postgresql:// DSN without exposing it in logs."""
        if not self.database_url:
            return None
        raw = self.database_url.get_secret_value().strip()
        if not raw:
            return None
        if raw.startswith("postgres://"):
            return "postgresql://" + raw[len("postgres://") :]
        return raw

    def has_llm_credentials(self) -> bool:
        """Return True when credentials for the configured active LLM provider are present."""
        if self.llm_provider == "groq":
            return self.has_groq_credentials()
        if self.llm_provider in {"google", "gemini"}:
            return self.has_google_credentials()
        if self.llm_provider == "openai":
            return self.has_openai_credentials()
        return False


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    """Load settings explicitly, optionally pointing at a specific env file."""
    return Settings(_env_file=env_file)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance for application use."""
    return Settings()
