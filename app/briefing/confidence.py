"""Transparent, rule-based evidence-coverage confidence rubric."""

from app.analytics.models import MarketAnalyticsResult
from app.schemas.output import ConfidenceAssessment, ConfidenceFactor, ConfidenceLevel


def assess_confidence(
    analytics: MarketAnalyticsResult,
    is_synthetic_data: bool = False,
    search_errors: list[str] | None = None,
    total_api_matches: int | None = None,
    configured_result_cap: int | None = None,
) -> ConfidenceAssessment:
    """Compute LOW / MODERATE / HIGH evidence confidence from observed analytics metrics.

    Small samples (<= 5 relevant eligible postings) and small zero-salary samples (< 10)
    are capped at LOW confidence; samples under 25 eligible postings or with partial API
    coverage cannot reach HIGH confidence.
    """
    counts = analytics.counts
    eligible = counts.eligible_for_demand
    retrieved = counts.total_retrieved
    factors: list[ConfidenceFactor] = []

    if eligible == 0:
        if retrieved == 0:
            detail = (
                "Zero postings were retrieved from the provider query; market evidence is "
                "insufficient and does not prove low actual market demand."
            )
            rationale = (
                "LOW confidence: zero postings were retrieved for the executed query parameters, "
                "so market conclusions cannot be supported."
            )
        else:
            detail = (
                f"Retrieved {retrieved} posting(s), but 0 unique relevant eligible postings "
                "remained after quality, relevance, and duplicate filters."
            )
            rationale = (
                f"LOW confidence: all {retrieved} retrieved posting(s) were excluded by quality, "
                "relevance, or duplicate checks."
            )
        if total_api_matches is not None and total_api_matches > 0:
            detail += (
                f" Provider reported {total_api_matches} total match(es), "
                f"with {retrieved} retrieved before filtering."
            )
        if search_errors:
            detail += f" Recorded {len(search_errors)} search/provider error(s)."
        factors.append(
            ConfidenceFactor(
                factor_name="Sample Size",
                status="limiting",
                detail=detail,
            )
        )
        return ConfidenceAssessment(
            level="LOW",
            score=10 if retrieved > 0 else 0,
            rationale=rationale,
            factors=factors,
        )

    score = 100
    max_level: ConfidenceLevel = "HIGH"

    # 1. Relevant eligible posting volume gate
    if eligible <= 5:
        score -= 40
        max_level = "LOW"
        factors.append(
            ConfidenceFactor(
                factor_name="Sample Size",
                status="limiting",
                detail=(
                    f"Only {eligible} unique relevant posting(s) retained out of {retrieved} retrieved; "
                    "small samples (<= 5) cannot support HIGH or MODERATE market confidence."
                ),
            )
        )
    elif eligible < 25:
        score -= 20
        if max_level == "HIGH":
            max_level = "MODERATE"
        if eligible < 10 and analytics.salary.disclosed_count == 0:
            max_level = "LOW"
        factors.append(
            ConfidenceFactor(
                factor_name="Sample Size",
                status="caution",
                detail=(
                    f"Moderate sample of {eligible} unique relevant posting(s) from {retrieved} retrieved "
                    "(25+ recommended for HIGH coverage)."
                ),
            )
        )
    else:
        factors.append(
            ConfidenceFactor(
                factor_name="Sample Size",
                status="favorable",
                detail=f"{eligible} unique relevant eligible postings provide broad directional coverage.",
            )
        )

    # 2. Salary disclosure coverage
    missing_sal_pct = analytics.salary.missing_salary_pct
    if analytics.salary.disclosed_count == 0:
        score -= 25
        if max_level == "HIGH":
            max_level = "MODERATE"
        factors.append(
            ConfidenceFactor(
                factor_name="Salary Coverage",
                status="limiting",
                detail="0 relevant postings disclosed valid employer-stated compensation.",
            )
        )
    elif missing_sal_pct > 60.0:
        score -= 15
        if max_level == "HIGH":
            max_level = "MODERATE"
        factors.append(
            ConfidenceFactor(
                factor_name="Salary Coverage",
                status="caution",
                detail=(
                    f"{missing_sal_pct:.1f}% of eligible postings lack valid disclosed salary."
                ),
            )
        )
    else:
        factors.append(
            ConfidenceFactor(
                factor_name="Salary Coverage",
                status="favorable",
                detail=(
                    f"{100.0 - missing_sal_pct:.1f}% of eligible postings disclose valid salary "
                    f"({analytics.salary.disclosed_count} posting(s))."
                ),
            )
        )

    # 3. Missing employer / missing date / exclusion share
    missing_emp_pct = (analytics.employers.unknown_employer_postings / eligible) * 100.0
    excluded_total = (
        counts.duplicate_excluded
        + counts.high_risk_or_review_excluded
        + counts.irrelevant_excluded
    )
    exclusion_pct = (excluded_total / retrieved) * 100.0 if retrieved > 0 else 0.0
    missing_dates = analytics.recency.missing_date + analytics.recency.future_dated

    if missing_emp_pct > 30.0 or exclusion_pct > 40.0 or missing_dates > max(2, eligible // 3):
        score -= 15
        if max_level == "HIGH":
            max_level = "MODERATE"
        factors.append(
            ConfidenceFactor(
                factor_name="Data Quality & Completeness",
                status="caution",
                detail=(
                    f"Missing employer={missing_emp_pct:.1f}%, excluded={excluded_total}/{retrieved} "
                    f"(dup={counts.duplicate_excluded}, risk={counts.high_risk_or_review_excluded}, "
                    f"irrelevant={counts.irrelevant_excluded}), missing/future dates={missing_dates}."
                ),
            )
        )
    else:
        factors.append(
            ConfidenceFactor(
                factor_name="Data Quality & Completeness",
                status="favorable",
                detail=(
                    f"Duplicates excluded={counts.duplicate_excluded}, "
                    f"high-risk/review excluded={counts.high_risk_or_review_excluded}, "
                    f"irrelevant excluded={counts.irrelevant_excluded}, "
                    f"missing employer={analytics.employers.unknown_employer_postings}."
                ),
            )
        )

    # 4. Source & collection constraints
    if search_errors:
        score -= 15
        if max_level == "HIGH":
            max_level = "MODERATE"
        factors.append(
            ConfidenceFactor(
                factor_name="Source & Collection",
                status="limiting",
                detail=f"{len(search_errors)} provider/search error(s) recorded during collection.",
            )
        )
    elif is_synthetic_data:
        score -= 15
        if max_level == "HIGH":
            max_level = "MODERATE"
        factors.append(
            ConfidenceFactor(
                factor_name="Source & Collection",
                status="caution",
                detail="Synthetic deterministic fixture dataset (demonstration only, not live job market data).",
            )
        )
    else:
        factors.append(
            ConfidenceFactor(
                factor_name="Source & Collection",
                status="caution",
                detail="Single public jobs aggregator snapshot; postings reflect active API results only.",
            )
        )

    # 5. Retrieval coverage vs wider provider pool
    if total_api_matches is not None and total_api_matches > 0:
        cap_note = (
            f" (configured retrieval cap: {configured_result_cap})"
            if configured_result_cap is not None
            else ""
        )
        coverage_ratio = retrieved / total_api_matches
        if total_api_matches > retrieved and (
            coverage_ratio <= 0.25 or (retrieved <= 10 and total_api_matches >= 25)
        ):
            score -= 10 if coverage_ratio <= 0.10 else 5
            if max_level == "HIGH":
                max_level = "MODERATE"
            factors.append(
                ConfidenceFactor(
                    factor_name="Retrieval Coverage",
                    status="limiting",
                    detail=(
                        f"Analyzed {eligible} relevant posting(s) from {retrieved} retrieved, out of "
                        f"{total_api_matches} total matching posting(s) reported by provider{cap_note}."
                    ),
                )
            )
        else:
            factors.append(
                ConfidenceFactor(
                    factor_name="Retrieval Coverage",
                    status="favorable" if coverage_ratio >= 0.75 else "caution",
                    detail=(
                        f"Retrieved {retrieved} of {total_api_matches} provider-reported matching posting(s){cap_note}."
                    ),
                )
            )
    elif configured_result_cap is not None and retrieved >= configured_result_cap:
        factors.append(
            ConfidenceFactor(
                factor_name="Retrieval Coverage",
                status="caution",
                detail=(
                    f"Retrieval reached configured limit of {configured_result_cap} posting(s); "
                    "total wider provider match count was not supplied."
                ),
            )
        )

    bounded_score = max(0, min(100, score))
    if bounded_score < 50 or max_level == "LOW":
        level: ConfidenceLevel = "LOW"
    elif bounded_score < 75 or max_level == "MODERATE":
        level = "MODERATE"
    else:
        level = "HIGH"

    coverage_tail = (
        f" out of {total_api_matches} provider match(es)"
        if total_api_matches is not None and total_api_matches > 0
        else ""
    )
    rationale = (
        f"{level} evidence confidence (score {bounded_score}/100) based on {eligible} unique "
        f"relevant eligible posting(s) from {retrieved} retrieved{coverage_tail}, "
        f"{analytics.salary.disclosed_count} disclosed salary record(s), "
        f"and {excluded_total} excluded duplicate/high-risk/irrelevant posting(s)."
    )
    return ConfidenceAssessment(
        level=level,
        score=bounded_score,
        rationale=rationale,
        factors=factors,
    )
