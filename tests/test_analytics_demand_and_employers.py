"""Deterministic tests for demand breakdown and conservative employer analytics."""

from datetime import datetime, timezone

from app.analytics.engine import MarketAnalyticsEngine
from app.schemas.job import JobPosting


def test_multiple_roles_locations_work_modes_and_employers() -> None:
    """Demand & employer analytics break down roles, locations, modes, and missing employers."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [
        JobPosting(
            source="fixture",
            source_job_id="d1",
            title="Data Analyst",
            company="Acme Labs",
            city="Bengaluru",
            location="Bengaluru, Karnataka",
            employment_type="full_time / permanent",
            description="Hybrid analytics role with SQL and Python.",
            posted_at=now,
            job_url="https://example.invalid/d1",
        ),
        JobPosting(
            source="fixture",
            source_job_id="d2",
            title="Data Analyst",
            company="Acme Labs.",
            city="Bengaluru",
            location="Bengaluru, Karnataka",
            employment_type="full_time / permanent",
            description="Remote SQL and Tableau analytics opening.",
            posted_at=now,
            job_url="https://example.invalid/d2",
        ),
        JobPosting(
            source="fixture",
            source_job_id="d3",
            title="Backend Engineer",
            company="Acme Health",
            city="Hyderabad",
            location="Hyderabad, Telangana",
            employment_type="contract",
            description="On-site Python and FastAPI engineering role.",
            posted_at=now,
            job_url="https://example.invalid/d3",
        ),
        JobPosting(
            source="fixture",
            source_job_id="d4",
            title="Backend Engineer",
            company=None,
            city="Bengaluru",
            location="Bengaluru, Karnataka",
            description="Build microservices with Docker and Kubernetes.",
            posted_at=now,
            job_url="https://example.invalid/d4",
        ),
    ]

    result = MarketAnalyticsEngine().analyze(postings, reference_now=now)
    assert result.demand.status == "available"
    assert result.demand.unique_eligible_count == 4
    assert result.demand.by_role == {"Backend Engineer": 2, "Data Analyst": 2}
    assert result.demand.by_location == {"Bengaluru": 3, "Hyderabad": 1}
    assert result.demand.by_work_mode["hybrid"] == 1
    assert result.demand.by_work_mode["remote"] == 1
    assert result.demand.by_work_mode["onsite"] == 1
    assert result.demand.by_work_mode["unspecified"] == 1

    # Conservative normalization merges "Acme Labs" and "Acme Labs." but NOT "Acme Health"
    assert result.employers.unique_known_employers == 2
    assert result.employers.unknown_employer_postings == 1
    assert result.employers.postings_per_employer["Acme Labs"] == 2
    assert result.employers.postings_per_employer["Acme Health"] == 1
    assert result.employers.postings_per_employer["Unknown"] == 1
