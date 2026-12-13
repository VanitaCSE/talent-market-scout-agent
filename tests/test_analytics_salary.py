"""Deterministic unit tests for quality-gated salary analytics."""

from datetime import datetime, timezone

from app.analytics.engine import MarketAnalyticsEngine
from app.schemas.job import JobPosting


def test_missing_invalid_and_predicted_salaries_are_handled_safely() -> None:
    """Missing, <=0, inverted, and predicted salaries never enter disclosed stats."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [
        JobPosting(
            source="fixture",
            source_job_id="s1",
            title="Data Analyst",
            company="Alpha",
            description="SQL and Python analytics.",
            posted_at=now,
            job_url="https://example.invalid/s1",
        ),  # missing salary
        JobPosting(
            source="fixture",
            source_job_id="s2",
            title="Data Analyst",
            company="Beta",
            description="SQL and Python analytics.",
            raw_salary_min=0,
            raw_salary_max=-500,
            posted_at=now,
            job_url="https://example.invalid/s2",
        ),  # invalid non-positive raw salary
        JobPosting(
            source="fixture",
            source_job_id="s3",
            title="Data Analyst",
            company="Gamma",
            description="SQL and Python analytics.",
            salary_min=900000,
            salary_max=1100000,
            salary_currency="INR",
            salary_period="annual",
            salary_is_predicted=True,
            salary_is_disclosed=False,
            posted_at=now,
            job_url="https://example.invalid/s3",
        ),  # predicted salary excluded
    ]

    result = MarketAnalyticsEngine().analyze(postings, reference_now=now)
    assert result.counts.eligible_for_demand == 3
    assert result.counts.eligible_for_salary == 0
    assert result.salary.status == "unavailable"
    assert result.salary.disclosed_count == 0
    assert result.salary.missing_or_ineligible_count == 3
    assert result.salary.missing_salary_pct == 100.0
    assert result.salary.predicted_excluded_count == 1
    assert result.salary.invalid_salary_excluded_count == 1


def test_mixed_currencies_and_periods_never_mixed() -> None:
    """Mixed currencies (INR vs USD) and periods (annual vs hourly) stay separated."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [
        JobPosting(
            source="fixture",
            source_job_id="m1",
            title="Data Analyst",
            company="Co A",
            description="SQL and Python.",
            salary_min=1000000,
            salary_max=1200000,
            salary_currency="INR",
            salary_period="annual",
            salary_is_disclosed=True,
            posted_at=now,
            job_url="https://example.invalid/m1",
        ),
        JobPosting(
            source="fixture",
            source_job_id="m2",
            title="Data Analyst",
            company="Co B",
            description="SQL and Python.",
            salary_min=1400000,
            salary_max=1800000,
            salary_currency="INR",
            salary_period="annual",
            salary_is_disclosed=True,
            posted_at=now,
            job_url="https://example.invalid/m2",
        ),
        JobPosting(
            source="fixture",
            source_job_id="m3",
            title="Data Analyst",
            company="Co C",
            description="SQL and Python.",
            salary_min=80000,
            salary_max=100000,
            salary_currency="USD",
            salary_period="annual",
            salary_is_disclosed=True,
            posted_at=now,
            job_url="https://example.invalid/m3",
        ),
        JobPosting(
            source="fixture",
            source_job_id="m4",
            title="Data Analyst",
            company="Co D",
            description="SQL and Python.",
            salary_min=50,
            salary_max=70,
            salary_currency="USD",
            salary_period="hourly",
            salary_is_disclosed=True,
            posted_at=now,
            job_url="https://example.invalid/m4",
        ),
    ]

    result = MarketAnalyticsEngine().analyze(postings, reference_now=now)
    assert result.salary.status == "available"
    assert result.salary.disclosed_count == 4
    groups = {(g.currency, g.period): g for g in result.salary.groups}
    assert set(groups.keys()) == {
        ("INR", "annual"),
        ("USD", "annual"),
        ("USD", "hourly"),
    }

    inr = groups[("INR", "annual")]
    assert inr.posting_count == 2
    assert inr.min_salary == 1000000.0
    assert inr.max_salary == 1800000.0
    assert inr.mean_salary == 1350000.0  # mean of midpoints 1.1M and 1.6M
    assert inr.median_salary == 1350000.0
    assert inr.salary_range == 800000.0

    usd_hr = groups[("USD", "hourly")]
    assert usd_hr.posting_count == 1
    assert usd_hr.median_salary == 60.0
