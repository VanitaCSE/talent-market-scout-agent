"""LangGraph node generating validated TalentMarketBrief JSON and Markdown reports."""

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from app.analytics.engine import MarketAnalyticsEngine
from app.analytics.models import MarketAnalyticsResult
from app.briefing.generator import TalentMarketBriefGenerator
from app.briefing.renderer import render_brief_json, render_brief_markdown
from app.graph.state import ScoutState
from app.schemas.job import JobPosting


def make_generate_brief_node(
    narrative_model: Any | None = None,
    enable_llm_narrative: bool = False,
) -> Callable[[ScoutState], dict[str, Any]]:
    """Create the generate_brief LangGraph node with optional Groq narrative model."""

    def generate_brief(state: ScoutState) -> dict[str, Any]:
        raw_analytics = state.get("analytics_report")
        if raw_analytics:
            try:
                analytics = MarketAnalyticsResult.model_validate(raw_analytics)
            except Exception:
                analytics = MarketAnalyticsEngine().analyze([])
        else:
            analytics = MarketAnalyticsEngine().analyze([])

        normalized_req = dict(state.get("normalized_request") or {})
        raw_retrieved = list(state.get("retrieved_postings") or [])
        sources = sorted(
            {
                str(item.get("source")).strip()
                for item in raw_retrieved
                if isinstance(item, dict) and item.get("source")
            }
        )
        data_source = ", ".join(sources) if sources else "none"
        is_synthetic = any(
            src.lower().startswith(("mock", "synthetic", "fixture", "test"))
            for src in sources
        )

        demand_postings = [
            JobPosting.model_validate(p)
            for p in (state.get("eligible_postings_demand") or [])
        ]
        salary_postings = [
            JobPosting.model_validate(p)
            for p in (state.get("eligible_postings_salary") or [])
        ]

        existing_notes = list(state.get("run_notes") or [])
        plan_dict = dict(state.get("search_plan") or {})
        history = list(state.get("clarification_history") or [])
        asked_questions: list[str] = []
        for turn in history:
            if isinstance(turn, dict):
                for q in turn.get("questions") or []:
                    if str(q) not in asked_questions:
                        asked_questions.append(str(q))
        user_answers = list(state.get("user_answers") or [])
        retries_used = max(0, int(state.get("search_attempt") or 0) - 1)
        dedup_count = len(state.get("deduplicated_postings") or [])

        meta = dict(state.get("checkpoint_metadata") or {})
        meta["updated_at"] = datetime.now(timezone.utc).isoformat()
        meta["last_node"] = "generate_brief"

        try:
            generator = TalentMarketBriefGenerator(
                narrative_model=narrative_model,
                use_llm_narrative=enable_llm_narrative,
            )
            brief = generator.generate(
                analytics=analytics,
                normalized_request=normalized_req,
                eligible_demand_postings=demand_postings,
                eligible_salary_postings=salary_postings,
                data_source=data_source,
                is_synthetic_data=is_synthetic,
                search_errors=list(state.get("search_errors") or []),
                run_notes=existing_notes,
                original_request=state.get("original_request"),
                clarifying_questions=asked_questions,
                user_answers=user_answers,
                search_assumptions=list(plan_dict.get("search_assumptions") or []),
                deduplicated_count=dedup_count if dedup_count > 0 else analytics.counts.unique_non_duplicate,
                retries=retries_used,
                total_api_matches=meta.get("total_api_results"),
                configured_result_cap=meta.get("configured_result_cap") or plan_dict.get("max_results"),
                retrieval_outcome=meta.get("retrieval_outcome"),
                retrieval_diagnostic=meta.get("retrieval_diagnostic"),
                search_attempts=int(state.get("search_attempt") or 1),
                http_requests_count=int(meta.get("adzuna_http_requests_count") or 0),
                pages_retrieved=int(meta.get("pages_retrieved") or 0),
                target_eligible_postings=meta.get("target_eligible_postings") or state.get("min_postings_target"),
                target_reached=meta.get("target_reached"),
                retrieval_stop_reason=str(meta.get("retrieval_stop_reason") or ""),
            )
            report_json = render_brief_json(brief)
            report_markdown = render_brief_markdown(brief)
            note = (
                f"Talent market brief generated (confidence={brief.data_quality_and_confidence.confidence.level}, "
                f"narrative_mode={brief.metadata.narrative_mode})."
            )
            return {
                "talent_market_brief": brief.model_dump(mode="json"),
                "report_markdown": report_markdown,
                "report_json": report_json,
                "run_notes": [*existing_notes, note],
                "checkpoint_metadata": meta,
            }
        except Exception as exc:
            err_note = (
                f"Brief generation failed safely ({type(exc).__name__}); "
                "analytics_report preserved."
            )
            existing_errors = list(state.get("search_errors") or [])
            return {
                "talent_market_brief": None,
                "report_markdown": None,
                "report_json": None,
                "search_errors": [*existing_errors, err_note],
                "run_notes": [*existing_notes, err_note],
                "checkpoint_metadata": meta,
            }

    return generate_brief


generate_brief = make_generate_brief_node()
