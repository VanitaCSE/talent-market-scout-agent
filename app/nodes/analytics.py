"""LangGraph node running deterministic market analytics over assessed postings."""

from datetime import datetime, timezone
from typing import Any

from app.analytics.engine import MarketAnalyticsEngine
from app.config.settings import get_settings
from app.graph.state import ScoutState
from app.quality.models import JobQualityAssessment
from app.schemas.job import JobPosting


def analyse_market(state: ScoutState) -> dict[str, Any]:
    """Compute deterministic market analytics from retrieved and quality-assessed postings."""
    raw_items = list(state.get("retrieved_postings") or [])
    raw_assessments = list(state.get("quality_assessments") or [])

    postings = [JobPosting.model_validate(item) for item in raw_items]
    assessments = (
        [JobQualityAssessment.model_validate(a) for a in raw_assessments]
        if len(raw_assessments) == len(postings) and raw_assessments
        else None
    )

    normalized = dict(state.get("normalized_request") or {})
    expected_currency = normalized.get("currency")

    batch_size = get_settings().analysis_batch_size
    engine = MarketAnalyticsEngine(chunk_size=batch_size)
    report = engine.analyze(
        postings=postings,
        assessments=assessments,
        expected_currency=expected_currency,
    )

    existing_notes = list(state.get("run_notes") or [])
    meta = dict(state.get("checkpoint_metadata") or {})
    meta["updated_at"] = datetime.now(timezone.utc).isoformat()
    meta["last_node"] = "analyse_market"

    top_skills_str = ", ".join(report.skills.top_skills[:5]) if report.skills.top_skills else "none"
    note = (
        f"Deterministic analytics completed across {report.metadata.chunks_processed} chunk(s): "
        f"demand_eligible={report.counts.eligible_for_demand}, "
        f"salary_status={report.salary.status}, "
        f"top_skills=[{top_skills_str}]."
    )

    return {
        "analytics_report": report.model_dump(mode="json"),
        "run_notes": [*existing_notes, note],
        "checkpoint_metadata": meta,
    }
