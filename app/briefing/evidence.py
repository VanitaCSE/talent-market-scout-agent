"""Evidence traceability builder linking brief metrics to exact matching posting IDs."""

from app.analytics.demand import normalize_location_label, normalize_role_label
from app.analytics.employers import normalize_employer_name
from app.analytics.models import MarketAnalyticsResult
from app.analytics.recency import classify_posting_recency
from app.analytics.skills import extract_skills_for_posting
from app.schemas.job import JobPosting
from app.schemas.output import EvidenceReference, HiringOutlookSection


def _posting_trace_id(posting: JobPosting) -> str:
    return f"{posting.source}:{posting.source_job_id}"


def build_evidence_references(
    analytics: MarketAnalyticsResult,
    data_source: str,
    eligible_demand_postings: list[JobPosting] | None = None,
    eligible_salary_postings: list[JobPosting] | None = None,
    hiring_outlook: HiringOutlookSection | None = None,
    max_trace_ids: int = 5,
) -> list[EvidenceReference]:
    """Produce structured evidence pointers traced to exact matching input postings."""
    demand_list = list(eligible_demand_postings or [])
    salary_list = list(eligible_salary_postings or [])
    demand_ids = [_posting_trace_id(p) for p in demand_list[:max_trace_ids]]
    refs: list[EvidenceReference] = []

    refs.append(
        EvidenceReference(
            metric_name="total_retrieved_postings",
            actual_value=str(analytics.counts.total_retrieved),
            supporting_postings=analytics.counts.total_retrieved,
            data_source=data_source,
            source_posting_ids=demand_ids,
        )
    )
    refs.append(
        EvidenceReference(
            metric_name="unique_eligible_demand_postings",
            actual_value=str(analytics.counts.eligible_for_demand),
            supporting_postings=analytics.counts.eligible_for_demand,
            data_source=data_source,
            source_posting_ids=demand_ids,
        )
    )

    if analytics.demand.by_role:
        top_role, top_role_cnt = next(iter(analytics.demand.by_role.items()))
        role_ids = [
            _posting_trace_id(p)
            for p in demand_list
            if normalize_role_label(p.title) == top_role
        ][:max_trace_ids]
        refs.append(
            EvidenceReference(
                metric_name="top_observed_role",
                actual_value=f"{top_role} ({top_role_cnt})",
                supporting_postings=top_role_cnt,
                data_source=data_source,
                source_posting_ids=role_ids,
            )
        )

    if analytics.demand.by_location:
        top_loc, top_loc_cnt = next(iter(analytics.demand.by_location.items()))
        loc_ids = [
            _posting_trace_id(p)
            for p in demand_list
            if normalize_location_label(p) == top_loc
        ][:max_trace_ids]
        refs.append(
            EvidenceReference(
                metric_name="top_observed_location",
                actual_value=f"{top_loc} ({top_loc_cnt})",
                supporting_postings=top_loc_cnt,
                data_source=data_source,
                source_posting_ids=loc_ids,
            )
        )

    disclosed_pct = (
        round(100.0 - analytics.salary.missing_salary_pct, 2)
        if analytics.counts.eligible_for_demand > 0
        else 0.0
    )
    all_sal_ids = [_posting_trace_id(p) for p in salary_list[:max_trace_ids]]
    refs.append(
        EvidenceReference(
            metric_name="salary_disclosure_rate",
            actual_value=(
                f"{disclosed_pct:.1f}% ({analytics.salary.disclosed_count}/"
                f"{analytics.counts.eligible_for_demand} eligible postings)"
            ),
            supporting_postings=analytics.salary.disclosed_count,
            data_source=data_source,
            source_posting_ids=all_sal_ids,
        )
    )

    if analytics.salary.status == "available" and analytics.salary.groups:
        for grp in analytics.salary.groups:
            grp_ids = [
                _posting_trace_id(p)
                for p in salary_list
                if p.salary_currency == grp.currency and p.salary_period == grp.period
            ][:max_trace_ids]
            refs.append(
                EvidenceReference(
                    metric_name=f"salary_median_{grp.currency}_{grp.period}",
                    actual_value=(
                        f"{grp.currency} {grp.median_salary:,.2f} ({grp.period}); "
                        f"range {grp.min_salary:,.2f}-{grp.max_salary:,.2f}"
                    ),
                    supporting_postings=grp.posting_count,
                    data_source=data_source,
                    source_posting_ids=grp_ids,
                )
            )
    else:
        refs.append(
            EvidenceReference(
                metric_name="salary_disclosed_coverage",
                actual_value="unavailable (0 valid disclosed salaries)",
                supporting_postings=0,
                data_source=data_source,
                source_posting_ids=[],
            )
        )

    if analytics.skills.skills:
        top_skill = analytics.skills.skills[0]
        skill_ids = [
            _posting_trace_id(p)
            for p in demand_list
            if any(name == top_skill.skill for name, _cat in extract_skills_for_posting(p))
        ][:max_trace_ids]
        refs.append(
            EvidenceReference(
                metric_name="top_requested_skill",
                actual_value=f"{top_skill.skill} ({top_skill.percentage:.1f}%)",
                supporting_postings=top_skill.count,
                data_source=data_source,
                source_posting_ids=skill_ids,
            )
        )

    if analytics.employers.top_employers:
        top_emp = analytics.employers.top_employers[0]
        emp_name = str(top_emp["employer"])
        emp_count = int(top_emp["count"])
        emp_ids = [
            _posting_trace_id(p)
            for p in demand_list
            if normalize_employer_name(p.company) == emp_name
        ][:max_trace_ids]
        refs.append(
            EvidenceReference(
                metric_name="top_observed_employer",
                actual_value=f"{emp_name} ({emp_count})",
                supporting_postings=emp_count,
                data_source=data_source,
                source_posting_ids=emp_ids,
            )
        )

    if analytics.recency.status == "available":
        ref_now = analytics.metadata.reference_now
        recent_ids = [
            _posting_trace_id(p)
            for p in demand_list
            if classify_posting_recency(p.posted_at, ref_now) in {"within_7_days", "days_8_to_30"}
        ][:max_trace_ids]
        refs.append(
            EvidenceReference(
                metric_name="postings_within_30_days",
                actual_value=str(analytics.recency.within_30_days),
                supporting_postings=analytics.recency.within_30_days,
                data_source=data_source,
                source_posting_ids=recent_ids,
            )
        )

    if hiring_outlook is not None:
        refs.append(
            EvidenceReference(
                metric_name="hiring_outlook",
                actual_value=f"{hiring_outlook.rating}: {hiring_outlook.evidence_basis}",
                supporting_postings=analytics.counts.eligible_for_demand,
                data_source=data_source,
                source_posting_ids=demand_ids,
            )
        )

    return refs
