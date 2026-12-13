"""Tests for provenance, content, salary, and freshness quality rules."""

from datetime import datetime, timedelta, timezone

from app.quality.content_checks import (
    check_content,
    check_freshness,
    check_provenance,
    check_salary,
)
from app.schemas.job import JobPosting


def test_missing_employer_and_missing_description_are_warnings_not_fraud() -> None:
    """Missing employer or description creates WARNING flags without HIGH fraud signals."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="c1",
        title="Data Analyst",
        company=None,
        description=None,
    )
    flags = check_content(posting)
    codes = {f.code for f in flags}
    assert "MISSING_EMPLOYER" in codes
    assert "MISSING_DESCRIPTION" in codes
    assert all(f.severity != "HIGH" for f in flags)


def test_suspicious_payment_and_otp_requests_flagged_high() -> None:
    """Payment/deposit fees and OTP/password requests produce HIGH severity flags."""
    pay_posting = JobPosting(
        source="adzuna",
        source_job_id="c2",
        title="Remote Coordinator",
        company="QuickHire",
        description="Applicants must pay a refundable registration fee of 2000 INR via UPI payment.",
    )
    pay_flags = check_content(pay_posting)
    assert any(
        f.code == "PAYMENT_REQUEST_SIGNAL" and f.severity == "HIGH" for f in pay_flags
    )

    otp_posting = JobPosting(
        source="adzuna",
        source_job_id="c3",
        title="Support Associate",
        company="Unknown",
        description="During onboarding please share your OTP and bank password for verification.",
    )
    otp_flags = check_content(otp_posting)
    assert any(
        f.code == "CREDENTIAL_REQUEST_SIGNAL" and f.severity == "HIGH"
        for f in otp_flags
    )


def test_salary_checks_detect_missing_zero_inverted_and_predicted() -> None:
    """Salary checks distinguish missing, raw <= 0, raw min > max, and predicted salaries."""
    missing = JobPosting(source="adzuna", source_job_id="s1", title="Analyst")
    assert [f.code for f in check_salary(missing)] == ["MISSING_SALARY"]

    zero_raw = JobPosting(
        source="adzuna",
        source_job_id="s2",
        title="Analyst",
        raw_salary_min=0,
        raw_salary_max=-100,
    )
    assert any(f.code == "NON_POSITIVE_SALARY" for f in check_salary(zero_raw))

    inverted = JobPosting(
        source="adzuna",
        source_job_id="s3",
        title="Analyst",
        salary_min=1500000,
        salary_max=900000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        raw_salary_min=1500000,
        raw_salary_max=900000,
    )
    assert any(f.code == "INVERTED_SALARY_RANGE" for f in check_salary(inverted))

    predicted = JobPosting(
        source="adzuna",
        source_job_id="s4",
        title="Analyst",
        salary_min=800000,
        salary_max=1000000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_predicted=True,
        salary_is_disclosed=False,
        raw_salary_min=800000,
        raw_salary_max=1000000,
    )
    assert any(f.code == "PREDICTED_SALARY" for f in check_salary(predicted))


def test_freshness_checks_old_and_future_postings() -> None:
    """Stale and future posting dates are flagged cleanly using reference_now."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

    old_posting = JobPosting(
        source="adzuna",
        source_job_id="f1",
        title="Analyst",
        posted_at=now - timedelta(days=60),
    )
    old_flags = check_freshness(old_posting, stale_days=45, reference_now=now)
    assert any(f.code == "STALE_POSTING" and f.severity == "INFO" for f in old_flags)

    future_posting = JobPosting(
        source="adzuna",
        source_job_id="f2",
        title="Analyst",
        posted_at=now + timedelta(days=5),
    )
    future_flags = check_freshness(future_posting, stale_days=45, reference_now=now)
    assert any(f.code == "FUTURE_POSTING_DATE" for f in future_flags)


def test_provenance_never_claims_provider_verified_employer() -> None:
    """Provenance keeps employer_verified_by_provider=False explicitly."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="p1",
        title="Analyst",
        company="Acme",
        job_url="https://www.adzuna.in/details/p1",
    )
    prov, flags = check_provenance(posting)
    assert prov.employer_verified_by_provider is False
    assert any(f.code == "UNVERIFIED_EMPLOYER_LIMITATION" for f in flags)
