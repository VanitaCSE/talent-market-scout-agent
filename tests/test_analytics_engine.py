"""Deterministic tests for zero/one posting, quality gates, and JSON output."""

from datetime import datetime, timezone
import json

from app.analytics.engine import MarketAnalyticsEngine
from app.schemas.job import JobPosting


def test_zero_postings_returns_explicit_unavailable_statuses() -> None:
    """Zero postings produces clean unavailable statuses and JSON-serializable schema."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    result = MarketAnalyticsEngine().analyze([], reference_now=now)

    assert result.counts.total_retrieved == 0
    assert result.demand.status == "unavailable"
    assert result.salary.status == "unavailable"
    assert result.skills.status == "unavailable"
    assert result.employers.status == "unavailable"
    assert result.recency.status == "unavailable"
    assert len(result.warnings) >= 1

    dumped = result.model_dump(mode="json")
    assert json.loads(json.dumps(dumped))["counts"]["total_retrieved"] == 0


def test_one_posting_and_quality_gates_for_duplicates_high_risk_and_review_required() -> None:
    """Duplicates, HIGH-risk, and REVIEW_REQUIRED postings are excluded; missing salary kept."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

    # Single posting run
    single = JobPosting(
        source="fixture",
        source_job_id="one-1",
        title="Data Analyst",
        company="SoloCo",
        description="SQL and Python analytics.",
        posted_at=now,
        job_url="https://example.invalid/one-1",
    )
    single_res = MarketAnalyticsEngine().analyze([single], reference_now=now)
    assert single_res.demand.status == "available"
    assert single_res.demand.unique_eligible_count == 1
    assert single_res.skills.eligible_posting_count == 1
    assert single_res.salary.status == "unavailable"

    # Mixed batch with duplicate, review-required, and high-risk
    dup = single.model_copy(update={"source_job_id": "one-1-dup"})
    review_req = JobPosting(
        source="fixture",
        source_job_id="rev-1",
        title="Remote Assistant",
        company="SketchyCo",
        description="Pay a refundable registration fee to start onboarding.",
        posted_at=now,
        job_url="https://example.invalid/rev-1",
    )
    high_risk = JobPosting(
        source="fixture",
        source_job_id="hr-1",
        title="Data Entry",
        company="ScamCo",
        description="Send registration fee and share your OTP and bank password immediately.",
        posted_at=now,
        job_url="https://example.invalid/hr-1",
    )

    batch_res = MarketAnalyticsEngine().analyze(
        [single, dup, review_req, high_risk], reference_now=now
    )
    assert batch_res.counts.total_retrieved == 4
    assert batch_res.counts.duplicate_excluded == 1
    assert batch_res.counts.high_risk_or_review_excluded == 2
    assert batch_res.counts.eligible_for_demand == 1
    assert batch_res.counts.eligible_for_skills == 1
    assert batch_res.counts.eligible_for_salary == 0
    assert any("not confirmed fraud" in lim for lim in batch_res.limitations)
