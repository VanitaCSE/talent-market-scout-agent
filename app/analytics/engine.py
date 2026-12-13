"""Deterministic talent market analytics engine."""

from collections import defaultdict
from datetime import datetime, timezone

from app.analytics.chunking import ChunkAccumulator, merge_accumulators, process_chunk
from app.analytics.models import (
    AnalysisMetadata,
    DemandAnalysis,
    EmployerAnalysis,
    EmployerLocationCount,
    MarketAnalyticsResult,
    RecencyAnalysis,
    RoleLocationDemand,
    SkillFrequency,
    SkillsAnalysis,
    SourceAndEligibilityCounts,
)
from app.analytics.salary import build_salary_analysis
from app.analytics.skills import DEFAULT_SKILL_CATALOG, SKILL_EXTRACTION_LIMITATIONS, SkillRule
from app.config.settings import get_settings
from app.quality.models import JobQualityAssessment
from app.quality.trust_assessor import JobTrustAssessor
from app.schemas.job import JobPosting


class MarketAnalyticsEngine:
    """Computes deterministic demand, salary, skills, employer, and recency analytics."""

    def __init__(
        self,
        chunk_size: int | None = None,
        stale_days: int = 45,
        exclude_stale_from_analysis: bool = True,
        skill_catalog: tuple[SkillRule, ...] = DEFAULT_SKILL_CATALOG,
    ) -> None:
        resolved_chunk_size = chunk_size if chunk_size is not None else get_settings().analysis_batch_size
        if resolved_chunk_size < 1:
            raise ValueError("chunk_size must be >= 1.")
        self.chunk_size = resolved_chunk_size
        self.stale_days = stale_days
        self.exclude_stale_from_analysis = exclude_stale_from_analysis
        self.skill_catalog = skill_catalog

    def analyze(
        self,
        postings: list[JobPosting],
        assessments: list[JobQualityAssessment] | None = None,
        expected_currency: str | None = None,
        reference_now: datetime | None = None,
    ) -> MarketAnalyticsResult:
        """Analyze postings using quality eligibility gates and chunked aggregation."""
        now = reference_now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        if assessments is None:
            assessor = JobTrustAssessor(
                stale_days=self.stale_days,
                exclude_stale_from_analysis=self.exclude_stale_from_analysis,
                expected_currency=expected_currency,
            )
            active_assessments = assessor.assess_batch(
                postings, reference_now=now
            ).assessments
        else:
            if len(assessments) != len(postings):
                raise ValueError(
                    "assessments length must match postings length when provided."
                )
            active_assessments = assessments

        pairs = list(zip(postings, active_assessments, strict=True))
        if not pairs:
            merged = ChunkAccumulator(chunks_processed=0)
        else:
            chunk_results: list[ChunkAccumulator] = []
            for batch_idx, start in enumerate(range(0, len(pairs), self.chunk_size), start=1):
                chunk = pairs[start : start + self.chunk_size]
                try:
                    chunk_results.append(
                        process_chunk(
                            chunk,
                            reference_now=now,
                            skill_catalog=self.skill_catalog,
                        )
                    )
                except Exception as exc:
                    raise RuntimeError(
                        f"Analytics batch {batch_idx} (items {start + 1}-{start + len(chunk)}) failed: {exc}"
                    ) from exc
            merged = merge_accumulators(chunk_results)

        return self._finalize_result(
            acc=merged,
            reference_now=now,
            expected_currency=expected_currency,
        )

    def _finalize_result(
        self,
        acc: ChunkAccumulator,
        reference_now: datetime,
        expected_currency: str | None,
    ) -> MarketAnalyticsResult:
        metadata = AnalysisMetadata(
            reference_now=reference_now,
            chunk_size=self.chunk_size,
            chunks_processed=acc.chunks_processed,
            expected_currency=expected_currency,
            salary_normalization_applied=False,
        )

        counts = SourceAndEligibilityCounts(
            total_retrieved=acc.total_retrieved,
            unique_non_duplicate=acc.unique_non_duplicate,
            duplicate_excluded=acc.duplicate_excluded,
            stale_excluded=acc.stale_excluded,
            high_risk_or_review_excluded=acc.high_risk_or_review_excluded,
            irrelevant_excluded=acc.irrelevant_excluded,
            eligible_for_demand=acc.eligible_for_demand,
            eligible_for_salary=acc.eligible_for_salary,
            eligible_for_skills=acc.eligible_for_skills,
            exclusion_reasons_breakdown=dict(
                sorted(acc.exclusion_reasons.items(), key=lambda x: (-x[1], x[0]))
            ),
        )

        demand = self._build_demand(acc)
        salary = build_salary_analysis(
            grouped_samples=acc.salary_groups,
            demand_eligible_count=acc.eligible_for_demand,
            predicted_excluded_count=acc.predicted_salary_excluded,
            invalid_salary_excluded_count=acc.invalid_salary_excluded,
        )
        skills = self._build_skills(acc)
        employers = self._build_employers(acc)
        recency = self._build_recency(acc)

        limitations: list[str] = []
        warnings: list[str] = []

        if acc.total_retrieved == 0:
            warnings.append("Zero postings retrieved; all analytics dimensions are unavailable.")
        elif acc.eligible_for_demand == 0:
            warnings.append(
                "No postings passed quality/eligibility gates for demand analysis."
            )

        if salary.status == "unavailable" and acc.eligible_for_demand > 0:
            limitations.append(
                salary.unavailable_reason
                or "No eligible disclosed salary values available."
            )
        if len(salary.groups) > 1:
            limitations.append(
                "Multiple currencies or salary periods detected; kept in separate groups without unverified FX/period conversion."
            )
        if acc.predicted_salary_excluded > 0:
            limitations.append(
                f"Excluded {acc.predicted_salary_excluded} provider-predicted salary record(s) from compensation stats."
            )
        if acc.unknown_employer_postings > 0:
            limitations.append(
                f"{acc.unknown_employer_postings} demand-eligible posting(s) had missing/unknown employer names."
            )
        if acc.missing_date > 0:
            limitations.append(
                f"{acc.missing_date} unique posting(s) lacked publication timestamps and were not treated as recent."
            )
        if acc.future_dated > 0:
            warnings.append(
                f"{acc.future_dated} unique posting(s) had future-dated timestamps (> +24h) and were isolated."
            )
        if acc.high_risk_or_review_excluded > 0:
            limitations.append(
                f"Excluded {acc.high_risk_or_review_excluded} high-risk or review-required posting(s) pending human review (not confirmed fraud)."
            )
        if acc.irrelevant_excluded > 0:
            limitations.append(
                f"Excluded {acc.irrelevant_excluded} off-role or location-mismatched posting(s) during relevance filtering."
            )

        return MarketAnalyticsResult(
            metadata=metadata,
            counts=counts,
            demand=demand,
            salary=salary,
            skills=skills,
            employers=employers,
            recency=recency,
            limitations=limitations,
            warnings=warnings,
        )

    @staticmethod
    def _build_demand(acc: ChunkAccumulator) -> DemandAnalysis:
        pop_desc = (
            "Unique, non-duplicate, non-high-risk, active (non-stale) postings "
            "(missing salary does not exclude a posting)."
        )
        if acc.eligible_for_demand == 0:
            return DemandAnalysis(
                status="unavailable",
                population_description=pop_desc,
                total_retrieved=acc.total_retrieved,
                unique_eligible_count=0,
            )

        sorted_roles = dict(
            sorted(acc.by_role.items(), key=lambda item: (-item[1], item[0]))
        )
        sorted_locs = dict(
            sorted(acc.by_location.items(), key=lambda item: (-item[1], item[0]))
        )
        sorted_wm = dict(
            sorted(acc.by_work_mode.items(), key=lambda item: (-item[1], item[0]))
        )
        sorted_emp = dict(
            sorted(acc.by_employment_type.items(), key=lambda item: (-item[1], item[0]))
        )
        role_loc_list = [
            RoleLocationDemand(role=r, location=loc, count=cnt)
            for (r, loc), cnt in sorted(
                acc.by_role_and_location.items(),
                key=lambda item: (-item[1], item[0][0], item[0][1]),
            )
        ]

        return DemandAnalysis(
            status="available",
            population_description=pop_desc,
            total_retrieved=acc.total_retrieved,
            unique_eligible_count=acc.eligible_for_demand,
            by_role=sorted_roles,
            by_location=sorted_locs,
            by_work_mode=sorted_wm,
            by_employment_type=sorted_emp,
            by_role_and_location=role_loc_list,
        )

    @staticmethod
    def _build_skills(acc: ChunkAccumulator) -> SkillsAnalysis:
        pop_desc = (
            "Unique, non-duplicate, non-high-risk, active postings with title/description text "
            "(each skill counted at most once per posting)."
        )
        if acc.eligible_for_skills == 0:
            return SkillsAnalysis(
                status="unavailable",
                population_description=pop_desc,
                eligible_posting_count=0,
                extraction_limitations=list(SKILL_EXTRACTION_LIMITATIONS),
            )

        items: list[SkillFrequency] = []
        by_category: dict[str, list[SkillFrequency]] = defaultdict(list)
        for (skill_name, category), cnt in sorted(
            acc.skill_counts.items(),
            key=lambda item: (-item[1], item[0][0]),
        ):
            pct = round((cnt / acc.eligible_for_skills) * 100.0, 2)
            freq = SkillFrequency(
                skill=skill_name,
                category=category,
                count=cnt,
                percentage=pct,
            )
            items.append(freq)
            by_category[category].append(freq)

        return SkillsAnalysis(
            status="available",
            population_description=pop_desc,
            eligible_posting_count=acc.eligible_for_skills,
            total_unique_skills_found=len(items),
            skills=items,
            top_skills=[s.skill for s in items[:10]],
            by_category=dict(sorted(by_category.items())),
            extraction_limitations=list(SKILL_EXTRACTION_LIMITATIONS),
        )

    @staticmethod
    def _build_employers(acc: ChunkAccumulator) -> EmployerAnalysis:
        pop_desc = (
            "Demand-eligible postings with conservative employer-name normalization "
            "(unknown employers kept separate as 'Unknown')."
        )
        if acc.eligible_for_demand == 0:
            return EmployerAnalysis(
                status="unavailable",
                population_description=pop_desc,
            )

        sorted_known = sorted(
            acc.known_employers.items(), key=lambda item: (-item[1], item[0])
        )
        postings_per_employer = dict(sorted_known)
        if acc.unknown_employer_postings > 0:
            postings_per_employer["Unknown"] = acc.unknown_employer_postings

        top_employers = [
            {"employer": name, "count": cnt} for name, cnt in sorted_known[:10]
        ]
        emp_loc = [
            EmployerLocationCount(employer=emp, location=loc, count=cnt)
            for (emp, loc), cnt in sorted(
                acc.employer_location.items(),
                key=lambda item: (-item[1], item[0][0], item[0][1]),
            )
        ]

        return EmployerAnalysis(
            status="available",
            population_description=pop_desc,
            unique_known_employers=len(acc.known_employers),
            unknown_employer_postings=acc.unknown_employer_postings,
            postings_per_employer=postings_per_employer,
            top_employers=top_employers,
            by_employer_and_location=emp_loc,
        )

    @staticmethod
    def _build_recency(acc: ChunkAccumulator) -> RecencyAnalysis:
        pop_desc = (
            "Unique, non-duplicate, non-high-risk postings (includes stale postings; "
            "missing and future dates isolated rather than treated as recent)."
        )
        total_recency = (
            acc.within_7_days
            + acc.days_8_to_30
            + acc.older_than_30_days
            + acc.missing_date
            + acc.future_dated
        )
        if total_recency == 0:
            return RecencyAnalysis(
                status="unavailable",
                population_description=pop_desc,
            )

        return RecencyAnalysis(
            status="available",
            population_description=pop_desc,
            within_7_days=acc.within_7_days,
            within_30_days=acc.within_7_days + acc.days_8_to_30,
            days_8_to_30=acc.days_8_to_30,
            older_than_30_days=acc.older_than_30_days,
            missing_date=acc.missing_date,
            future_dated=acc.future_dated,
            earliest_posted_at=acc.earliest_posted_at,
            latest_posted_at=acc.latest_posted_at,
        )
