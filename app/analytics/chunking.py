"""Mergeable chunk-level aggregation for scalable 200+ posting analytics."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.analytics.demand import (
    infer_work_mode,
    normalize_employment_type,
    normalize_location_label,
    normalize_role_label,
)
from app.analytics.employers import normalize_employer_name
from app.analytics.recency import classify_posting_recency
from app.analytics.salary import extract_posting_salary_points
from app.analytics.skills import DEFAULT_SKILL_CATALOG, SkillRule, extract_skills_for_posting
from app.quality.models import JobQualityAssessment
from app.schemas.job import JobPosting


@dataclass
class ChunkAccumulator:
    """Associative partial statistics computed over a chunk of postings."""

    chunks_processed: int = 0
    seen_posting_ids: set[str] = field(default_factory=set)

    total_retrieved: int = 0
    unique_non_duplicate: int = 0
    duplicate_excluded: int = 0
    stale_excluded: int = 0
    high_risk_or_review_excluded: int = 0
    irrelevant_excluded: int = 0
    eligible_for_demand: int = 0
    eligible_for_salary: int = 0
    eligible_for_skills: int = 0
    exclusion_reasons: Counter[str] = field(default_factory=Counter)

    # Demand counters (eligible_for_demand cohort)
    by_role: Counter[str] = field(default_factory=Counter)
    by_location: Counter[str] = field(default_factory=Counter)
    by_work_mode: Counter[str] = field(default_factory=Counter)
    by_employment_type: Counter[str] = field(default_factory=Counter)
    by_role_and_location: Counter[tuple[str, str]] = field(default_factory=Counter)

    # Salary accumulators
    predicted_salary_excluded: int = 0
    invalid_salary_excluded: int = 0
    salary_groups: dict[tuple[str, str], list[tuple[float, float, float]]] = field(
        default_factory=lambda: defaultdict(list)
    )

    # Skills accumulators (eligible_for_skills cohort)
    skill_counts: Counter[tuple[str, str]] = field(default_factory=Counter)

    # Employer accumulators (eligible_for_demand cohort)
    known_employers: Counter[str] = field(default_factory=Counter)
    unknown_employer_postings: int = 0
    employer_location: Counter[tuple[str, str]] = field(default_factory=Counter)

    # Recency accumulators (unique non-duplicate, non-high-risk cohort)
    within_7_days: int = 0
    days_8_to_30: int = 0
    older_than_30_days: int = 0
    missing_date: int = 0
    future_dated: int = 0
    earliest_posted_at: datetime | None = None
    latest_posted_at: datetime | None = None


def process_chunk(
    items: list[tuple[JobPosting, JobQualityAssessment]],
    reference_now: datetime,
    skill_catalog: tuple[SkillRule, ...] = DEFAULT_SKILL_CATALOG,
) -> ChunkAccumulator:
    """Compute associative statistics for one chunk of (JobPosting, JobQualityAssessment)."""
    acc = ChunkAccumulator(chunks_processed=1)

    for posting, assessment in items:
        if assessment.posting_id in acc.seen_posting_ids:
            continue
        acc.seen_posting_ids.add(assessment.posting_id)

        acc.total_retrieved += 1
        flag_codes = {f.code for f in assessment.quality_flags}

        if assessment.is_duplicate:
            acc.duplicate_excluded += 1
        else:
            acc.unique_non_duplicate += 1

        if assessment.risk_level in {"HIGH", "REVIEW_REQUIRED"}:
            acc.high_risk_or_review_excluded += 1
        elif assessment.quality_status == "IRRELEVANT":
            acc.irrelevant_excluded += 1
        elif assessment.quality_status == "STALE" and not assessment.eligibility.demand:
            acc.stale_excluded += 1

        for reason in assessment.eligibility.exclusion_reasons:
            acc.exclusion_reasons[reason] += 1

        # Recency covers unique non-duplicate, non-high-risk, relevant postings so stale ones appear accurately
        if (
            not assessment.is_duplicate
            and assessment.risk_level not in {"HIGH", "REVIEW_REQUIRED"}
            and assessment.quality_status != "IRRELEVANT"
        ):
            bucket = classify_posting_recency(posting.posted_at, reference_now)
            if bucket == "within_7_days":
                acc.within_7_days += 1
            elif bucket == "days_8_to_30":
                acc.days_8_to_30 += 1
            elif bucket == "older_than_30_days":
                acc.older_than_30_days += 1
            elif bucket == "missing_date":
                acc.missing_date += 1
            else:
                acc.future_dated += 1

            if posting.posted_at is not None and bucket != "future_dated":
                ts = (
                    posting.posted_at
                    if posting.posted_at.tzinfo
                    else posting.posted_at.replace(tzinfo=timezone.utc)
                )
                if acc.earliest_posted_at is None or ts < acc.earliest_posted_at:
                    acc.earliest_posted_at = ts
                if acc.latest_posted_at is None or ts > acc.latest_posted_at:
                    acc.latest_posted_at = ts

        # Demand & employer metrics (eligible_for_demand)
        if assessment.eligibility.demand:
            acc.eligible_for_demand += 1
            role = normalize_role_label(posting.title)
            location = normalize_location_label(posting)
            work_mode = infer_work_mode(posting)
            emp_type = normalize_employment_type(posting)

            acc.by_role[role] += 1
            acc.by_location[location] += 1
            acc.by_work_mode[work_mode] += 1
            acc.by_employment_type[emp_type] += 1
            acc.by_role_and_location[(role, location)] += 1

            employer = normalize_employer_name(posting.company)
            if employer is None:
                acc.unknown_employer_postings += 1
                acc.employer_location[("Unknown", location)] += 1
            else:
                acc.known_employers[employer] += 1
                acc.employer_location[(employer, location)] += 1

            if "PREDICTED_SALARY" in flag_codes:
                acc.predicted_salary_excluded += 1
            elif flag_codes & {
                "NON_POSITIVE_SALARY",
                "INVERTED_SALARY_RANGE",
                "MISSING_SALARY_PERIOD",
                "MISSING_SALARY_CURRENCY",
                "IMPLAUSIBLE_SALARY",
            }:
                acc.invalid_salary_excluded += 1

        # Skills metrics (eligible_for_skills)
        if assessment.eligibility.skills:
            acc.eligible_for_skills += 1
            for skill_name, category in extract_skills_for_posting(posting, skill_catalog):
                acc.skill_counts[(skill_name, category)] += 1

        # Salary metrics (eligible_for_salary)
        if assessment.eligibility.salary:
            pts = extract_posting_salary_points(posting)
            if pts is not None and posting.salary_currency and posting.salary_period:
                acc.eligible_for_salary += 1
                acc.salary_groups[(posting.salary_currency, posting.salary_period)].append(pts)

    return acc


def merge_accumulators(chunks: list[ChunkAccumulator]) -> ChunkAccumulator:
    """Associatively merge chunk accumulators into one exact global accumulator."""
    merged = ChunkAccumulator()
    for chunk in chunks:
        merged.chunks_processed += chunk.chunks_processed
        for pid in chunk.seen_posting_ids:
            if pid in merged.seen_posting_ids:
                raise ValueError(f"Duplicate posting_id '{pid}' detected across chunks.")
            merged.seen_posting_ids.add(pid)

        merged.total_retrieved += chunk.total_retrieved
        merged.unique_non_duplicate += chunk.unique_non_duplicate
        merged.duplicate_excluded += chunk.duplicate_excluded
        merged.stale_excluded += chunk.stale_excluded
        merged.high_risk_or_review_excluded += chunk.high_risk_or_review_excluded
        merged.irrelevant_excluded += chunk.irrelevant_excluded
        merged.eligible_for_demand += chunk.eligible_for_demand
        merged.eligible_for_salary += chunk.eligible_for_salary
        merged.eligible_for_skills += chunk.eligible_for_skills
        merged.exclusion_reasons.update(chunk.exclusion_reasons)

        merged.by_role.update(chunk.by_role)
        merged.by_location.update(chunk.by_location)
        merged.by_work_mode.update(chunk.by_work_mode)
        merged.by_employment_type.update(chunk.by_employment_type)
        merged.by_role_and_location.update(chunk.by_role_and_location)

        merged.predicted_salary_excluded += chunk.predicted_salary_excluded
        merged.invalid_salary_excluded += chunk.invalid_salary_excluded
        for key, vals in chunk.salary_groups.items():
            merged.salary_groups[key].extend(vals)

        merged.skill_counts.update(chunk.skill_counts)
        merged.known_employers.update(chunk.known_employers)
        merged.unknown_employer_postings += chunk.unknown_employer_postings
        merged.employer_location.update(chunk.employer_location)

        merged.within_7_days += chunk.within_7_days
        merged.days_8_to_30 += chunk.days_8_to_30
        merged.older_than_30_days += chunk.older_than_30_days
        merged.missing_date += chunk.missing_date
        merged.future_dated += chunk.future_dated

        if chunk.earliest_posted_at is not None and (
            merged.earliest_posted_at is None
            or chunk.earliest_posted_at < merged.earliest_posted_at
        ):
            merged.earliest_posted_at = chunk.earliest_posted_at
        if chunk.latest_posted_at is not None and (
            merged.latest_posted_at is None
            or chunk.latest_posted_at > merged.latest_posted_at
        ):
            merged.latest_posted_at = chunk.latest_posted_at

    return merged
