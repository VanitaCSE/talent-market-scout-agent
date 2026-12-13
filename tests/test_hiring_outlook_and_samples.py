"""Tests for hiring outlook classifications and Joveo sample artifact deliverables."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.generator import classify_hiring_outlook
from app.schemas.job import JobPosting
from app.schemas.output import TalentMarketBrief

ROOT = Path(__file__).resolve().parent.parent


_UNSET = object()


def _posting(
    idx: int,
    now: datetime,
    days_old: int = 2,
    disclosed: bool = True,
    company: object = _UNSET,
) -> JobPosting:
    resolved_company = f"Employer {idx}" if company is _UNSET else company
    return JobPosting(
        source="mock_test",
        source_job_id=f"ho-{idx}",
        title="Data Analyst",
        company=resolved_company,  # type: ignore[arg-type]
        location="Bengaluru, India",
        description=f"Unique vacancy {idx} team {idx % 7}: Python SQL.",
        salary_min=1000000 if disclosed else None,
        salary_max=1400000 if disclosed else None,
        salary_currency="INR" if disclosed else None,
        salary_period="annual" if disclosed else None,
        salary_is_disclosed=disclosed,
        posted_at=now - timedelta(days=days_old),
        job_url=f"https://example.invalid/ho/{idx}",
    )


def test_hiring_outlook_categories_and_insufficient_evidence() -> None:
    """Covers Favourable, Competitive, Hard to fill, and conservative insufficient-data rules."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

    # 1. Zero postings -> Insufficient evidence (never Hard to fill or Favourable)
    zero_res = classify_hiring_outlook(MarketAnalyticsEngine().analyze([], reference_now=now))
    assert zero_res.rating == "Insufficient evidence"
    assert "\n" not in zero_res.explanation
    assert "insufficient" in zero_res.explanation.lower()

    # 2. Small sample (< 5) -> conservative Competitive / Hard to fill (never Favourable)
    small = [_posting(i, now, days_old=2, disclosed=True) for i in range(3)]
    small_res = classify_hiring_outlook(MarketAnalyticsEngine().analyze(small, reference_now=now))
    assert small_res.rating in {"Competitive", "Hard to fill"}
    assert small_res.rating != "Favourable"

    # 3. Favourable -> broad volume (18 postings across 18 known employers, fresh within 30d)
    fav_posts = [_posting(i, now, days_old=3, disclosed=True) for i in range(18)]
    fav_res = classify_hiring_outlook(MarketAnalyticsEngine().analyze(fav_posts, reference_now=now))
    assert fav_res.rating == "Favourable"
    assert "\n" not in fav_res.explanation

    # 4. Competitive -> moderate volume (8 postings across 8 employers, fresh)
    comp_posts = [_posting(i, now, days_old=4, disclosed=True) for i in range(8)]
    comp_res = classify_hiring_outlook(MarketAnalyticsEngine().analyze(comp_posts, reference_now=now))
    assert comp_res.rating == "Competitive"

    # 5. Hard to fill -> constrained sample with narrow employers & no salary disclosure
    hard_posts = [_posting(i, now, days_old=35, disclosed=False, company="Single Employer") for i in range(6)]
    hard_res = classify_hiring_outlook(MarketAnalyticsEngine().analyze(hard_posts, reference_now=now))
    assert hard_res.rating == "Hard to fill"
    assert "candidate supply unmeasured" in hard_res.explanation.lower()

    # 6. Contradictory signals: high count (18) + many employers, but 0 disclosed salaries -> NOT Favourable
    contradictory = [_posting(i, now, days_old=2, disclosed=False) for i in range(18)]
    cont_res = classify_hiring_outlook(MarketAnalyticsEngine().analyze(contradictory, reference_now=now))
    assert cont_res.rating != "Favourable"
    assert "candidate supply unmeasured" in cont_res.explanation.lower()

    # 7. High posting count with >50% unknown employers -> NOT Favourable
    unknown_heavy = [
        _posting(i, now, days_old=2, disclosed=True, company=None if i < 12 else f"Emp {i}")
        for i in range(18)
    ]
    unk_res = classify_hiring_outlook(MarketAnalyticsEngine().analyze(unknown_heavy, reference_now=now))
    assert unk_res.rating == "Competitive"
    assert "candidate supply unmeasured" in unk_res.explanation.lower()
    assert "insufficient" in zero_res.explanation.lower()
    assert "directional" in small_res.explanation.lower()


def test_joveo_sample_deliverables_exist_and_validate() -> None:
    """Verify samples/clear_data_analyst and samples/ambiguous_engineer_texas artifacts."""
    clear_dir = ROOT / "samples" / "clear_data_analyst"
    ambig_dir = ROOT / "samples" / "ambiguous_engineer_texas"

    for d in (clear_dir, ambig_dir):
        assert (d / "brief.json").is_file()
        assert (d / "brief.md").is_file()

    assert (clear_dir / "request_and_notes.md").is_file()
    assert (ambig_dir / "request_and_clarification.md").is_file()

    clear_brief = TalentMarketBrief.model_validate_json((clear_dir / "brief.json").read_text(encoding="utf-8"))
    clear_md = (clear_dir / "brief.md").read_text(encoding="utf-8")
    assert clear_brief.metadata.is_synthetic_data is True
    assert clear_brief.executive_summary.summary.count(".") >= 2
    assert clear_brief.recommendation_summary is not None
    assert clear_brief.recommendation_summary.suggested_job_title
    assert clear_brief.recommendation_summary.salary_band
    assert len(clear_brief.insights) >= 1
    assert all(ins.confidence in {"High", "Medium", "Low"} for ins in clear_brief.insights)
    assert clear_brief.hiring_outlook.rating in {"Favourable", "Competitive", "Hard to fill"}
    assert clear_brief.hiring_outlook.rating in clear_md
    assert "Bengaluru" in clear_brief.metadata.requested_location

    ambig_brief = TalentMarketBrief.model_validate_json((ambig_dir / "brief.json").read_text(encoding="utf-8"))
    ambig_md = (ambig_dir / "brief.md").read_text(encoding="utf-8")
    clarify_notes = (ambig_dir / "request_and_clarification.md").read_text(encoding="utf-8")
    assert ambig_brief.metadata.is_synthetic_data is True
    assert "Texas" in ambig_brief.metadata.requested_location
    assert "Texas" in ambig_md
    assert len(ambig_brief.run_notes.clarifying_questions) >= 1
    assert len(ambig_brief.run_notes.user_answers) >= 1
    assert "Actual LangGraph Clarification Questions Asked" in clarify_notes
    assert ambig_brief.hiring_outlook.rating in ambig_md
