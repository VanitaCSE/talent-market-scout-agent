"""Tests for offline job URL validation and suspicious link checks."""

from app.quality.url_checks import check_posting_url
from app.schemas.job import JobPosting


def test_valid_https_url_passes_without_warnings() -> None:
    """Valid HTTPS aggregator URL produces zero URL warnings."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="u1",
        title="Data Analyst",
        job_url="https://www.adzuna.in/details/12345",
    )
    flags = check_posting_url(posting, employer_website="https://acme.example.com")
    assert flags == []


def test_invalid_raw_url_flagged() -> None:
    """Malformed raw_job_url triggers INVALID_JOB_URL warning."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="u2",
        title="Data Analyst",
        job_url=None,
        raw_job_url="ht tp://broken url",
    )
    flags = check_posting_url(posting)
    assert any(f.code == "INVALID_JOB_URL" for f in flags)


def test_suspicious_ip_and_userinfo_and_shortener_urls() -> None:
    """IP hosts, userinfo '@' tricks, and shorteners trigger distinct flags."""
    ip_posting = JobPosting(
        source="adzuna",
        source_job_id="u3",
        title="Data Analyst",
        job_url="https://192.168.10.25/apply",
    )
    assert any(f.code == "SUSPICIOUS_URL_IP_HOST" for f in check_posting_url(ip_posting))

    userinfo_posting = JobPosting(
        source="adzuna",
        source_job_id="u4",
        title="Data Analyst",
        raw_job_url="https://careers.google.com@phish.example.org/apply",
    )
    assert any(
        f.code == "SUSPICIOUS_URL_USERINFO" for f in check_posting_url(userinfo_posting)
    )

    short_posting = JobPosting(
        source="adzuna",
        source_job_id="u5",
        title="Data Analyst",
        job_url="https://bit.ly/fake-job-link",
    )
    assert any(
        f.code == "URL_SHORTENER_PATTERN" for f in check_posting_url(short_posting)
    )


def test_employer_domain_mismatch_flagged_when_non_aggregator() -> None:
    """Direct non-aggregator URL differing from claimed employer website is flagged."""
    posting = JobPosting(
        source="adzuna",
        source_job_id="u6",
        title="Software Engineer",
        company="Acme Corp",
        job_url="https://random-unrelated-site.example.org/jobs/1",
    )
    flags = check_posting_url(posting, employer_website="https://careers.acmecorp.com")
    assert any(f.code == "EMPLOYER_DOMAIN_MISMATCH" for f in flags)
