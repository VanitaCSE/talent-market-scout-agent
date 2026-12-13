"""Unit tests for confidence methodology and evidence traceability."""

from datetime import datetime, timedelta, timezone

from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.confidence import assess_confidence
from app.briefing.evidence import build_evidence_references
from app.schemas.job import JobPosting


def _sample_posting(idx: int, now: datetime, with_salary: bool = True) -> JobPosting:
    return JobPosting(
        source="adzuna",
        source_job_id=f"ev-{idx}",
        title="Data Analyst",
        company=f"Company {idx % 10}",
        city="Bengaluru",
        location="Bengaluru, India",
        description=f"Unique analytics vacancy #{idx} squad {idx % 7}: requires Python, SQL, and Communication.",
        salary_min=900000 + idx * 10000 if with_salary else None,
        salary_max=1200000 + idx * 10000 if with_salary else None,
        salary_currency="INR" if with_salary else None,
        salary_period="annual" if with_salary else None,
        salary_is_disclosed=with_salary,
        posted_at=now - timedelta(days=(idx % 10)),
        job_url=f"https://example.invalid/jobs/{idx}",
    )


def test_small_sample_never_receives_high_confidence() -> None:
    """Fewer than 5 eligible postings must stay LOW confidence."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [_sample_posting(i, now, with_salary=True) for i in range(3)]
    analytics = MarketAnalyticsEngine().analyze(postings, reference_now=now)

    conf = assess_confidence(analytics)
    assert conf.level == "LOW"
    assert conf.score < 75
    assert "not a statistically validated" in conf.disclaimer.lower()


def test_confidence_scales_across_zero_moderate_and_high_samples() -> None:
    """Zero -> LOW; 12 postings -> MODERATE; 30 clean live-shaped postings -> HIGH."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

    zero_analytics = MarketAnalyticsEngine().analyze([], reference_now=now)
    assert assess_confidence(zero_analytics).level == "LOW"

    mod_postings = [_sample_posting(i, now, with_salary=True) for i in range(12)]
    mod_analytics = MarketAnalyticsEngine().analyze(mod_postings, reference_now=now)
    assert assess_confidence(mod_analytics).level == "MODERATE"

    high_postings = [_sample_posting(i, now, with_salary=True) for i in range(30)]
    high_analytics = MarketAnalyticsEngine().analyze(high_postings, reference_now=now)
    assert assess_confidence(high_analytics).level == "HIGH"
    # Synthetic flag caps confidence below HIGH and warns honestly
    assert assess_confidence(high_analytics, is_synthetic_data=True).level == "MODERATE"


def test_evidence_traceability_links_metrics_to_posting_ids() -> None:
    """Evidence references carry exact values, support counts, and source posting IDs."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [_sample_posting(i, now, with_salary=True) for i in range(4)]
    analytics = MarketAnalyticsEngine().analyze(postings, reference_now=now)

    refs = build_evidence_references(
        analytics=analytics,
        data_source="adzuna",
        eligible_demand_postings=postings,
        eligible_salary_postings=postings,
    )
    by_name = {r.metric_name: r for r in refs}
    assert by_name["total_retrieved_postings"].actual_value == "4"
    assert by_name["unique_eligible_demand_postings"].supporting_postings == 4
    assert "adzuna:ev-0" in by_name["unique_eligible_demand_postings"].source_posting_ids
    assert "salary_disclosure_rate" in by_name
    assert "salary_median_INR_annual" in by_name
    assert by_name["top_requested_skill"].supporting_postings == 4


def test_evidence_traceability_filters_exact_matching_subset_postings() -> None:
    """Employer and skill evidence IDs point only to postings that actually match them."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [
        JobPosting(
            source="adzuna",
            source_job_id="p-sql-only",
            title="Reporting Specialist",
            company="Alpha Co",
            location="Pune, India",
            description="Focuses strictly on SQL reporting.",
            posted_at=now - timedelta(days=1),
            job_url="https://example.invalid/p1",
        ),
        JobPosting(
            source="adzuna",
            source_job_id="p-python-beta-1",
            title="Data Analyst",
            company="Beta Co",
            location="Bengaluru, India",
            description="Requires Python and SQL.",
            posted_at=now - timedelta(days=1),
            job_url="https://example.invalid/p2",
        ),
        JobPosting(
            source="adzuna",
            source_job_id="p-python-beta-2",
            title="Data Analyst",
            company="Beta Co",
            location="Bengaluru, India",
            description="Requires Python and SQL analytics.",
            posted_at=now - timedelta(days=2),
            job_url="https://example.invalid/p3",
        ),
    ]
    analytics = MarketAnalyticsEngine().analyze(postings, reference_now=now)
    refs = build_evidence_references(
        analytics=analytics,
        data_source="adzuna",
        eligible_demand_postings=postings,
        eligible_salary_postings=[],
    )
    by_name = {r.metric_name: r for r in refs}
    assert by_name["top_observed_employer"].source_posting_ids == [
        "adzuna:p-python-beta-1",
        "adzuna:p-python-beta-2",
    ]
    assert by_name["top_observed_location"].source_posting_ids == [
        "adzuna:p-python-beta-1",
        "adzuna:p-python-beta-2",
    ]
