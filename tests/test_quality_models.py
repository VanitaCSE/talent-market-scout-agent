"""Tests for JobQualityAssessment, QualityFlag, and BatchQualityReport schemas."""

from pydantic import ValidationError
import pytest

from app.quality.models import (
    AnalysisEligibility,
    JobQualityAssessment,
    ProvenanceRecord,
    QualityFlag,
)


def test_job_quality_assessment_valid_model() -> None:
    """Valid JobQualityAssessment constructs cleanly with provenance and eligibility."""
    assessment = JobQualityAssessment(
        posting_id="adzuna:100#0",
        quality_status="VALID",
        risk_level="LOW",
        risk_score=0,
        quality_flags=[
            QualityFlag(
                code="UNVERIFIED_EMPLOYER_LIMITATION",
                category="provenance",
                severity="INFO",
                score_delta=0,
                message="Provider does not verify all employers.",
            )
        ],
        reasons=[],
        provenance=ProvenanceRecord(
            source="adzuna",
            source_job_id="100",
            has_source=True,
            has_source_job_id=True,
            has_job_url=True,
            has_retrieved_at=True,
            employer_verified_by_provider=False,
        ),
        eligibility=AnalysisEligibility(demand=True, salary=True, skills=True),
        eligible_for_market_analysis=True,
    )

    assert assessment.risk_level == "LOW"
    assert assessment.provenance.employer_verified_by_provider is False
    assert assessment.eligible_for_market_analysis is True


def test_invalid_risk_score_or_level_rejected() -> None:
    """Out-of-range risk_score or invalid RiskLevel fails Pydantic validation."""
    with pytest.raises(ValidationError):
        JobQualityAssessment(
            posting_id="adzuna:101#0",
            quality_status="VALID",
            risk_level="FRAUD_CONFIRMED",  # type: ignore[arg-type]
            risk_score=10,
            provenance=ProvenanceRecord(
                source="adzuna",
                source_job_id="101",
                has_source=True,
                has_source_job_id=True,
                has_job_url=False,
                has_retrieved_at=True,
            ),
            eligibility=AnalysisEligibility(demand=True, salary=False, skills=True),
            eligible_for_market_analysis=True,
        )

    with pytest.raises(ValidationError):
        JobQualityAssessment(
            posting_id="adzuna:101#0",
            quality_status="VALID",
            risk_level="LOW",
            risk_score=150,
            provenance=ProvenanceRecord(
                source="adzuna",
                source_job_id="101",
                has_source=True,
                has_source_job_id=True,
                has_job_url=False,
                has_retrieved_at=True,
            ),
            eligibility=AnalysisEligibility(demand=True, salary=False, skills=True),
            eligible_for_market_analysis=True,
        )
