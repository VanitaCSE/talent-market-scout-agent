"""Deterministic fixture demonstration of the MarketAnalyticsEngine (260 postings)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.analytics.engine import MarketAnalyticsEngine
from app.schemas.job import JobPosting


def main() -> int:
    """Run deterministic analytics demo over synthetic fixture postings."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    roles = ["Data Analyst", "Backend Engineer", "ML Engineer"]
    cities = ["Bengaluru", "Hyderabad", "Pune", "Remote"]
    domains = ["payments", "logistics", "healthcare", "fintech", "retail", "security", "analytics"]
    skill_texts = [
        "Python, SQL, PostgreSQL, Docker, Communication",
        "Python, AWS, Kubernetes, FastAPI",
        "SQL, Excel, Tableau, Data Analysis, Communication",
    ]

    fixtures: list[JobPosting] = []
    for idx in range(255):
        city = cities[idx % len(cities)]
        domain = domains[idx % len(domains)]
        disclosed = (idx % 2) == 0
        s_min = 900000 + (idx % 8) * 150000 if disclosed else None
        s_max = s_min + 350000 if s_min is not None else None
        fixtures.append(
            JobPosting(
                source="synthetic_demo",
                source_job_id=f"demo-{idx}",
                title=roles[idx % len(roles)],
                company=f"Fixture Corp {idx % 89}" if idx % 10 != 0 else None,
                city=city if city != "Remote" else None,
                location=f"{city}, India" if city != "Remote" else "Remote, India",
                description=(
                    f"Synthetic fixture {idx} supporting {domain} division squad-{idx % 17} "
                    f"track-{idx // 17} on platform initiative #{idx * 3}: {skill_texts[idx % len(skill_texts)]}."
                ),
                salary_min=s_min,
                salary_max=s_max,
                salary_currency="INR" if disclosed else None,
                salary_period="annual" if disclosed else None,
                salary_is_disclosed=disclosed,
                posted_at=now - timedelta(days=idx % 35),
                job_url=f"https://example.invalid/demo/{idx}",
            )
        )
    for dup_i in range(5):
        fixtures.append(fixtures[dup_i * 40].model_copy(update={"source_job_id": f"dup-{dup_i}"}))

    unchunked = MarketAnalyticsEngine(chunk_size=500).analyze(
        fixtures, expected_currency="INR", reference_now=now
    )
    chunked = MarketAnalyticsEngine(chunk_size=100).analyze(
        fixtures, expected_currency="INR", reference_now=now
    )

    print("Mode: SYNTHETIC DETERMINISTIC FIXTURES (NOT REAL MARKET DATA)")
    print(f"Total fixture postings: {chunked.counts.total_retrieved}")
    print(f"Chunks processed:       {chunked.metadata.chunks_processed}")
    print(f"Unique eligible demand: {chunked.counts.eligible_for_demand}")
    print(f"Duplicates excluded:    {chunked.counts.duplicate_excluded}")
    print(f"Demand by role:         {chunked.demand.by_role}")
    print(f"Top 5 skills:           {chunked.skills.top_skills[:5]}")
    if chunked.salary.groups:
        g = chunked.salary.groups[0]
        print(
            f"Salary ({g.currency}/{g.period}): count={g.posting_count}, "
            f"median={g.median_salary}, range={g.min_salary}-{g.max_salary}"
        )
    print(f"Chunked == Unchunked:   {chunked.demand == unchunked.demand and chunked.salary == unchunked.salary and chunked.skills == unchunked.skills}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
