"""Tests for exact, cross-provider, and non-duplicate preservation rules."""

from app.quality.duplicate_checks import detect_duplicates
from app.schemas.job import JobPosting


def test_exact_duplicate_url_grouped() -> None:
    """Postings sharing canonical URL (ignoring UTM params) collapse into one duplicate group."""
    p1 = JobPosting(
        source="adzuna",
        source_job_id="d1",
        title="Data Analyst",
        company="FinCorp",
        location="Bengaluru",
        job_url="https://www.adzuna.in/details/9001?utm_source=feed",
    )
    p2 = JobPosting(
        source="adzuna",
        source_job_id="d2",
        title="Data Analyst",
        company="FinCorp",
        location="Bengaluru",
        salary_min=1000000,
        salary_max=1400000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        job_url="https://www.adzuna.in/details/9001",
    )
    res = detect_duplicates([p1, p2])
    assert len(res.groups) == 1
    # p2 has disclosed salary so it becomes canonical; p1 (index 0) is marked duplicate
    assert 0 in res.duplicate_map
    assert 1 not in res.duplicate_map


def test_cross_provider_duplicate_detected_and_preserved() -> None:
    """Same role at same company & location with matching description across providers."""
    desc = (
        "Build ETL pipelines in Python, SQL, and dbt for analytics teams in Bengaluru. "
        "Collaborate with product managers on KPI dashboards."
    )
    p1 = JobPosting(
        source="adzuna",
        source_job_id="az-10",
        title="Senior Data Analyst",
        company="CloudScale",
        city="Bengaluru",
        location="Bengaluru, Karnataka",
        description=desc,
        job_url="https://www.adzuna.in/details/az-10",
    )
    p2 = JobPosting(
        source="future_provider",
        source_job_id="fp-88",
        title="Senior Data Analyst",
        company="CloudScale",
        city="Bengaluru",
        location="Bengaluru",
        description=desc,
        job_url="https://jobs.futureprovider.example/fp-88",
    )
    res = detect_duplicates([p1, p2])
    assert len(res.groups) == 1
    assert len(res.duplicate_map) == 1


def test_similar_titles_genuinely_different_vacancies_not_merged() -> None:
    """Different companies, locations, or distinct teams must NOT be treated as duplicates."""
    p1 = JobPosting(
        source="adzuna",
        source_job_id="v1",
        title="Data Analyst",
        company="Alpha Labs",
        city="Bengaluru",
        description="Analyze retail supply chain metrics using SQL, PowerBI, and Python forecasting.",
        job_url="https://www.adzuna.in/details/v1",
    )
    p2 = JobPosting(
        source="adzuna",
        source_job_id="v2",
        title="Data Analyst",
        company="Beta Health",
        city="Bengaluru",
        description="Analyze clinical trial datasets using R, SQL, and biostatistics models.",
        job_url="https://www.adzuna.in/details/v2",
    )
    p3 = JobPosting(
        source="adzuna",
        source_job_id="v3",
        title="Data Analyst",
        company="Alpha Labs",
        city="Hyderabad",
        description="Analyze retail supply chain metrics using SQL, PowerBI, and Python forecasting.",
        job_url="https://www.adzuna.in/details/v3",
    )
    p4 = JobPosting(
        source="adzuna",
        source_job_id="v4",
        title="Data Analyst",
        company="Alpha Labs",
        city="Bengaluru",
        description="Support fraud risk modeling, chargeback detection, and real-time Kafka alerting.",
        job_url="https://www.adzuna.in/details/v4",
    )

    res = detect_duplicates([p1, p2, p3, p4])
    assert res.groups == []
    assert res.duplicate_map == {}
