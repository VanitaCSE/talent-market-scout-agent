"""Tests for optional Groq narrative validation, rejection of hallucinated stats, and fallback."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.generator import TalentMarketBriefGenerator, validate_narrative_against_analytics
from app.config.settings import Settings
from app.schemas.job import JobPosting
from app.schemas.output import NarrativeDraft


def _sample_analytics() -> Any:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [
        JobPosting(
            source="adzuna",
            source_job_id=f"n-{i}",
            title="Data Analyst",
            company=f"Firm {i}",
            city="Bengaluru",
            location="Bengaluru, India",
            description=f"Unique job {i}: Python, SQL, Communication.",
            salary_min=1000000,
            salary_max=1400000,
            salary_currency="INR",
            salary_period="annual",
            salary_is_disclosed=True,
            posted_at=now - timedelta(days=3),
            job_url=f"https://example.invalid/n-{i}",
        )
        for i in range(4)
    ]
    return MarketAnalyticsEngine().analyze(postings, reference_now=now)


class _StructuredModelMock:
    """Fake LangChain chat model supporting with_structured_output."""

    def __init__(self, outcome: NarrativeDraft | Exception) -> None:
        self._outcome = outcome

    def with_structured_output(self, _schema: type[NarrativeDraft]) -> "_StructuredModelMock":
        return self

    def invoke(self, _messages: list[dict[str, str]]) -> NarrativeDraft:
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def test_mocked_groq_grounded_narrative_accepted() -> None:
    """Valid Groq narrative using only grounded analytics numbers succeeds."""
    analytics = _sample_analytics()
    grounded_draft = NarrativeDraft(
        executive_observations=[
            "Observed 4 unique eligible postings in Bengaluru with 100.0% salary disclosure."
        ],
        demand_interpretation="All 4 postings targeted Data Analyst roles in Bengaluru.",
        salary_interpretation="Observed median salary is INR 1,200,000.00 across 4 postings.",
        skills_interpretation="Python and SQL appeared in all 4 eligible postings (100.0%).",
        employer_interpretation="4 distinct employers posted once each without inferring headcount expansion.",
        recency_interpretation="All 4 postings were published within the last 7 days.",
    )
    ok, err = validate_narrative_against_analytics(grounded_draft, analytics)
    assert ok is True
    assert err is None

    brief = TalentMarketBriefGenerator(
        narrative_model=_StructuredModelMock(grounded_draft),
        use_llm_narrative=True,
    ).generate(
        analytics=analytics,
        normalized_request={"job_role": "Data Analyst", "location": "Bengaluru, India"},
        data_source="adzuna",
    )
    assert brief.metadata.narrative_mode == "groq_assisted"
    assert brief.metadata.narrative_fallback_reason is None
    assert "4 unique eligible postings" in brief.executive_summary.main_observations[0]


def test_unsupported_narrative_claims_rejected_and_falls_back() -> None:
    """Hallucinated numbers or forbidden growth claims force deterministic fallback."""
    analytics = _sample_analytics()
    hallucinated = NarrativeDraft(
        executive_observations=[
            "Observed 999 postings proving 85% company hiring boom!"
        ],
        demand_interpretation="Demand grew 42% week over week.",
        salary_interpretation="Median salary is INR 9,500,000.",
        skills_interpretation="Python appeared in 88 postings.",
        employer_interpretation="This proves company growth across the sector.",
        recency_interpretation="Recent posts surged.",
    )
    ok, reason = validate_narrative_against_analytics(hallucinated, analytics)
    assert ok is False
    assert reason is not None

    brief = TalentMarketBriefGenerator(
        narrative_model=_StructuredModelMock(hallucinated),
        use_llm_narrative=True,
    ).generate(
        analytics=analytics,
        normalized_request={"job_role": "Data Analyst", "location": "Bengaluru, India"},
        data_source="adzuna",
    )
    assert brief.metadata.narrative_mode == "deterministic_fallback"
    assert "Rejected LLM narrative" in (brief.metadata.narrative_fallback_reason or "")
    assert brief.salary_insights.groups[0].median_salary == 1200000.0


def test_groq_unavailable_or_error_falls_back_cleanly(tmp_path: Path) -> None:
    """Missing Groq credentials or model exceptions fall back to deterministic templates safely."""
    analytics = _sample_analytics()
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    no_creds_settings = Settings(_env_file=empty_env, LLM_PROVIDER="groq", GROQ_API_KEY=None)

    brief_missing = TalentMarketBriefGenerator(
        settings=no_creds_settings,
        use_llm_narrative=True,
    ).generate(analytics=analytics, data_source="adzuna")
    assert brief_missing.metadata.narrative_mode == "deterministic_fallback"
    assert "Groq credentials are not configured" in (
        brief_missing.metadata.narrative_fallback_reason or ""
    )

    brief_err = TalentMarketBriefGenerator(
        narrative_model=_StructuredModelMock(RuntimeError("Simulated Groq timeout")),
        use_llm_narrative=True,
    ).generate(analytics=analytics, data_source="adzuna")
    assert brief_err.metadata.narrative_mode == "deterministic_fallback"
    assert "RuntimeError" in (brief_err.metadata.narrative_fallback_reason or "")
