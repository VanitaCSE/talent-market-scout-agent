"""URL syntax, transport, and suspicious-pattern validation (without fetching URLs)."""

import ipaddress
import re
from urllib.parse import urlparse

from app.quality.models import QualityFlag
from app.schemas.job import JobPosting

# Job boards & major ATS platforms legitimately host listings for many employers.
KNOWN_AGGREGATOR_OR_ATS_DOMAINS: frozenset[str] = frozenset(
    {
        "adzuna.com",
        "adzuna.in",
        "adzuna.co.uk",
        "adzuna.de",
        "adzuna.fr",
        "adzuna.com.au",
        "indeed.com",
        "linkedin.com",
        "naukri.com",
        "glassdoor.com",
        "greenhouse.io",
        "lever.co",
        "myworkdayjobs.com",
        "workday.com",
        "ashbyhq.com",
        "smartrecruiters.com",
        "icims.com",
        "taleo.net",
    }
)

URL_SHORTENER_DOMAINS: frozenset[str] = frozenset(
    {
        "bit.ly",
        "tinyurl.com",
        "t.co",
        "goo.gl",
        "ow.ly",
        "rb.gy",
        "is.gd",
        "cutt.ly",
        "shorturl.at",
    }
)

_SUSPICIOUS_PATH_RE = re.compile(
    r"(verify[-_]?otp|bank[-_]?login|pay[-_]?registration|upi[-_]?pay|security[-_]?deposit)",
    re.IGNORECASE,
)


def _extract_root_domain(host: str) -> str:
    parts = [p for p in host.lower().strip(".").split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    if parts[-2] in {"co", "com", "org", "net", "gov", "ac"} and len(parts) >= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _is_ip_address(host: str) -> bool:
    cleaned = host.strip("[]")
    try:
        ipaddress.ip_address(cleaned)
        return True
    except ValueError:
        return False


def check_posting_url(
    posting: JobPosting,
    employer_website: str | None = None,
) -> list[QualityFlag]:
    """Validate posting URL format and flag suspicious patterns offline.

    Never performs network requests or treats HTTPS alone as proof of safety.
    """
    flags: list[QualityFlag] = []
    url_str = str(posting.job_url) if posting.job_url is not None else posting.raw_job_url

    if not url_str or not url_str.strip():
        flags.append(
            QualityFlag(
                code="MISSING_JOB_URL",
                category="url",
                severity="WARNING",
                score_delta=5,
                message="Original job URL is missing.",
            )
        )
        return flags

    cleaned = url_str.strip()
    if any(ch.isspace() for ch in cleaned):
        flags.append(
            QualityFlag(
                code="INVALID_JOB_URL",
                category="url",
                severity="WARNING",
                score_delta=15,
                message="Job URL contains whitespace and is malformed.",
            )
        )
        return flags

    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not host or ("." not in host and not _is_ip_address(host)):
        flags.append(
            QualityFlag(
                code="INVALID_JOB_URL",
                category="url",
                severity="WARNING",
                score_delta=15,
                message="Job URL is missing a valid http/https scheme or hostname.",
            )
        )
        return flags

    if parsed.scheme != "https":
        flags.append(
            QualityFlag(
                code="NON_HTTPS_URL",
                category="url",
                severity="WARNING",
                score_delta=5,
                message="Job URL uses unencrypted HTTP instead of HTTPS.",
            )
        )

    if "@" in parsed.netloc:
        flags.append(
            QualityFlag(
                code="SUSPICIOUS_URL_USERINFO",
                category="url",
                severity="HIGH",
                score_delta=30,
                message="Job URL contains '@' userinfo in host segment, a common phishing trick.",
            )
        )

    if _is_ip_address(host):
        flags.append(
            QualityFlag(
                code="SUSPICIOUS_URL_IP_HOST",
                category="url",
                severity="HIGH",
                score_delta=25,
                message="Job URL points directly to a raw IP address instead of a domain.",
            )
        )

    root_domain = _extract_root_domain(host)
    if host in URL_SHORTENER_DOMAINS or root_domain in URL_SHORTENER_DOMAINS:
        flags.append(
            QualityFlag(
                code="URL_SHORTENER_PATTERN",
                category="url",
                severity="WARNING",
                score_delta=15,
                message="Job URL uses a link shortener, obscuring the final destination.",
            )
        )

    if "xn--" in host or _SUSPICIOUS_PATH_RE.search(parsed.path + "?" + parsed.query):
        flags.append(
            QualityFlag(
                code="SUSPICIOUS_URL_PATTERN",
                category="url",
                severity="HIGH",
                score_delta=25,
                message="Job URL contains punycode or suspicious credential/payment path keywords.",
            )
        )

    if employer_website:
        emp_host = (urlparse(employer_website.strip()).hostname or employer_website.strip()).lower()
        emp_root = _extract_root_domain(emp_host)
        if (
            emp_root
            and root_domain not in KNOWN_AGGREGATOR_OR_ATS_DOMAINS
            and root_domain != emp_root
        ):
            flags.append(
                QualityFlag(
                    code="EMPLOYER_DOMAIN_MISMATCH",
                    category="url",
                    severity="WARNING",
                    score_delta=20,
                    message=(
                        f"Job URL domain '{root_domain}' does not match claimed employer "
                        f"website domain '{emp_root}'."
                    ),
                )
            )

    return flags
