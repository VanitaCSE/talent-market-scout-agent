"""Transparent, rule-based evidence-coverage confidence rubric."""

from app.analytics.models import MarketAnalyticsResult
from app.schemas.output import ConfidenceAssessment, ConfidenceFactor, ConfidenceLevel


def assess_confidence(
    analytics: MarketAnalyticsResult,
    is_synthetic_data: bool = False,
    search_errors: list[str] | None = None,
) -> ConfidenceAssessment:
    """Compute LOW / MODERATE / HIGH evidence confidence from observed analytics metrics.

    Small samples (< 5 eligible postings) are always capped at LOW confidence,
    and samples under 25 eligible postings cannot reach HIGH confidence.
    """
    counts = analytics.counts
    eligible = counts.eligible_for_demand
    retrieved = counts.total_retrieved
    factors: list[ConfidenceFactor] = []

    if eligible == 0:
        factors.append(
            ConfidenceFactor(
                factor_name="Sample Size",
                status="limiting",
                detail="Zero unique eligible postings remain after quality/duplicate filters.",
            )
        )
        return ConfidenceAssessment(
            level="LOW",
            score=10 if retrieved > 0 else 0,
            rationale=(
                "LOW confidence: zero unique eligible postings are available to support "
                "market conclusions."
            ),
            factors=factors,
        )

    score = 100
    max_level: ConfidenceLevel = "HIGH"

    # 1. Eligible posting volume gate
    if eligible < 5:
        score -= 45
        max_level = "LOW"
        factors.append(
            ConfidenceFactor(
                factor_name="Sample Size",
                status="limiting",
                detail=(
                    f"Only {eligible} unique eligible posting(s); small samples (< 5) "
                    "cannot support HIGH or MODERATE market confidence."
                ),
            )
        )
    elif eligible < 25:
        score -= 20
        if max_level == "HIGH":
            max_level = "MODERATE"
        factors.append(
            ConfidenceFactor(
                factor_name="Sample Size",
                status="caution",
                detail=(
                    f"Moderate sample of {eligible} unique eligible posting(s) "
                    "(25+ recommended for HIGH coverage)."
                ),
            )
        )
    else:
        factors.append(
            ConfidenceFactor(
                factor_name="Sample Size",
                status="favorable",
                detail=f"{eligible} unique eligible postings provide broad directional coverage.",
            )
        )

    # 2. Salary disclosure coverage
    missing_sal_pct = analytics.salary.missing_salary_pct
    if analytics.salary.disclosed_count == 0:
        score -= 20
        if max_level == "HIGH":
            max_level = "MODERATE"
        factors.append(
            ConfidenceFactor(
                factor_name="Salary Coverage",
                status="limiting",
                detail="0 postings disclosed valid employer-stated compensation.",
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
    excluded_total = counts.duplicate_excluded + counts.high_risk_or_review_excluded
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
                    f"Missing employer={missing_emp_pct:.1f}%, excluded={excluded_total}/{retrieved}, "
                    f"missing/future dates={missing_dates}."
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

    bounded_score = max(0, min(100, score))
    if bounded_score < 50 or max_level == "LOW":
        level: ConfidenceLevel = "LOW"
    elif bounded_score < 75 or max_level == "MODERATE":
        level = "MODERATE"
    else:
        level = "HIGH"

    rationale = (
        f"{level} evidence confidence (score {bounded_score}/100) based on {eligible} unique "
        f"eligible posting(s), {analytics.salary.disclosed_count} disclosed salary record(s), "
        f"and {excluded_total} excluded duplicate/high-risk posting(s)."
    )
    return ConfidenceAssessment(
        level=level,
        score=bounded_score,
        rationale=rationale,
        factors=factors,
    )
