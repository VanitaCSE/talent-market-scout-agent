"""Tests for JobTrustAssessor risk levels, scoring, and unverified employer handling."""

from datetime import datetime, timedelta, timezone

from app.quality.trust_assessor import JobTrustAssessor
from app.schemas.job import JobPosting


def test_normal_valid_posting_scores_low_risk_and_valid() -> None:
    """Clean posting with recent date, valid URL, company, and salary is VALID / LOW."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    posting = JobPosting(
        source="adzuna",
        source_job_id="t1",
        title="Data Analyst",
        company="Acme Analytics",
        description=(
            "Build SQL queries, Python ETL workflows, and executive dashboards in Bengaluru."
        ),
        location="Bengaluru, Karnataka",
        salary_min=1000000,
        salary_max=1500000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        posted_at=now - timedelta(days=3),
        job_url="https://www.adzuna.in/details/t1",
    )

    assessor = JobTrustAssessor(stale_days=45, expected_currency="INR")
    assessment = assessor.assess_one(posting, reference_now=now)

    assert assessment.quality_status == "VALID"
    assert assessment.risk_level == "LOW"
    assert assessment.risk_score == 0
    assert assessment.provenance.employer_verified_by_provider is False


def test_unverified_or_missing_employer_not_marked_fraudulent() -> None:
    """Missing or unverified employer produces PARTIAL/LOW, never SUSPICIOUS/HIGH."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    posting = JobPosting(
        source="adzuna",
        source_job_id="t2",
        title="Data Analyst",
        company=None,
        description=(
            "Analyze product funnels using SQL and Python with cross-functional teams."
        ),
        posted_at=now - timedelta(days=2),
        job_url="https://www.adzuna.in/details/t2",
    )

    assessment = JobTrustAssessor().assess_one(posting, reference_now=now)
    assert assessment.quality_status == "PARTIAL"
    assert assessment.risk_level == "LOW"
    assert assessment.risk_score == 10
    assert assessment.eligible_for_market_analysis is True


def test_suspicious_payment_plus_otp_triggers_high_risk() -> None:
    """Multiple serious scam indicators escalate risk_level to HIGH."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    posting = JobPosting(
        source="adzuna",
        source_job_id="t3",
        title="Remote Data Entry",
        company="FastCash Ltd",
        description=(
            "Pay a refundable registration fee today and share your OTP with our HR agent."
        ),
        posted_at=now - timedelta(days=1),
        job_url="https://bit.ly/fast-cash",
    )

    assessment = JobTrustAssessor().assess_one(posting, reference_now=now)
    assert assessment.quality_status == "SUSPICIOUS"
    assert assessment.risk_level == "HIGH"
    assert assessment.risk_score >= 60
    assert assessment.eligible_for_market_analysis is False
