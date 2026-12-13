"""Deterministic fixture demonstration of TalentMarketBrief generation and rendering."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.generator import TalentMarketBriefGenerator
from app.briefing.renderer import render_brief_json, render_brief_markdown
from app.quality.trust_assessor import JobTrustAssessor
from app.schemas.job import JobPosting


def _build_demo_postings(now: datetime) -> list[JobPosting]:
    """Create 32 deterministic synthetic fixture postings (NOT real market data)."""
    roles = ["Senior Python Engineer", "Data Analyst", "Backend Engineer"]
    cities = ["Bengaluru", "Hyderabad", "Pune", "Remote"]
    skill_pools = [
        "Python, FastAPI, PostgreSQL, Docker, AWS, Communication",
        "Python, SQL, Tableau, Data Analysis, Excel, Communication",
        "Python, AWS, Kubernetes, Django, PostgreSQL",
    ]
    postings: list[JobPosting] = []
    for idx in range(30):
        city = cities[idx % len(cities)]
        disclosed = (idx % 3) != 0
        s_min = 1200000 + (idx % 6) * 150000 if disclosed else None
        s_max = s_min + 450000 if s_min is not None else None
        postings.append(
            JobPosting(
                source="synthetic_demo",
                source_job_id=f"brief-demo-{idx}",
                title=roles[idx % len(roles)],
                company=f"Demo Org {idx % 17}" if idx % 9 != 0 else None,
                city=city if city != "Remote" else None,
                location=f"{city}, India" if city != "Remote" else "Remote, India",
                employment_type="full_time / permanent" if idx % 4 != 0 else "contract",
                description=(
                    f"Synthetic fixture {idx} division-{idx % 11} track-{idx // 11}: "
                    f"{skill_pools[idx % len(skill_pools)]}."
                ),
                salary_min=s_min,
                salary_max=s_max,
                salary_currency="INR" if disclosed else None,
                salary_period="annual" if disclosed else None,
                salary_is_disclosed=disclosed,
                posted_at=now - timedelta(days=idx % 28) if idx % 14 != 0 else None,
                job_url=f"https://example.invalid/brief-demo/{idx}",
            )
        )
    # Add 2 duplicates so quality exclusions appear transparently
    postings.append(postings[0].model_copy(update={"source_job_id": "brief-demo-dup-0"}))
    postings.append(postings[5].model_copy(update={"source_job_id": "brief-demo-dup-1"}))
    return postings


def main() -> int:
    """Run synthetic TalentMarketBrief demo and write JSON/Markdown to ignored outputs/."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    raw_postings = _build_demo_postings(now)

    assessor = JobTrustAssessor(expected_currency="INR")
    quality_batch = assessor.assess_batch(raw_postings, reference_now=now)
    analytics = MarketAnalyticsEngine(chunk_size=15).analyze(
        raw_postings,
        assessments=quality_batch.assessments,
        expected_currency="INR",
        reference_now=now,
    )

    eligible_demand_postings = [
        p for p, a in zip(raw_postings, quality_batch.assessments, strict=True) if a.eligibility.demand
    ]
    eligible_salary_postings = [
        p for p, a in zip(raw_postings, quality_batch.assessments, strict=True) if a.eligibility.salary
    ]

    brief = TalentMarketBriefGenerator(use_llm_narrative=False).generate(
        analytics=analytics,
        normalized_request={
            "job_role": "Python / Data Engineering",
            "location": "India (Multi-city + Remote)",
            "work_mode": "hybrid",
        },
        eligible_demand_postings=eligible_demand_postings,
        eligible_salary_postings=eligible_salary_postings,
        data_source="synthetic_demo",
        is_synthetic_data=True,
    )

    json_text = render_brief_json(brief)
    md_text = render_brief_markdown(brief)

    out_dir = ROOT / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "demo_market_brief.json"
    md_path = out_dir / "demo_market_brief.md"
    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")

    print("Mode: SYNTHETIC DETERMINISTIC FIXTURES (NOT REAL MARKET DATA)")
    print(f"Retrieved postings:     {brief.metadata.total_retrieved_postings}")
    print(f"Eligible postings:      {brief.metadata.unique_eligible_postings}")
    print(f"Confidence level:       {brief.data_quality_and_confidence.confidence.level} ({brief.data_quality_and_confidence.confidence.score}/100)")
    print(f"Narrative mode:         {brief.metadata.narrative_mode}")
    print(f"Evidence references:    {len(brief.evidence_references)}")
    print(f"Saved JSON report:      {json_path}")
    print(f"Saved Markdown report:  {md_path}")
    print("Limitations:")
    for lim in brief.data_quality_and_confidence.source_and_collection_limitations:
        print(f"  - {lim}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
