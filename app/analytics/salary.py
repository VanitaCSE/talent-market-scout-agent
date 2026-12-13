"""Deterministic, currency- and period-isolated compensation calculations."""

from collections import defaultdict
import math

from app.analytics.models import SalaryAnalysis, SalaryGroupStats
from app.schemas.job import JobPosting


def compute_percentile(sorted_values: list[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0-100) on a non-empty sorted list."""
    if not sorted_values:
        raise ValueError("Cannot compute percentile of an empty list.")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    rank = (len(sorted_values) - 1) * (pct / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(sorted_values[low])
    weight = rank - low
    return float(sorted_values[low] + weight * (sorted_values[high] - sorted_values[low]))


def extract_posting_salary_points(posting: JobPosting) -> tuple[float, float, float] | None:
    """Return (low, high, midpoint) only for valid, employer-disclosed salaries."""
    if not posting.salary_is_disclosed or posting.salary_is_predicted:
        return None
    if not posting.salary_currency or posting.salary_period in (None, "unknown"):
        return None

    low = posting.salary_min
    high = posting.salary_max
    if low is None and high is None:
        return None
    if low is not None and low <= 0:
        return None
    if high is not None and high <= 0:
        return None

    eff_low = low if low is not None else high
    eff_high = high if high is not None else low
    assert eff_low is not None and eff_high is not None
    if eff_low > eff_high:
        return None

    midpoint = (eff_low + eff_high) / 2.0
    return (float(eff_low), float(eff_high), float(midpoint))


def build_salary_analysis(
    grouped_samples: dict[tuple[str, str], list[tuple[float, float, float]]],
    demand_eligible_count: int,
    predicted_excluded_count: int,
    invalid_salary_excluded_count: int,
) -> SalaryAnalysis:
    """Compute SalaryAnalysis strictly grouped by (currency, period) without mixing."""
    disclosed_count = sum(len(items) for items in grouped_samples.values())
    missing_or_ineligible = max(0, demand_eligible_count - disclosed_count)
    missing_pct = (
        round((missing_or_ineligible / demand_eligible_count) * 100.0, 2)
        if demand_eligible_count > 0
        else 0.0
    )

    population_desc = (
        "Quality-eligible postings with non-predicted, positive, employer-disclosed "
        "salary, currency, and pay period (never mixing currencies or periods)."
    )

    if disclosed_count == 0:
        reason = (
            "No eligible postings available."
            if demand_eligible_count == 0
            else "No eligible postings contain valid employer-disclosed salary data."
        )
        return SalaryAnalysis(
            status="unavailable",
            population_description=population_desc,
            disclosed_count=0,
            missing_or_ineligible_count=missing_or_ineligible,
            missing_salary_pct=missing_pct,
            predicted_excluded_count=predicted_excluded_count,
            invalid_salary_excluded_count=invalid_salary_excluded_count,
            groups=[],
            unavailable_reason=reason,
        )

    groups: list[SalaryGroupStats] = []
    for (currency, period) in sorted(grouped_samples.keys()):
        samples = grouped_samples[(currency, period)]
        lows = [s[0] for s in samples]
        highs = [s[1] for s in samples]
        mids = sorted(s[2] for s in samples)
        min_val = round(min(lows), 2)
        max_val = round(max(highs), 2)
        mean_val = round(sum(mids) / len(mids), 2)
        median_val = round(compute_percentile(mids, 50.0), 2)
        p25 = round(compute_percentile(mids, 25.0), 2)
        p75 = round(compute_percentile(mids, 75.0), 2)
        groups.append(
            SalaryGroupStats(
                currency=currency,
                period=period,
                posting_count=len(samples),
                min_salary=min_val,
                max_salary=max_val,
                mean_salary=mean_val,
                median_salary=median_val,
                percentile_25=p25,
                percentile_75=p75,
                salary_range=round(max_val - min_val, 2),
            )
        )

    return SalaryAnalysis(
        status="available",
        population_description=population_desc,
        disclosed_count=disclosed_count,
        missing_or_ineligible_count=missing_or_ineligible,
        missing_salary_pct=missing_pct,
        predicted_excluded_count=predicted_excluded_count,
        invalid_salary_excluded_count=invalid_salary_excluded_count,
        groups=groups,
        unavailable_reason=None,
    )


def collect_salary_groups(
    postings: list[JobPosting],
) -> dict[tuple[str, str], list[tuple[float, float, float]]]:
    """Convenience helper for grouping valid salaries in one pass."""
    grouped: dict[tuple[str, str], list[tuple[float, float, float]]] = defaultdict(list)
    for p in postings:
        pts = extract_posting_salary_points(p)
        if pts is not None and p.salary_currency and p.salary_period:
            grouped[(p.salary_currency, p.salary_period)].append(pts)
    return grouped
