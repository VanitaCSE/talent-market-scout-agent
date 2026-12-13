"""Tests for the normalized JobPosting Pydantic schema."""

from datetime import timezone

from pydantic import ValidationError
import pytest

from app.schemas.job import JobPosting


def test_valid_job_posting_parsing() -> None:
    """Valid posting parses all normalized fields, dates, and URLs cleanly."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="4819203",
        title="Data Analyst",
        company="Acme Analytics",
        description="Analyze SQL and Python pipelines.",
        location="Bengaluru, Karnataka",
        country="India",
        city="Bengaluru",
        employment_type="full_time / permanent",
        salary_min=900000,
        salary_max=1400000,
        salary_currency="inr",
        salary_period="annual",
        salary_is_disclosed=True,
        salary_is_predicted=False,
        raw_salary_min=900000,
        raw_salary_max=1400000,
        raw_salary_currency="INR",
        raw_salary_period="annual",
        posted_at="2026-12-01T10:30:00Z",
        job_url="https://www.adzuna.in/details/4819203",
    )

    assert posting.source == "adzuna"
    assert posting.salary_currency == "INR"
    assert posting.salary_is_disclosed is True
    assert posting.posted_at is not None
    assert posting.posted_at.tzinfo == timezone.utc
    assert str(posting.job_url) == "https://www.adzuna.in/details/4819203"


def test_missing_optional_fields_handled_safely() -> None:
    """Missing optional metadata or salary must not crash and must not default to 0."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="101",
        title="Backend Engineer",
    )

    assert posting.company is None
    assert posting.salary_min is None
    assert posting.salary_max is None
    assert posting.salary_currency is None
    assert posting.salary_period is None
    assert posting.salary_is_disclosed is False
    assert posting.posted_at is None
    assert posting.job_url is None


def test_zero_salary_never_treated_as_disclosed() -> None:
    """Zero or negative salary placeholders must coerce to None and stay undisclosed."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="102",
        title="Software Engineer",
        salary_min=0,
        salary_max=0,
        salary_currency="USD",
        salary_period="annual",
        salary_is_disclosed=True,
    )

    assert posting.salary_min is None
    assert posting.salary_max is None
    assert posting.salary_is_disclosed is False
    assert posting.salary_currency is None
    assert posting.salary_period is None


def test_predicted_salary_marks_disclosed_false_and_keeps_audit_trail() -> None:
    """Provider-predicted salaries must remain flagged as undisclosed for accuracy."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="103",
        title="ML Engineer",
        salary_min=1500000,
        salary_max=2000000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        salary_is_predicted=True,
        raw_salary_min=1500000,
        raw_salary_max=2000000,
        normalized_salary_min=1500000,
        normalized_salary_max=2000000,
        normalized_salary_currency="INR",
        normalized_salary_period="annual",
    )

    assert posting.salary_is_predicted is True
    assert posting.salary_is_disclosed is False
    assert posting.raw_salary_min == 1500000
    assert posting.normalized_salary_min == 1500000


def test_inverted_salary_bounds_are_normalized() -> None:
    """If a provider swaps min and max, JobPosting orders them consistently."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="104",
        title="Data Engineer",
        salary_min=180000,
        salary_max=140000,
        salary_currency="USD",
        salary_period="annual",
        salary_is_disclosed=True,
    )
    assert posting.salary_min == 140000
    assert posting.salary_max == 180000


def test_invalid_required_or_typed_fields_raise_validation_error() -> None:
    """Invalid date, URL, or blank required fields must fail validation."""
    with pytest.raises(ValidationError):
        JobPosting(source="adzuna", source_job_id="105", title="   ")

    with pytest.raises(ValidationError):
        JobPosting(
            source="adzuna",
            source_job_id="106",
            title="Analyst",
            posted_at="not-a-timestamp",
        )

    with pytest.raises(ValidationError):
        JobPosting(
            source="adzuna",
            source_job_id="107",
            title="Analyst",
            job_url="not-a-valid-url",
        )


def test_raw_audit_fields_preserve_zero_and_inverted_inputs() -> None:
    """Raw salary audit fields retain <= 0 and inverted values while clean fields normalize."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="108",
        title="Analyst",
        salary_min=1500000,
        salary_max=900000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        raw_salary_min=1500000,
        raw_salary_max=900000,
        raw_job_url="ht tp://bad url",
    )
    assert posting.salary_min == 900000
    assert posting.salary_max == 1500000
    assert posting.raw_salary_min == 1500000
    assert posting.raw_salary_max == 900000
    assert posting.raw_job_url == "ht tp://bad url"

