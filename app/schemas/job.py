"""Normalized Pydantic schema for job postings retrieved from external providers."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator


def _clean_optional_text(value: object) -> str | None:
    """Strip whitespace and normalize empty strings to None."""
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


class JobPosting(BaseModel):
    """Canonical representation of a job posting across authorized providers.

    Rules enforced by this schema:
    - Original provider name (`source`) and provider ID (`source_job_id`) are always retained.
    - Missing salary values stay `None` and are never coerced to `0`.
    - Original salary figures remain in `raw_salary_*` fields for auditability, while
      standardized values live separately in `normalized_salary_*` fields when present.
    - Adzuna-predicted salaries (`salary_is_predicted=True`) keep `salary_is_disclosed=False`.
    """

    source: str = Field(..., min_length=1, description="Provider identifier (e.g. 'adzuna').")
    source_job_id: str = Field(..., min_length=1, description="Unique job ID in the source system.")
    title: str = Field(..., min_length=1, description="Job title.")
    company: str | None = Field(default=None, description="Hiring employer display name.")
    description: str | None = Field(default=None, description="Job description text or snippet.")
    location: str | None = Field(default=None, description="Full location display string.")
    country: str | None = Field(default=None, description="Country name or code.")
    city: str | None = Field(default=None, description="City or locality name.")
    employment_type: str | None = Field(
        default=None, description="Employment/contract classification (e.g. 'full_time / permanent')."
    )

    # Primary & audit salary fields
    salary_min: float | None = Field(default=None, description="Stated minimum salary.")
    salary_max: float | None = Field(default=None, description="Stated maximum salary.")
    salary_currency: str | None = Field(default=None, description="3-letter ISO currency code if known.")
    salary_period: Literal["annual", "monthly", "hourly", "unknown"] | None = Field(
        default=None, description="Pay period of stated salary."
    )
    salary_is_disclosed: bool = Field(
        default=False,
        description="True only when an actual (non-predicted) salary figure is disclosed.",
    )
    salary_is_predicted: bool | None = Field(
        default=None,
        description="Provider indicator showing whether the salary was estimated/predicted.",
    )

    # Audit trail & separate normalized salary slots (populated when conversions are applied)
    raw_salary_min: float | None = Field(default=None, description="Original un-converted minimum salary.")
    raw_salary_max: float | None = Field(default=None, description="Original un-converted maximum salary.")
    raw_salary_currency: str | None = Field(default=None, description="Original salary currency.")
    raw_salary_period: str | None = Field(default=None, description="Original salary period.")
    normalized_salary_min: float | None = Field(
        default=None, description="Normalized annual minimum salary in target currency."
    )
    normalized_salary_max: float | None = Field(
        default=None, description="Normalized annual maximum salary in target currency."
    )
    normalized_salary_currency: str | None = Field(
        default=None, description="Currency of normalized salary fields."
    )
    normalized_salary_period: Literal["annual"] | None = Field(
        default=None, description="Period of normalized salary fields."
    )

    posted_at: datetime | None = Field(default=None, description="UTC timestamp when posted.")
    raw_posted_at: str | None = Field(
        default=None, description="Original unparsed posted_at string for quality auditing."
    )
    job_url: HttpUrl | None = Field(default=None, description="Original job listing URL.")
    raw_job_url: str | None = Field(
        default=None, description="Original raw job URL string retained even if malformed."
    )
    retrieved_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when the record was fetched.",
    )

    @field_validator("source", "source_job_id", "title", mode="before")
    @classmethod
    def _strip_required_text(cls, value: object) -> str:
        if value is None:
            raise ValueError("Field cannot be None.")
        text = str(value).strip()
        if not text:
            raise ValueError("Field cannot be empty.")
        return text

    @field_validator(
        "company",
        "description",
        "location",
        "country",
        "city",
        "employment_type",
        "raw_salary_currency",
        "raw_salary_period",
        "normalized_salary_currency",
        "raw_posted_at",
        "raw_job_url",
        mode="before",
    )
    @classmethod
    def _clean_text_fields(cls, value: object) -> str | None:
        return _clean_optional_text(value)

    @field_validator("salary_currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: object) -> str | None:
        cleaned = _clean_optional_text(value)
        return cleaned.upper() if cleaned else None

    @field_validator(
        "salary_min",
        "salary_max",
        "normalized_salary_min",
        "normalized_salary_max",
        mode="before",
    )
    @classmethod
    def _coerce_positive_salary(cls, value: object) -> float | None:
        """Never treat missing, blank, zero, or negative salary values as 0."""
        if value is None or value == "":
            return None
        numeric = float(value)
        if numeric <= 0:
            return None
        return numeric

    @field_validator("raw_salary_min", "raw_salary_max", mode="before")
    @classmethod
    def _parse_raw_salary(cls, value: object) -> float | None:
        """Preserve exact numeric raw salary values (including <= 0) for quality auditing."""
        if value is None or value == "":
            return None
        return float(value)

    @field_validator("posted_at", "retrieved_at", mode="before")
    @classmethod
    def _parse_utc_datetime(cls, value: object) -> datetime | None:
        if value is None or value == "":
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if isinstance(value, str):
            normalized = value.strip()
            if normalized.endswith("Z"):
                normalized = normalized[:-1] + "+00:00"
            parsed = datetime.fromisoformat(normalized)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        raise ValueError(f"Unsupported datetime value: {value!r}")

    @model_validator(mode="after")
    def _validate_consistency(self) -> "JobPosting":
        if (
            self.salary_min is not None
            and self.salary_max is not None
            and self.salary_min > self.salary_max
        ):
            self.salary_min, self.salary_max = self.salary_max, self.salary_min

        has_salary = self.salary_min is not None or self.salary_max is not None
        if not has_salary:
            self.salary_is_disclosed = False
            self.salary_currency = None
            self.salary_period = None
        elif self.salary_is_predicted:
            self.salary_is_disclosed = False

        return self
