"""Tests for granular market-analysis eligibility across demand, salary, and skills."""

from datetime import datetime, timedelta, timezone

from app.quality.trust_assessor import JobTrustAssessor
from app.schemas.job import JobPosting


def test_missing_salary_remains_eligible_for_demand_and_skills() -> None:
    """Postings without salary stay eligible for demand and skills, excluded from salary."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    posting = JobPosting(
        source="adzuna",
        source_job_id="e1",
        title="Data Analyst",
        company="FinTech Co",
        description="Strong SQL, Python, and Tableau experience required for analytics.",
        posted_at=now - timedelta(days=4),
        job_url="https://www.adzuna.in/details/e1",
    )

    assessment = JobTrustAssessor().assess_one(posting, reference_now=now)
    assert assessment.eligibility.demand is True
    assert assessment.eligibility.skills is True
    assert assessment.eligibility.salary is False
    assert assessment.eligible_for_market_analysis is True


def test_high_risk_duplicate_and_stale_exclusion_policies() -> None:
    """High-risk and duplicate postings are excluded; stale exclusion is configurable."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

    canonical = JobPosting(
        source="adzuna",
        source_job_id="e2",
        title="Data Analyst",
        company="RetailTech",
        description="SQL and Python analytics role with dashboard ownership in Bengaluru.",
        salary_min=1100000,
        salary_max=1500000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        posted_at=now - timedelta(days=2),
        job_url="https://www.adzuna.in/details/e2",
    )
    duplicate = canonical.model_copy(update={"source_job_id": "e2-dup"})
    high_risk = JobPosting(
        source="adzuna",
        source_job_id="e3",
        title="Data Entry",
        company="Shady Co",
        description="Send registration fee and share your OTP to activate account.",
        posted_at=now - timedelta(days=1),
        job_url="https://www.adzuna.in/details/e3",
    )
    stale = JobPosting(
        source="adzuna",
        source_job_id="e4",
        title="Data Analyst",
        company="OldCorp",
        description="SQL and Excel reporting role with stakeholder collaboration.",
        posted_at=now - timedelta(days=90),
        job_url="https://www.adzuna.in/details/e4",
    )

    assessor = JobTrustAssessor(stale_days=45, exclude_stale_from_analysis=True)
    report = assessor.assess_batch(
        [canonical, duplicate, high_risk, stale], reference_now=now
    )

    assert report.total_assessed == 4
    assert report.eligible_for_demand == 1
    assert report.eligible_for_salary == 1
    assert report.eligible_for_skills == 1
    assert report.duplicate_count == 1
    assert report.stale_count == 1
    assert report.high_risk_or_review_count == 1

    # Duplicate, high-risk, and stale postings are all excluded by default policy
    assert report.assessments[0].eligible_for_market_analysis is True
    assert report.assessments[1].eligible_for_market_analysis is False
    assert report.assessments[2].eligible_for_market_analysis is False
    assert report.assessments[3].eligible_for_market_analysis is False

    # When stale postings are allowed (with caveat), stale becomes demand/skills eligible
    permissive = JobTrustAssessor(stale_days=45, exclude_stale_from_analysis=False)
    stale_assessment = permissive.assess_one(stale, reference_now=now)
    assert stale_assessment.eligibility.demand is True
    assert stale_assessment.eligibility.skills is True
    assert any("stale" in lim.lower() for lim in stale_assessment.eligibility.limitations)
