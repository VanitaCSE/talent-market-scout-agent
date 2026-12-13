"""Explainable rules for provenance, employer/content, salary, and freshness checks."""

from datetime import datetime, timedelta, timezone
import re

from app.quality.models import ProvenanceRecord, QualityFlag
from app.schemas.job import JobPosting

# Plausible annual salary bounds per currency (broad enough to cover entry to executive)
ANNUAL_SALARY_BOUNDS: dict[str, tuple[float, float]] = {
    "INR": (50_000.0, 100_000_000.0),
    "USD": (10_000.0, 5_000_000.0),
    "GBP": (8_000.0, 4_000_000.0),
    "EUR": (8_000.0, 4_000_000.0),
    "CAD": (12_000.0, 5_000_000.0),
    "AUD": (15_000.0, 5_000_000.0),
    "SGD": (12_000.0, 5_000_000.0),
}

_PAYMENT_SIGNAL_RE = re.compile(
    r"\b("
    r"registration\s+fee|training\s+fee|processing\s+fee|security\s+deposit|"
    r"refundable\s+deposit|pay\s+to\s+apply|upfront\s+fee|upi\s+payment|"
    r"send\s+money|bank\s+account\s+details|credit\s+card\s+details|"
    r"debit\s+card\s+details|cvv\s+number"
    r")\b",
    re.IGNORECASE,
)

_CREDENTIAL_SIGNAL_RE = re.compile(
    r"\b("
    r"share\s+(?:your\s+)?otp|send\s+(?:your\s+)?otp|provide\s+(?:your\s+)?otp|"
    r"aadhaar\s+otp|bank\s+password|atm\s+pin|provide\s+(?:your\s+)?password|"
    r"share\s+(?:your\s+)?password|login\s+credentials|netbanking\s+password"
    r")\b",
    re.IGNORECASE,
)

_IMPLAUSIBLE_CLAIM_RE = re.compile(
    r"\b("
    r"earn\s+[\$₹£€]?\s*\d{4,}\s+per\s+day|guaranteed\s+income\s+no\s+interview|"
    r"100%\s+guaranteed\s+job\s+with\s+fee|work\s+1\s+hour\s+daily\s+earn"
    r")\b",
    re.IGNORECASE,
)

_EXPIRED_CUE_RE = re.compile(
    r"\b("
    r"position\s+is\s+closed|no\s+longer\s+accepting\s+applications|"
    r"this\s+job\s+has\s+expired|vacancy\s+closed"
    r")\b",
    re.IGNORECASE,
)

_SENIOR_TITLE_RE = re.compile(r"\b(senior|sr\.?|principal|staff|lead|director)\b", re.IGNORECASE)
_FRESHER_DESC_RE = re.compile(
    r"\b(0\s+years\s+experience|freshers\s+only|no\s+experience\s+required)\b",
    re.IGNORECASE,
)


def check_provenance(posting: JobPosting) -> tuple[ProvenanceRecord, list[QualityFlag]]:
    """Verify source attribution, IDs, URL presence, and retrieval timestamps."""
    flags: list[QualityFlag] = []
    has_source = bool(posting.source.strip())
    has_id = bool(posting.source_job_id.strip())
    has_url = posting.job_url is not None or bool((posting.raw_job_url or "").strip())
    has_retrieved_at = posting.retrieved_at is not None

    provenance = ProvenanceRecord(
        source=posting.source,
        source_job_id=posting.source_job_id,
        has_source=has_source,
        has_source_job_id=has_id,
        has_job_url=has_url,
        has_retrieved_at=has_retrieved_at,
        employer_verified_by_provider=False,
    )

    flags.append(
        QualityFlag(
            code="UNVERIFIED_EMPLOYER_LIMITATION",
            category="provenance",
            severity="INFO",
            score_delta=0,
            message=(
                f"Provider '{posting.source}' aggregates listings and does not guarantee "
                "independent verification of every employer."
            ),
        )
    )
    return provenance, flags


def check_content(
    posting: JobPosting,
    repeated_description_count: int = 1,
) -> list[QualityFlag]:
    """Assess employer metadata, description quality, and suspicious content signals."""
    flags: list[QualityFlag] = []

    if not posting.company:
        flags.append(
            QualityFlag(
                code="MISSING_EMPLOYER",
                category="content",
                severity="WARNING",
                score_delta=10,
                message="Employer name is missing; listing quality is limited.",
            )
        )

    desc = (posting.description or "").strip()
    if not desc:
        flags.append(
            QualityFlag(
                code="MISSING_DESCRIPTION",
                category="content",
                severity="WARNING",
                score_delta=10,
                message="Job description is empty or missing.",
            )
        )
    elif len(desc) < 40:
        flags.append(
            QualityFlag(
                code="VERY_SHORT_DESCRIPTION",
                category="content",
                severity="WARNING",
                score_delta=8,
                message="Job description is unusually short (< 40 characters).",
            )
        )

    if repeated_description_count >= 3:
        flags.append(
            QualityFlag(
                code="REPEATED_GENERIC_DESCRIPTION",
                category="content",
                severity="WARNING",
                score_delta=10,
                message=(
                    f"Identical generic description appeared {repeated_description_count} times "
                    "across the batch."
                ),
            )
        )

    combined_text = f"{posting.title}\n{desc}"
    if _PAYMENT_SIGNAL_RE.search(combined_text):
        flags.append(
            QualityFlag(
                code="PAYMENT_REQUEST_SIGNAL",
                category="content",
                severity="HIGH",
                score_delta=45,
                message="Description contains a suspicious request for fees, deposits, or payment details.",
            )
        )

    if _CREDENTIAL_SIGNAL_RE.search(combined_text):
        flags.append(
            QualityFlag(
                code="CREDENTIAL_REQUEST_SIGNAL",
                category="content",
                severity="HIGH",
                score_delta=50,
                message="Description requests OTPs, passwords, or sensitive security credentials.",
            )
        )

    if _IMPLAUSIBLE_CLAIM_RE.search(combined_text):
        flags.append(
            QualityFlag(
                code="IMPLAUSIBLE_JOB_CLAIM",
                category="content",
                severity="HIGH",
                score_delta=30,
                message="Posting makes implausible compensation or guaranteed-offer claims.",
            )
        )

    if _SENIOR_TITLE_RE.search(posting.title) and desc and _FRESHER_DESC_RE.search(desc):
        flags.append(
            QualityFlag(
                code="TITLE_DESCRIPTION_MISMATCH",
                category="content",
                severity="WARNING",
                score_delta=15,
                message="Senior job title contradicts entry-level/no-experience description text.",
            )
        )

    return flags


def check_salary(
    posting: JobPosting,
    expected_currency: str | None = None,
) -> list[QualityFlag]:
    """Validate salary presence, sign/range validity, period, currency, and predicted status."""
    flags: list[QualityFlag] = []

    has_raw = posting.raw_salary_min is not None or posting.raw_salary_max is not None
    has_clean = posting.salary_min is not None or posting.salary_max is not None

    if not has_raw and not has_clean:
        flags.append(
            QualityFlag(
                code="MISSING_SALARY",
                category="salary",
                severity="INFO",
                score_delta=0,
                message="Salary is not disclosed on this posting.",
            )
        )
        return flags

    if (posting.raw_salary_min is not None and posting.raw_salary_min <= 0) or (
        posting.raw_salary_max is not None and posting.raw_salary_max <= 0
    ):
        flags.append(
            QualityFlag(
                code="NON_POSITIVE_SALARY",
                category="salary",
                severity="WARNING",
                score_delta=10,
                message="Raw salary contains zero or negative values; excluded from salary analysis.",
            )
        )

    if (
        posting.raw_salary_min is not None
        and posting.raw_salary_max is not None
        and posting.raw_salary_min > posting.raw_salary_max
    ):
        flags.append(
            QualityFlag(
                code="INVERTED_SALARY_RANGE",
                category="salary",
                severity="WARNING",
                score_delta=10,
                message="Minimum raw salary exceeds maximum raw salary.",
            )
        )

    if posting.salary_is_predicted:
        flags.append(
            QualityFlag(
                code="PREDICTED_SALARY",
                category="salary",
                severity="INFO",
                score_delta=0,
                message="Salary figure is provider-estimated (not employer-disclosed).",
            )
        )

    if has_clean:
        if posting.salary_period in (None, "unknown"):
            flags.append(
                QualityFlag(
                    code="MISSING_SALARY_PERIOD",
                    category="salary",
                    severity="WARNING",
                    score_delta=5,
                    message="Salary period is missing or unsupported.",
                )
            )
        if not posting.salary_currency:
            flags.append(
                QualityFlag(
                    code="MISSING_SALARY_CURRENCY",
                    category="salary",
                    severity="WARNING",
                    score_delta=5,
                    message="Salary currency is missing.",
                )
            )
        elif expected_currency and posting.salary_currency != expected_currency.upper():
            flags.append(
                QualityFlag(
                    code="CURRENCY_MISMATCH",
                    category="salary",
                    severity="WARNING",
                    score_delta=5,
                    message=(
                        f"Salary currency '{posting.salary_currency}' differs from expected "
                        f"'{expected_currency.upper()}'."
                    ),
                )
            )

        if posting.salary_period == "annual" and posting.salary_currency in ANNUAL_SALARY_BOUNDS:
            low_bound, high_bound = ANNUAL_SALARY_BOUNDS[posting.salary_currency]
            values = [v for v in (posting.salary_min, posting.salary_max) if v is not None]
            if any(v < low_bound or v > high_bound for v in values):
                flags.append(
                    QualityFlag(
                        code="IMPLAUSIBLE_SALARY",
                        category="salary",
                        severity="WARNING",
                        score_delta=15,
                        message=(
                            f"Annual salary falls outside plausible bounds for "
                            f"{posting.salary_currency}."
                        ),
                    )
                )

    return flags


def check_freshness(
    posting: JobPosting,
    stale_days: int = 45,
    reference_now: datetime | None = None,
) -> list[QualityFlag]:
    """Validate posting date presence, future timestamps, staleness, and expiry cues."""
    flags: list[QualityFlag] = []
    now = reference_now or datetime.now(timezone.utc)

    if posting.posted_at is None:
        if posting.raw_posted_at:
            flags.append(
                QualityFlag(
                    code="INVALID_POSTING_DATE",
                    category="freshness",
                    severity="WARNING",
                    score_delta=8,
                    message=f"Posting date '{posting.raw_posted_at}' could not be parsed.",
                )
            )
        else:
            flags.append(
                QualityFlag(
                    code="MISSING_POSTING_DATE",
                    category="freshness",
                    severity="INFO",
                    score_delta=5,
                    message="Posting date is missing.",
                )
            )
    else:
        if posting.posted_at > now + timedelta(hours=24):
            flags.append(
                QualityFlag(
                    code="FUTURE_POSTING_DATE",
                    category="freshness",
                    severity="WARNING",
                    score_delta=15,
                    message="Posting timestamp is more than 24 hours in the future.",
                )
            )
        elif (now - posting.posted_at).days > stale_days:
            age_days = (now - posting.posted_at).days
            flags.append(
                QualityFlag(
                    code="STALE_POSTING",
                    category="freshness",
                    severity="INFO",
                    score_delta=5,
                    message=(
                        f"Posting is {age_days} days old (exceeds {stale_days}-day freshness threshold)."
                    ),
                )
            )

    combined = f"{posting.title}\n{posting.description or ''}"
    if _EXPIRED_CUE_RE.search(combined):
        flags.append(
            QualityFlag(
                code="POTENTIALLY_EXPIRED_POSTING",
                category="freshness",
                severity="WARNING",
                score_delta=10,
                message="Posting text indicates the vacancy may already be closed or expired.",
            )
        )

    return flags
