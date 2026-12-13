"""Tests proving 250+ posting scalability and chunked vs unchunked exact equivalence."""

from datetime import datetime, timedelta, timezone

from app.analytics.engine import MarketAnalyticsEngine
from app.schemas.job import JobPosting


def _build_synthetic_260_postings(now: datetime) -> list[JobPosting]:
    """Build 260 deterministic synthetic fixture postings (NOT real market data)."""
    roles = ["Data Analyst", "Backend Engineer", "ML Engineer", "DevOps Engineer"]
    cities = ["Bengaluru", "Hyderabad", "Pune", "Remote"]
    skills_pools = [
        "Python, SQL, PostgreSQL, Docker, Communication",
        "Python, AWS, Kubernetes, FastAPI, Docker",
        "Java, JavaScript, React, Node.js, AWS",
        "SQL, Excel, Tableau, Data Analysis, Communication",
    ]

    items: list[JobPosting] = []
    for idx in range(255):
        role = roles[idx % len(roles)]
        city = cities[idx % len(cities)]
        has_salary = (idx % 3) != 0
        salary_min = 800000 + (idx % 10) * 100000 if has_salary else None
        salary_max = salary_min + 400000 if salary_min is not None else None
        items.append(
            JobPosting(
                source="synthetic_fixture",
                source_job_id=f"syn-{idx}",
                title=role,
                company=f"Fixture Employer {idx % 67}",
                city=city if city != "Remote" else None,
                location=f"{city}, India" if city != "Remote" else "Remote, India",
                employment_type="full_time / permanent" if idx % 2 == 0 else "contract",
                description=(
                    f"Synthetic fixture {idx} for department team-{idx % 13} project-{idx // 13}: "
                    f"requires {skills_pools[idx % len(skills_pools)]}."
                ),
                salary_min=salary_min,
                salary_max=salary_max,
                salary_currency="INR" if has_salary else None,
                salary_period="annual" if has_salary else None,
                salary_is_disclosed=has_salary,
                posted_at=now - timedelta(days=(idx % 40)),
                job_url=f"https://example.invalid/fixtures/syn-{idx}",
            )
        )

    # Add 5 cross-boundary duplicates (total 260 postings)
    for dup_i in range(5):
        items.append(
            items[dup_i * 50].model_copy(update={"source_job_id": f"syn-dup-{dup_i}"})
        )
    return items


def test_260_postings_chunked_equals_unchunked_exactly() -> None:
    """[SYNTHETIC FIXTURES] Chunked (37, 100) and unchunked (500) produce identical metrics."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = _build_synthetic_260_postings(now)
    assert len(postings) == 260

    unchunked = MarketAnalyticsEngine(chunk_size=500).analyze(
        postings, expected_currency="INR", reference_now=now
    )
    chunked_100 = MarketAnalyticsEngine(chunk_size=100).analyze(
        postings, expected_currency="INR", reference_now=now
    )
    chunked_37 = MarketAnalyticsEngine(chunk_size=37).analyze(
        postings, expected_currency="INR", reference_now=now
    )

    assert unchunked.metadata.chunks_processed == 1
    assert chunked_100.metadata.chunks_processed == 3
    assert chunked_37.metadata.chunks_processed == 8
    assert unchunked.counts.total_retrieved == 260
    assert unchunked.counts.duplicate_excluded == 5
    assert unchunked.counts.eligible_for_demand == 255

    # Every analytical section must match identically regardless of chunk_size
    for field in ("counts", "demand", "salary", "skills", "employers", "recency"):
        assert getattr(chunked_100, field) == getattr(unchunked, field)
        assert getattr(chunked_37, field) == getattr(unchunked, field)
