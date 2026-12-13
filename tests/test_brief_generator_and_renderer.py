"""Tests for TalentMarketBrief generation, zero/multi-currency cases, JSON & Markdown."""

from datetime import datetime, timedelta, timezone
import json

from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.generator import TalentMarketBriefGenerator
from app.briefing.renderer import render_brief_json, render_brief_markdown
from app.schemas.job import JobPosting
from app.schemas.output import TalentMarketBrief


def test_zero_eligible_postings_produces_valid_low_confidence_brief() -> None:
    """Zero eligible postings yield LOW confidence and unavailable notices cleanly."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    analytics = MarketAnalyticsEngine().analyze([], reference_now=now)
    brief = TalentMarketBriefGenerator().generate(
        analytics=analytics,
        normalized_request={"job_role": "Data Analyst", "location": "Bengaluru, India"},
        data_source="none",
    )

    assert brief.metadata.unique_eligible_postings == 0
    assert brief.demand_insights.status == "unavailable"
    assert brief.salary_insights.status == "unavailable"
    assert brief.salary_insights.insufficiency_notice is not None
    assert brief.data_quality_and_confidence.confidence.level == "LOW"

    parsed = TalentMarketBrief.model_validate_json(render_brief_json(brief))
    assert parsed.metadata.requested_role == "Data Analyst"
    md = render_brief_markdown(brief)
    assert "## 1. Executive Summary" in md
    assert "Insufficient Compensation Notice" in md


def test_missing_salary_mixed_currencies_periods_skills_employers_recency() -> None:
    """Multi-currency, multi-period, missing-salary, skills, employers & recency all render faithfully."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [
        JobPosting(
            source="synthetic_fixture",
            source_job_id="m-1",
            title="Backend Engineer",
            company="Acme Tech",
            city="Bengaluru",
            location="Bengaluru, India",
            description="Requires Python, PostgreSQL, Docker, and Communication skills.",
            salary_min=1500000,
            salary_max=2100000,
            salary_currency="INR",
            salary_period="annual",
            salary_is_disclosed=True,
            posted_at=now - timedelta(days=2),
            job_url="https://example.invalid/m-1",
        ),
        JobPosting(
            source="synthetic_fixture",
            source_job_id="m-2",
            title="Backend Engineer",
            company="Global Corp",
            city="Austin",
            location="Austin, TX, USA",
            description="Requires Python, AWS, Kubernetes.",
            salary_min=120000,
            salary_max=150000,
            salary_currency="USD",
            salary_period="annual",
            salary_is_disclosed=True,
            posted_at=now - timedelta(days=14),
            job_url="https://example.invalid/m-2",
        ),
        JobPosting(
            source="synthetic_fixture",
            source_job_id="m-3",
            title="Backend Engineer",
            company="Hourly Studio",
            city="Austin",
            location="Austin, TX, USA",
            description="Contract backend work requiring Python and FastAPI.",
            salary_min=65,
            salary_max=85,
            salary_currency="USD",
            salary_period="hourly",
            salary_is_disclosed=True,
            posted_at=now - timedelta(days=20),
            job_url="https://example.invalid/m-3",
        ),
        JobPosting(
            source="synthetic_fixture",
            source_job_id="m-4",
            title="Backend Engineer",
            company=None,
            city="Bengaluru",
            location="Bengaluru, India",
            description="No salary disclosed; needs SQL and Docker.",
            salary_is_disclosed=False,
            posted_at=None,
            job_url="https://example.invalid/m-4",
        ),
        JobPosting(
            source="synthetic_fixture",
            source_job_id="m-5",
            title="Backend Engineer",
            company="Future Labs",
            city="Bengaluru",
            location="Bengaluru, India",
            description="Future timestamp posting requiring Python.",
            salary_is_disclosed=False,
            posted_at=now + timedelta(days=5),
            job_url="https://example.invalid/m-5",
        ),
    ]

    analytics = MarketAnalyticsEngine().analyze(postings, reference_now=now)
    brief = TalentMarketBriefGenerator().generate(
        analytics=analytics,
        normalized_request={
            "job_role": "Backend Engineer",
            "location": "Bengaluru / Austin",
            "work_mode": "hybrid",
        },
        eligible_demand_postings=postings,
        eligible_salary_postings=postings[:3],
        data_source="synthetic_fixture",
        is_synthetic_data=True,
    )

    assert len(brief.salary_insights.groups) == 3
    group_keys = {(g.currency, g.period) for g in brief.salary_insights.groups}
    assert group_keys == {("INR", "annual"), ("USD", "annual"), ("USD", "hourly")}
    assert brief.salary_insights.missing_or_ineligible_count == 2

    tech_names = {s.skill for s in brief.skills_insights.technical_skills}
    soft_names = {s.skill for s in brief.skills_insights.non_technical_skills}
    assert "Python" in tech_names
    assert "Communication" in soft_names

    assert brief.employer_insights.unique_known_employers == 4
    assert brief.employer_insights.unknown_employer_postings == 1
    assert "does not prove broader company growth" in brief.employer_insights.scope_disclaimer.lower()

    assert brief.recency_insights.within_7_days == 1
    assert brief.recency_insights.days_8_to_30 == 2
    assert brief.recency_insights.missing_date == 1
    assert brief.recency_insights.future_dated == 1

    raw_json = render_brief_json(brief)
    loaded = json.loads(raw_json)
    assert loaded["metadata"]["is_synthetic_data"] is True

    md = render_brief_markdown(brief)
    assert "SYNTHETIC FIXTURE DEMONSTRATION — NOT REAL MARKET DATA" in md
    assert "| INR | annual |" in md
    assert "| USD | annual |" in md
    assert "| USD | hourly |" in md
    assert "## 8. Recommendations" in md
