"""Pydantic models for job posting quality assessment and market analysis eligibility."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

QualityStatus = Literal["VALID", "PARTIAL", "STALE", "DUPLICATE", "SUSPICIOUS", "IRRELEVANT", "INVALID"]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH", "REVIEW_REQUIRED"]
SignalSeverity = Literal["INFO", "WARNING", "HIGH"]
FlagCategory = Literal["provenance", "url", "content", "salary", "freshness", "duplicate", "relevance"]


class QualityFlag(BaseModel):
    """Single explainable quality or risk signal produced by a rule."""

    code: str
    category: FlagCategory
    severity: SignalSeverity
    score_delta: int = Field(default=0, ge=0, le=100)
    message: str


class ProvenanceRecord(BaseModel):
    """Audit metadata tracking where a posting came from."""

    source: str
    source_job_id: str
    has_source: bool
    has_source_job_id: bool
    has_job_url: bool
    has_retrieved_at: bool
    employer_verified_by_provider: bool = False


class AnalysisEligibility(BaseModel):
    """Granular market-analysis eligibility per analytical dimension."""

    demand: bool
    salary: bool
    skills: bool
    exclusion_reasons: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class DuplicateGroup(BaseModel):
    """Record of duplicate postings clustered around one canonical posting."""

    group_id: str
    canonical_posting_id: str
    member_posting_ids: list[str]
    match_reason: str


class JobQualityAssessment(BaseModel):
    """Explainable quality, risk, duplicate, and eligibility assessment for one posting.

    Note: `risk_score` (0-100) is an explainable rule-based heuristic score for triage,
    NOT a statistically calibrated probability of fraud.
    """

    posting_id: str
    quality_status: QualityStatus
    risk_level: RiskLevel
    risk_score: int = Field(ge=0, le=100)
    quality_flags: list[QualityFlag] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    provenance: ProvenanceRecord
    is_duplicate: bool = False
    duplicate_group_id: str | None = None
    eligibility: AnalysisEligibility
    eligible_for_market_analysis: bool
    assessment_timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class BatchQualityReport(BaseModel):
    """Aggregated quality assessment summary across a batch of retrieved postings."""

    total_assessed: int
    eligible_for_demand: int
    eligible_for_salary: int
    eligible_for_skills: int
    duplicate_count: int
    stale_count: int
    high_risk_or_review_count: int
    irrelevant_count: int = 0
    assessments: list[JobQualityAssessment] = Field(default_factory=list)
    duplicate_groups: list[DuplicateGroup] = Field(default_factory=list)
