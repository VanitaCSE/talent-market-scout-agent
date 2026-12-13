"""Transparent risk assessment and market-analysis eligibility policy."""

from collections import Counter
from datetime import datetime, timezone

from app.quality.content_checks import (
    check_content,
    check_freshness,
    check_provenance,
    check_salary,
)
from app.quality.duplicate_checks import (
    description_fingerprint,
    detect_duplicates,
    posting_identifier,
)
from app.quality.models import (
    AnalysisEligibility,
    BatchQualityReport,
    JobQualityAssessment,
    QualityFlag,
    QualityStatus,
    RiskLevel,
)
from app.quality.relevance_checks import check_relevance
from app.quality.url_checks import check_posting_url
from app.schemas.job import JobPosting

_BLOCKING_SALARY_CODES = frozenset(
    {
        "MISSING_SALARY",
        "NON_POSITIVE_SALARY",
        "INVERTED_SALARY_RANGE",
        "PREDICTED_SALARY",
        "MISSING_SALARY_PERIOD",
        "MISSING_SALARY_CURRENCY",
        "CURRENCY_MISMATCH",
        "IMPLAUSIBLE_SALARY",
    }
)


class JobTrustAssessor:
    """Evaluates posting quality, duplicates, risk level, and analysis eligibility."""

    def __init__(
        self,
        stale_days: int = 45,
        exclude_stale_from_analysis: bool = True,
        expected_currency: str | None = None,
        target_role: str | None = None,
        title_variants: list[str] | None = None,
        target_location: str | None = None,
        target_country: str | None = None,
    ) -> None:
        self.stale_days = stale_days
        self.exclude_stale_from_analysis = exclude_stale_from_analysis
        self.expected_currency = expected_currency
        self.target_role = target_role
        self.title_variants = list(title_variants or [])
        self.target_location = target_location
        self.target_country = target_country

    def assess_batch(
        self,
        postings: list[JobPosting],
        employer_websites: dict[str, str] | None = None,
        reference_now: datetime | None = None,
    ) -> BatchQualityReport:
        """Assess every posting in a batch and compute duplicate clusters & eligibility."""
        now = reference_now or datetime.now(timezone.utc)
        dup_result = detect_duplicates(postings)

        # Count identical substantial descriptions (across non-duplicate or all items)
        fp_counts: Counter[str] = Counter()
        for posting in postings:
            fp = description_fingerprint(posting.description)
            if fp:
                fp_counts[fp] += 1

        assessments: list[JobQualityAssessment] = []
        for idx, posting in enumerate(postings):
            pid = posting_identifier(posting, idx)
            provenance, prov_flags = check_provenance(posting)

            emp_site = None
            if employer_websites and posting.company:
                emp_site = employer_websites.get(posting.company.strip().lower())

            url_flags = check_posting_url(posting, employer_website=emp_site)

            fp = description_fingerprint(posting.description)
            rep_count = fp_counts[fp] if fp else 1
            content_flags = check_content(posting, repeated_description_count=rep_count)
            salary_flags = check_salary(posting, expected_currency=self.expected_currency)
            freshness_flags = check_freshness(
                posting, stale_days=self.stale_days, reference_now=now
            )
            relevance_flags = check_relevance(
                posting,
                target_role=self.target_role,
                title_variants=self.title_variants,
                target_location=self.target_location,
                target_country=self.target_country,
            )

            is_dup = idx in dup_result.duplicate_map
            dup_group_id = dup_result.duplicate_map.get(idx)
            dup_flags: list[QualityFlag] = []
            if is_dup:
                dup_flags.append(
                    QualityFlag(
                        code="DUPLICATE_POSTING",
                        category="duplicate",
                        severity="INFO",
                        score_delta=0,
                        message=dup_result.reasons[idx],
                    )
                )

            all_flags = (
                prov_flags
                + url_flags
                + content_flags
                + salary_flags
                + freshness_flags
                + relevance_flags
                + dup_flags
            )
            risk_score = min(100, sum(flag.score_delta for flag in all_flags))
            risk_level = self._derive_risk_level(all_flags, risk_score)
            quality_status = self._derive_quality_status(all_flags, is_dup, risk_level)
            eligibility = self._derive_eligibility(
                posting=posting,
                flags=all_flags,
                is_duplicate=is_dup,
                risk_level=risk_level,
            )

            reasons = [
                f.message for f in all_flags if f.severity in {"WARNING", "HIGH"}
            ] or [
                f.message
                for f in all_flags
                if f.code in {"DUPLICATE_POSTING", "IRRELEVANT_ROLE", "LOCATION_MISMATCH"}
            ]

            assessments.append(
                JobQualityAssessment(
                    posting_id=pid,
                    quality_status=quality_status,
                    risk_level=risk_level,
                    risk_score=risk_score,
                    quality_flags=all_flags,
                    reasons=reasons,
                    provenance=provenance,
                    is_duplicate=is_dup,
                    duplicate_group_id=dup_group_id,
                    eligibility=eligibility,
                    eligible_for_market_analysis=(
                        eligibility.demand or eligibility.salary or eligibility.skills
                    ),
                    assessment_timestamp=now,
                )
            )

        return BatchQualityReport(
            total_assessed=len(assessments),
            eligible_for_demand=sum(1 for a in assessments if a.eligibility.demand),
            eligible_for_salary=sum(1 for a in assessments if a.eligibility.salary),
            eligible_for_skills=sum(1 for a in assessments if a.eligibility.skills),
            duplicate_count=sum(1 for a in assessments if a.is_duplicate),
            stale_count=sum(1 for a in assessments if a.quality_status == "STALE"),
            high_risk_or_review_count=sum(
                1 for a in assessments if a.risk_level in {"HIGH", "REVIEW_REQUIRED"}
            ),
            irrelevant_count=sum(1 for a in assessments if a.quality_status == "IRRELEVANT"),
            assessments=assessments,
            duplicate_groups=dup_result.groups,
        )

    def assess_one(
        self,
        posting: JobPosting,
        employer_website: str | None = None,
        reference_now: datetime | None = None,
    ) -> JobQualityAssessment:
        """Convenience wrapper for assessing a single posting."""
        websites = (
            {posting.company.strip().lower(): employer_website}
            if employer_website and posting.company
            else None
        )
        return self.assess_batch(
            [posting], employer_websites=websites, reference_now=reference_now
        ).assessments[0]

    @staticmethod
    def _derive_risk_level(flags: list[QualityFlag], risk_score: int) -> RiskLevel:
        high_signals = sum(1 for f in flags if f.severity == "HIGH")
        if high_signals >= 2 or risk_score >= 60:
            return "HIGH"
        if high_signals == 1 or risk_score >= 35:
            return "REVIEW_REQUIRED"
        if risk_score >= 15:
            return "MEDIUM"
        return "LOW"

    @staticmethod
    def _derive_quality_status(
        flags: list[QualityFlag],
        is_duplicate: bool,
        risk_level: RiskLevel,
    ) -> QualityStatus:
        if is_duplicate:
            return "DUPLICATE"
        if risk_level in {"HIGH", "REVIEW_REQUIRED"}:
            return "SUSPICIOUS"
        codes = {f.code for f in flags}
        if "IRRELEVANT_ROLE" in codes or "LOCATION_MISMATCH" in codes:
            return "IRRELEVANT"
        if "STALE_POSTING" in codes or "POTENTIALLY_EXPIRED_POSTING" in codes:
            return "STALE"
        if any(f.severity == "WARNING" for f in flags):
            return "PARTIAL"
        return "VALID"

    def _derive_eligibility(
        self,
        posting: JobPosting,
        flags: list[QualityFlag],
        is_duplicate: bool,
        risk_level: RiskLevel,
    ) -> AnalysisEligibility:
        codes = {f.code for f in flags}
        exclusion_reasons: list[str] = []
        limitations: list[str] = []

        if "MISSING_EMPLOYER" in codes:
            limitations.append("Employer name is missing; employer attribution incomplete.")
        if "UNVERIFIED_EMPLOYER_LIMITATION" in codes:
            limitations.append("Employer legitimacy not independently verified by provider.")

        if is_duplicate:
            exclusion_reasons.append("Excluded from counts: duplicate of canonical posting.")
            return AnalysisEligibility(
                demand=False,
                salary=False,
                skills=False,
                exclusion_reasons=exclusion_reasons,
                limitations=limitations,
            )

        if risk_level in {"HIGH", "REVIEW_REQUIRED"}:
            exclusion_reasons.append(
                f"Excluded pending human review: risk_level={risk_level}."
            )
            return AnalysisEligibility(
                demand=False,
                salary=False,
                skills=False,
                exclusion_reasons=exclusion_reasons,
                limitations=limitations,
            )

        is_stale = "STALE_POSTING" in codes or "POTENTIALLY_EXPIRED_POSTING" in codes
        if is_stale and self.exclude_stale_from_analysis:
            exclusion_reasons.append("Excluded from active market metrics: stale/expired posting.")
            return AnalysisEligibility(
                demand=False,
                salary=False,
                skills=False,
                exclusion_reasons=exclusion_reasons,
                limitations=limitations,
            )

        relevance_flags = [f for f in flags if f.category == "relevance"]
        if relevance_flags:
            for rf in relevance_flags:
                exclusion_reasons.append(f"Excluded as irrelevant: {rf.message}")
            return AnalysisEligibility(
                demand=False,
                salary=False,
                skills=False,
                exclusion_reasons=exclusion_reasons,
                limitations=limitations,
            )

        if is_stale:
            limitations.append("Included despite stale age per configuration.")

        demand_ok = True
        skills_ok = bool(posting.title.strip() or (posting.description or "").strip())
        if not (posting.description or "").strip():
            limitations.append("Description missing; skills extracted from title only.")

        blocking_salary = sorted(codes & _BLOCKING_SALARY_CODES)
        salary_ok = bool(
            posting.salary_is_disclosed
            and (posting.salary_min is not None or posting.salary_max is not None)
            and not blocking_salary
        )
        if not salary_ok:
            if "MISSING_SALARY" in codes:
                limitations.append("Salary not disclosed; excluded from compensation metrics only.")
            elif "PREDICTED_SALARY" in codes:
                limitations.append("Provider-predicted salary excluded from compensation metrics.")
            elif blocking_salary:
                limitations.append(
                    f"Salary excluded due to quality flags: {', '.join(blocking_salary)}."
                )

        return AnalysisEligibility(
            demand=demand_ok,
            salary=salary_ok,
            skills=skills_ok,
            exclusion_reasons=exclusion_reasons,
            limitations=limitations,
        )
