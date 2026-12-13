"""Provider-agnostic job search contract and exception hierarchy."""

from abc import ABC, abstractmethod

from pydantic import BaseModel, Field, field_validator

from app.schemas.job import JobPosting


class JobProviderError(Exception):
    """Base exception for all job provider failures."""


class JobProviderConfigError(JobProviderError):
    """Raised when provider credentials or configuration are missing or invalid."""


class JobProviderAuthError(JobProviderError):
    """Raised on authentication/authorization failures (HTTP 401/403). Non-retryable."""


class JobProviderBadRequestError(JobProviderError):
    """Raised on malformed request parameters or unknown endpoint (HTTP 400/404/422)."""


class JobProviderRateLimitError(JobProviderError):
    """Raised when provider rate limits remain exceeded after bounded retries (HTTP 429)."""


class JobProviderTransientError(JobProviderError):
    """Raised when network/timeout/5xx/response errors persist after bounded retries."""


class JobProviderRequestLimitError(JobProviderError):
    """Raised when a per-run outbound HTTP request cap blocks an additional request."""


class JobSearchQuery(BaseModel):
    """Normalized search parameters accepted by every JobProvider implementation."""

    query: str = Field(..., min_length=1, description="Role title or keyword query.")
    location: str | None = Field(default=None, description="City, region, or area string.")
    country: str | None = Field(default=None, description="2-letter ISO country code.")
    days_back: int | None = Field(
        default=None, ge=1, le=365, description="Optional maximum posting age in days."
    )
    page: int = Field(default=1, ge=1, le=20, description="1-based starting page number.")
    results_per_page: int = Field(default=50, ge=1, le=50)
    max_pages: int = Field(default=5, ge=1, le=20)
    max_raw_postings: int | None = Field(
        default=None, ge=1, le=250, description="Optional cumulative raw posting cap for this search."
    )
    full_time_only: bool = Field(default=False)
    permanent_only: bool = Field(default=False)

    @field_validator("query", mode="before")
    @classmethod
    def _clean_query(cls, value: object) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Search query cannot be empty.")
        return text

    @field_validator("location", mode="before")
    @classmethod
    def _clean_location(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text if text else None

    @field_validator("country", mode="before")
    @classmethod
    def _clean_country(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip().lower()
        if not text:
            return None
        if len(text) != 2 or not text.isalpha():
            raise ValueError("country must be a 2-letter ISO code.")
        return text


class JobSearchResult(BaseModel):
    """Standardized search response returned by every JobProvider."""

    provider: str
    query: JobSearchQuery
    total_results: int | None = None
    pages_fetched: int = 0
    postings: list[JobPosting] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class JobProvider(ABC):
    """Abstract base interface for authorized external job-data providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Canonical lowercase name of the provider (e.g. 'adzuna')."""

    @abstractmethod
    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        """Execute a paginated job search and return normalized JobPosting records."""
