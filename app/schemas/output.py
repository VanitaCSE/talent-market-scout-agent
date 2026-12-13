"""Pydantic schemas for the validated Talent Market Brief and report metadata."""

from datetime import datetime, timezone
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.analytics.models import (
    AvailabilityStatus,
    EmployerLocationCount,
    RoleLocationDemand,
    SalaryGroupStats,
    SkillFrequency,
)

ConfidenceLevel = Literal["LOW", "MODERATE", "HIGH"]
InsightConfidenceTag = Literal["High", "Medium", "Low"]
HiringOutlookRating = Literal[
    "Favourable",
    "Competitive",
    "Hard to fill",
    "Insufficient evidence",
]
NarrativeMode = Literal["deterministic_template", "groq_assisted", "deterministic_fallback"]


class ReportMetadata(BaseModel):
    """Provenance and generation metadata for a Talent Market Brief."""

    report_version: str = "1.0.0"
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    requested_role: str
    requested_location: str
    work_mode: str | None = None
    data_source: str
    is_synthetic_data: bool = False
    total_api_matches: int | None = None
    total_retrieved_postings: int = 0
    deduplicated_postings_count: int = 0
    unique_eligible_postings: int = 0
    relevant_retained_postings: int | None = None
    configured_result_cap: int | None = None
    search_attempts: int = 1
    http_requests_count: int = 0
    pages_retrieved: int = 0
    target_eligible_postings: int | None = None
    target_reached: bool | None = None
    is_partial_retrieval: bool = False
    retrieval_stop_reason: str = ""
    retrieval_coverage_note: str = ""
    duplicate_excluded_count: int = 0
    stale_excluded_count: int = 0
    high_risk_excluded_count: int = 0
    irrelevant_excluded_count: int = 0
    exclusion_reasons_breakdown: dict[str, int] = Field(default_factory=dict)
    analytics_reference_time: datetime
    narrative_mode: NarrativeMode = "deterministic_template"
    narrative_fallback_reason: str | None = None


class EvidenceReference(BaseModel):
    """Traceable link between a brief claim/metric and underlying analytics/postings."""

    metric_name: str
    actual_value: str
    supporting_postings: int = Field(ge=0)
    data_source: str
    source_posting_ids: list[str] = Field(default_factory=list)


class ConfidenceFactor(BaseModel):
    """One transparent factor contributing to the overall confidence level."""

    factor_name: str
    status: Literal["favorable", "caution", "limiting"]
    detail: str


class ConfidenceAssessment(BaseModel):
    """Transparent rule-based evidence-coverage rating (not statistical prediction)."""

    level: ConfidenceLevel
    score: int = Field(ge=0, le=100)
    disclaimer: str = (
        "Rule-based evidence-coverage assessment reflecting sample size, disclosure, "
        "and quality exclusions (not a statistically validated market prediction)."
    )
    rationale: str
    factors: list[ConfidenceFactor] = Field(default_factory=list)


class ExecutiveSummarySection(BaseModel):
    """Section 1: Executive overview of hiring request, volume, observations & limits."""

    summary: str = ""
    request_overview: str
    target_role: str
    target_location: str
    work_mode: str | None = None
    total_retrieved_postings: int = 0
    unique_eligible_postings: int = 0
    main_observations: list[str] = Field(default_factory=list)
    important_limitations: list[str] = Field(default_factory=list)


class DemandInsightsSection(BaseModel):
    """Section 2: Job demand distribution across roles, locations, work modes & types."""

    status: AvailabilityStatus
    total_retrieved: int = 0
    unique_eligible_count: int = 0
    by_role: dict[str, int] = Field(default_factory=dict)
    by_location: dict[str, int] = Field(default_factory=dict)
    by_work_mode: dict[str, int] = Field(default_factory=dict)
    by_employment_type: dict[str, int] = Field(default_factory=dict)
    by_role_and_location: list[RoleLocationDemand] = Field(default_factory=list)
    interpretation: str


class SalaryInsightsSection(BaseModel):
    """Section 3: Disclosed compensation coverage and currency/period-isolated stats."""

    status: AvailabilityStatus
    disclosed_count: int = 0
    missing_or_ineligible_count: int = 0
    missing_salary_pct: float = 0.0
    predicted_excluded_count: int = 0
    invalid_salary_excluded_count: int = 0
    groups: list[SalaryGroupStats] = Field(default_factory=list)
    insufficiency_notice: str | None = None
    missing_salary_warnings: list[str] = Field(default_factory=list)
    interpretation: str


class SkillsInsightsSection(BaseModel):
    """Section 4: Observed technical and non-technical skill demand."""

    status: AvailabilityStatus
    eligible_posting_count: int = 0
    most_requested_skills: list[SkillFrequency] = Field(default_factory=list)
    technical_skills: list[SkillFrequency] = Field(default_factory=list)
    non_technical_skills: list[SkillFrequency] = Field(default_factory=list)
    attention_skills: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    interpretation: str


class EmployerInsightsSection(BaseModel):
    """Section 5: Employer concentration without unsupported hiring-intent claims."""

    status: AvailabilityStatus
    unique_known_employers: int = 0
    unknown_employer_postings: int = 0
    top_employers: list[dict[str, object]] = Field(default_factory=list)
    by_employer_and_location: list[EmployerLocationCount] = Field(default_factory=list)
    scope_disclaimer: str = (
        "Observed posting volume reflects retrieved advertisements only and does not "
        "prove broader company growth, headcount expansion, or unstated hiring intent."
    )
    interpretation: str


class RecencyInsightsSection(BaseModel):
    """Section 6: Timezone-aware posting freshness distribution."""

    status: AvailabilityStatus
    within_7_days: int = 0
    within_30_days: int = 0
    days_8_to_30: int = 0
    older_than_30_days: int = 0
    missing_date: int = 0
    future_dated: int = 0
    earliest_posted_at: datetime | None = None
    latest_posted_at: datetime | None = None
    interpretation: str


class DataQualityAndConfidenceSection(BaseModel):
    """Section 7: Quality exclusions, missing-field rates, limitations & confidence."""

    confidence: ConfidenceAssessment
    duplicate_exclusions: int = 0
    high_risk_and_review_exclusions: int = 0
    stale_exclusions: int = 0
    irrelevant_exclusions: int = 0
    missing_salary_count: int = 0
    missing_salary_pct: float = 0.0
    missing_employer_postings: int = 0
    missing_publication_dates: int = 0
    future_dated_postings: int = 0
    exclusion_reasons_breakdown: dict[str, int] = Field(default_factory=dict)
    sample_size_limitations: list[str] = Field(default_factory=list)
    source_and_collection_limitations: list[str] = Field(default_factory=list)
    unknown_or_unavailable: list[str] = Field(default_factory=list)


class RecommendationItem(BaseModel):
    """Practical recruiter/TA guidance explicitly tied to observed facts vs unknowns."""

    category: Literal["sourcing_focus", "skills_screen", "compensation_strategy", "data_collection"]
    title: str
    recommendation: str
    observed_evidence_basis: str
    caveat_or_unknown: str | None = None


class HiringRecommendationSummary(BaseModel):
    """Assessment-mandated core recommendations grounded in analytics."""

    suggested_job_title: str
    salary_band: str
    top_skills: list[str] = Field(default_factory=list)
    basis_note: str


class HiringOutlookSection(BaseModel):
    """Assessment-mandated market outlook with exactly one rating and a one-line reason."""

    rating: HiringOutlookRating
    explanation: str
    evidence_basis: str

    @field_validator("explanation")
    @classmethod
    def _single_line_explanation(cls, value: str) -> str:
        cleaned = re.sub(r"\s+", " ", value).strip()
        if not cleaned:
            raise ValueError("Hiring outlook explanation must be non-empty.")
        return cleaned


class MarketInsight(BaseModel):
    """Individual evidence-backed market finding tagged with confidence and posting support."""

    finding: str
    confidence: InsightConfidenceTag
    supporting_postings: int = Field(ge=0)
    evidence: str


class RunNotesSection(BaseModel):
    """Complete execution trace including original request, HITL QA, assumptions, counts & retries."""

    original_request: dict[str, Any] | str | None = None
    clarifying_questions: list[str] = Field(default_factory=list)
    user_answers: list[dict[str, Any]] = Field(default_factory=list)
    search_assumptions: list[str] = Field(default_factory=list)
    raw_posting_count: int = 0
    deduplicated_count: int = 0
    relevant_retained_count: int | None = None
    duplicate_excluded_count: int = 0
    stale_excluded_count: int = 0
    high_risk_excluded_count: int = 0
    irrelevant_excluded_count: int = 0
    exclusion_reasons_breakdown: dict[str, int] = Field(default_factory=dict)
    total_api_matches: int | None = None
    configured_result_cap: int | None = None
    search_attempts: int = 1
    http_requests_count: int = 0
    pages_retrieved: int = 0
    target_eligible_postings: int | None = None
    target_reached: bool | None = None
    is_partial_retrieval: bool = False
    retrieval_stop_reason: str = ""
    retrieval_coverage_note: str = ""
    retries: int = 0
    limitations: list[str] = Field(default_factory=list)
    execution_trace: list[str] = Field(default_factory=list)


class NarrativeDraft(BaseModel):
    """Optional prose-only narrative assistant payload (numbers remain Python-frozen)."""

    executive_observations: list[str] = Field(default_factory=list)
    demand_interpretation: str
    salary_interpretation: str
    skills_interpretation: str
    employer_interpretation: str
    recency_interpretation: str


class TalentMarketBrief(BaseModel):
    """Validated, evidence-backed Talent Market Brief suitable for JSON and Markdown."""

    metadata: ReportMetadata
    executive_summary: ExecutiveSummarySection
    hiring_outlook: HiringOutlookSection
    demand_insights: DemandInsightsSection
    salary_insights: SalaryInsightsSection
    skills_insights: SkillsInsightsSection
    employer_insights: EmployerInsightsSection
    recency_insights: RecencyInsightsSection
    data_quality_and_confidence: DataQualityAndConfidenceSection
    recommendation_summary: HiringRecommendationSummary | None = None
    recommendations: list[RecommendationItem] = Field(default_factory=list)
    insights: list[MarketInsight] = Field(default_factory=list)
    run_notes: RunNotesSection = Field(default_factory=RunNotesSection)
    evidence_references: list[EvidenceReference] = Field(default_factory=list)
