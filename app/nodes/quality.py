"""LangGraph node connecting the Prompt 3 quality, duplicate, and eligibility engine."""

from datetime import datetime, timezone
from typing import Any

from app.graph.state import ScoutState
from app.quality.trust_assessor import JobTrustAssessor
from app.schemas.job import JobPosting


def deduplicate_and_quality(state: ScoutState) -> dict[str, Any]:
    """Run duplicate detection, quality checks, and analysis eligibility on retrieved postings."""
    raw_items = list(state.get("retrieved_postings") or [])
    postings = [JobPosting.model_validate(item) for item in raw_items]

    normalized = dict(state.get("normalized_request") or {})
    plan = dict(state.get("search_plan") or {})
    expected_currency = normalized.get("currency")
    target_role = str(plan.get("primary_role") or normalized.get("job_role") or "").strip() or None
    title_variants = [str(v) for v in (plan.get("title_variants") or []) if v]
    target_location = str(plan.get("location") or normalized.get("location") or "").strip() or None
    target_country = str(plan.get("country_code") or normalized.get("country") or "").strip() or None

    assessor = JobTrustAssessor(
        stale_days=45,
        exclude_stale_from_analysis=True,
        expected_currency=expected_currency,
        target_role=target_role,
        title_variants=title_variants,
        target_location=target_location,
        target_country=target_country,
    )
    report = assessor.assess_batch(postings)

    deduplicated: list[dict[str, Any]] = []
    eligible_demand: list[dict[str, Any]] = []
    eligible_salary: list[dict[str, Any]] = []
    eligible_skills: list[dict[str, Any]] = []
    serialized_assessments: list[dict[str, Any]] = []

    for item_dict, assessment in zip(raw_items, report.assessments, strict=True):
        serialized_assessments.append(assessment.model_dump(mode="json"))
        if not assessment.is_duplicate:
            deduplicated.append(item_dict)
        if assessment.eligibility.demand:
            eligible_demand.append(item_dict)
        if assessment.eligibility.salary:
            eligible_salary.append(item_dict)
        if assessment.eligibility.skills:
            eligible_skills.append(item_dict)

    summary = {
        "total_assessed": report.total_assessed,
        "eligible_for_demand": report.eligible_for_demand,
        "eligible_for_salary": report.eligible_for_salary,
        "eligible_for_skills": report.eligible_for_skills,
        "duplicate_count": report.duplicate_count,
        "stale_count": report.stale_count,
        "high_risk_or_review_count": report.high_risk_or_review_count,
        "irrelevant_count": report.irrelevant_count,
        "duplicate_groups": [g.model_dump(mode="json") for g in report.duplicate_groups],
    }

    existing_notes = list(state.get("run_notes") or [])
    meta = dict(state.get("checkpoint_metadata") or {})
    meta["updated_at"] = datetime.now(timezone.utc).isoformat()
    meta["last_node"] = "deduplicate_and_quality"
    if report.total_assessed > 0 and report.eligible_for_demand == 0:
        meta["retrieval_outcome"] = "all_filtered_out"
        meta["retrieval_diagnostic"] = (
            f"Retrieved {report.total_assessed} posting(s), but 0 remained eligible "
            f"(duplicates={report.duplicate_count}, high_risk={report.high_risk_or_review_count}, "
            f"stale={report.stale_count}, irrelevant={report.irrelevant_count})."
        )

    return {
        "deduplicated_postings": deduplicated,
        "quality_assessments": serialized_assessments,
        "quality_report_summary": summary,
        "eligible_postings_demand": eligible_demand,
        "eligible_postings_salary": eligible_salary,
        "eligible_postings_skills": eligible_skills,
        "workflow_status": "quality_assessed",
        "run_notes": [
            *existing_notes,
            f"Quality assessment on {report.total_assessed} posting(s): "
            f"demand_eligible={report.eligible_for_demand}, "
            f"salary_eligible={report.eligible_for_salary}, "
            f"skills_eligible={report.eligible_for_skills}, "
            f"duplicates={report.duplicate_count}, "
            f"high_risk_or_review={report.high_risk_or_review_count}, "
            f"irrelevant={report.irrelevant_count}.",
        ],
        "checkpoint_metadata": meta,
    }
