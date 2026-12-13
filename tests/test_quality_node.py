"""Tests for deduplicate_and_quality LangGraph node integration."""

from datetime import datetime, timedelta, timezone

from app.nodes.quality import deduplicate_and_quality
from app.schemas.job import JobPosting


def test_quality_node_filters_duplicates_high_risk_and_preserves_missing_salary() -> None:
    """Quality node preserves all raw postings while enforcing separate eligibility."""
    now = datetime.now(timezone.utc)

    clean_no_salary = JobPosting(
        source="mock",
        source_job_id="q1",
        title="Data Analyst",
        company="FinCo",
        description="Analyze product telemetry using SQL, Python, and Looker.",
        posted_at=now - timedelta(days=3),
        job_url="https://example.invalid/jobs/q1",
    )
    duplicate = clean_no_salary.model_copy(update={"source_job_id": "q1-dup"})
    high_risk = JobPosting(
        source="mock",
        source_job_id="q2",
        title="Remote Data Entry",
        company="ScamCo",
        description="Pay a refundable registration fee and share your OTP today.",
        posted_at=now - timedelta(days=1),
        job_url="https://example.invalid/jobs/q2",
    )
    clean_with_salary = JobPosting(
        source="mock",
        source_job_id="q3",
        title="Data Analyst",
        company="CloudCo",
        description="Build data pipelines in SQL and Python for business reporting.",
        salary_min=1100000,
        salary_max=1500000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        posted_at=now - timedelta(days=2),
        job_url="https://example.invalid/jobs/q3",
    )

    raw = [
        p.model_dump(mode="json")
        for p in (clean_no_salary, duplicate, high_risk, clean_with_salary)
    ]
    out = deduplicate_and_quality(
        {
            "retrieved_postings": raw,
            "normalized_request": {"currency": "INR"},
            "run_notes": [],
        }
    )

    assert len(out["quality_assessments"]) == 4
    assert len(out["deduplicated_postings"]) == 3
    assert len(out["eligible_postings_demand"]) == 2
    assert len(out["eligible_postings_skills"]) == 2
    assert len(out["eligible_postings_salary"]) == 1
    assert out["quality_report_summary"]["duplicate_count"] == 1
    assert out["quality_report_summary"]["high_risk_or_review_count"] == 1
