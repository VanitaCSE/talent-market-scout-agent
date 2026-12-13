"""Pydantic schemas for deterministic talent market analytics results."""

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

AvailabilityStatus = Literal["available", "unavailable"]


class AnalysisMetadata(BaseModel):
    """Execution metadata and assumptions for an analytics run."""

    engine_version: str = "1.0.0"
    analyzed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    reference_now: datetime
    chunk_size: int = Field(ge=1)
    chunks_processed: int = Field(ge=0)
    expected_currency: str | None = None
    salary_normalization_applied: bool = False


class SourceAndEligibilityCounts(BaseModel):
    """Exact posting counts across raw retrieval, quality filtering, and cohorts."""

    total_retrieved: int = 0
    unique_non_duplicate: int = 0
    duplicate_excluded: int = 0
    stale_excluded: int = 0
    high_risk_or_review_excluded: int = 0
    irrelevant_excluded: int = 0
    eligible_for_demand: int = 0
    eligible_for_salary: int = 0
    eligible_for_skills: int = 0
    exclusion_reasons_breakdown: dict[str, int] = Field(default_factory=dict)


class RoleLocationDemand(BaseModel):
    """Count of demand-eligible postings for a specific role and location."""

    role: str
    location: str
    count: int


class DemandAnalysis(BaseModel):
    """Deterministic job-demand breakdown across roles, locations, and work arrangements."""

    status: AvailabilityStatus
    population_description: str
    total_retrieved: int = 0
    unique_eligible_count: int = 0
    by_role: dict[str, int] = Field(default_factory=dict)
    by_location: dict[str, int] = Field(default_factory=dict)
    by_work_mode: dict[str, int] = Field(default_factory=dict)
    by_employment_type: dict[str, int] = Field(default_factory=dict)
    by_role_and_location: list[RoleLocationDemand] = Field(default_factory=list)


class SalaryGroupStats(BaseModel):
    """Compensation statistics for a single homogeneous (currency, period) group."""

    currency: str
    period: str
    posting_count: int
    min_salary: float
    max_salary: float
    mean_salary: float
    median_salary: float
    percentile_25: float
    percentile_75: float
    salary_range: float
    outlier_note: str = (
        "All valid employer-disclosed salaries retained without arbitrary outlier removal."
    )


class SalaryAnalysis(BaseModel):
    """Quality-gated salary statistics separated strictly by currency and period."""

    status: AvailabilityStatus
    population_description: str
    disclosed_count: int = 0
    missing_or_ineligible_count: int = 0
    missing_salary_pct: float = 0.0
    predicted_excluded_count: int = 0
    invalid_salary_excluded_count: int = 0
    groups: list[SalaryGroupStats] = Field(default_factory=list)
    unavailable_reason: str | None = None


class SkillFrequency(BaseModel):
    """Posting support count and share for one extracted skill."""

    skill: str
    category: str
    count: int
    percentage: float


class SkillsAnalysis(BaseModel):
    """Rule-based skill demand frequencies across skills-eligible postings."""

    status: AvailabilityStatus
    population_description: str
    eligible_posting_count: int = 0
    total_unique_skills_found: int = 0
    skills: list[SkillFrequency] = Field(default_factory=list)
    top_skills: list[str] = Field(default_factory=list)
    by_category: dict[str, list[SkillFrequency]] = Field(default_factory=dict)
    extraction_limitations: list[str] = Field(default_factory=list)


class EmployerLocationCount(BaseModel):
    """Count of postings by an employer in a given location."""

    employer: str
    location: str
    count: int


class EmployerAnalysis(BaseModel):
    """Hiring employer concentration without speculative company merging."""

    status: AvailabilityStatus
    population_description: str
    unique_known_employers: int = 0
    unknown_employer_postings: int = 0
    postings_per_employer: dict[str, int] = Field(default_factory=dict)
    top_employers: list[dict[str, Any]] = Field(default_factory=list)
    by_employer_and_location: list[EmployerLocationCount] = Field(default_factory=list)


class RecencyAnalysis(BaseModel):
    """Timezone-aware posting freshness distribution relative to reference_now."""

    status: AvailabilityStatus
    population_description: str
    within_7_days: int = 0
    within_30_days: int = 0
    days_8_to_30: int = 0
    older_than_30_days: int = 0
    missing_date: int = 0
    future_dated: int = 0
    earliest_posted_at: datetime | None = None
    latest_posted_at: datetime | None = None


class MarketAnalyticsResult(BaseModel):
    """Complete JSON-serializable output of the deterministic market analytics engine."""

    metadata: AnalysisMetadata
    counts: SourceAndEligibilityCounts
    demand: DemandAnalysis
    salary: SalaryAnalysis
    skills: SkillsAnalysis
    employers: EmployerAnalysis
    recency: RecencyAnalysis
    limitations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
