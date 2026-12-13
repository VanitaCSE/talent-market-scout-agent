"""Deterministic tests for timezone-aware recency buckets and safe skill matching."""

from datetime import datetime, timedelta, timezone

from app.analytics.engine import MarketAnalyticsEngine
from app.schemas.job import JobPosting


def test_recency_buckets_recent_stale_missing_and_future_dates() -> None:
    """Recent, >30d stale, missing, and future dates are classified without distortion."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [
        JobPosting(
            source="fixture",
            source_job_id="r1",
            title="Analyst 1",
            company="Co 1",
            description="Python and SQL skills.",
            posted_at=now - timedelta(days=3),
            job_url="https://example.invalid/r1",
        ),  # <= 7d
        JobPosting(
            source="fixture",
            source_job_id="r2",
            title="Analyst 2",
            company="Co 2",
            description="SQL and Excel skills.",
            posted_at=now - timedelta(days=15),
            job_url="https://example.invalid/r2",
        ),  # 8-30d
        JobPosting(
            source="fixture",
            source_job_id="r3",
            title="Analyst 3",
            company="Co 3",
            description="Python and AWS skills.",
            posted_at=now - timedelta(days=60),
            job_url="https://example.invalid/r3",
        ),  # > 30d (stale)
        JobPosting(
            source="fixture",
            source_job_id="r4",
            title="Analyst 4",
            company="Co 4",
            description="Docker and Kubernetes skills.",
            posted_at=None,
            job_url="https://example.invalid/r4",
        ),  # missing date
        JobPosting(
            source="fixture",
            source_job_id="r5",
            title="Analyst 5",
            company="Co 5",
            description="React and Node.js skills.",
            posted_at=now + timedelta(days=5),
            job_url="https://example.invalid/r5",
        ),  # future date
    ]

    result = MarketAnalyticsEngine(stale_days=45).analyze(postings, reference_now=now)
    rec = result.recency
    assert rec.status == "available"
    assert rec.within_7_days == 1
    assert rec.days_8_to_30 == 1
    assert rec.within_30_days == 2
    assert rec.older_than_30_days == 1
    assert rec.missing_date == 1
    assert rec.future_dated == 1
    assert result.counts.stale_excluded == 1


def test_skill_extraction_word_boundaries_synonyms_and_false_positive_prevention() -> None:
    """Skills count once per posting; JavaScript != Java; 'excellent' != Excel."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [
        JobPosting(
            source="fixture",
            source_job_id="sk1",
            title="Full Stack Developer",
            company="WebCo",
            description=(
                "Use JavaScript, ReactJS, Node.js, Postgres, and K8s. "
                "JavaScript is mentioned twice alongside reactive programming and excellent culture."
            ),
            posted_at=now,
            job_url="https://example.invalid/sk1",
        ),
        JobPosting(
            source="fixture",
            source_job_id="sk2",
            title="Data Scientist",
            company="MLCo",
            description=(
                "Python, Python3, SQL, Machine Learning, Data Analysis, Microsoft Excel, "
                "and strong Communication skills. Also Docker and Amazon Web Services."
            ),
            posted_at=now,
            job_url="https://example.invalid/sk2",
        ),
    ]

    result = MarketAnalyticsEngine().analyze(postings, reference_now=now)
    skill_map = {s.skill: s for s in result.skills.skills}

    assert "JavaScript" in skill_map
    assert "Java" not in skill_map  # False-positive prevented!
    assert skill_map["JavaScript"].count == 1  # Counted once per posting
    assert skill_map["React"].count == 1
    assert skill_map["Node.js"].count == 1
    assert skill_map["PostgreSQL"].count == 1  # Postgres synonym merged
    assert skill_map["Kubernetes"].count == 1  # K8s synonym merged
    assert skill_map["Python"].count == 1  # Python + Python3 merged, max 1 per posting
    assert skill_map["Excel"].count == 1  # Matched 'Microsoft Excel', NOT 'excellent'
    assert skill_map["AWS"].count == 1  # Matched 'Amazon Web Services'
    assert skill_map["Machine Learning"].count == 1
    assert skill_map["Data Analysis"].count == 1
    assert skill_map["Communication"].count == 1


def test_ml_js_react_dot_js_aliases_and_no_html_false_positive() -> None:
    """ML maps to Machine Learning, JS to JavaScript, React.js to React; HTML/XML ignored."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    postings = [
        JobPosting(
            source="fixture",
            source_job_id="ml-1",
            title="Applied AI Engineer",
            company="ML Studio",
            description="Build ML models using React.js and JS. Also knows HTML and XML.",
            posted_at=now,
            job_url="https://example.invalid/ml-1",
        ),
        JobPosting(
            source="fixture",
            source_job_id="ml-2",
            title="Frontend Markup Specialist",
            company="HTML House",
            description="Author HTML, XML, and YAML templates cleanly.",
            posted_at=now,
            job_url="https://example.invalid/ml-2",
        ),
    ]
    result = MarketAnalyticsEngine().analyze(postings, reference_now=now)
    skill_map = {s.skill: s for s in result.skills.skills}
    assert skill_map["Machine Learning"].count == 1  # Only ml-1, NOT ml-2 (HTML/XML/YAML)
    assert skill_map["JavaScript"].count == 1
    assert skill_map["React"].count == 1
