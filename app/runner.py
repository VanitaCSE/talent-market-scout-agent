"""Public runner interface for starting, inspecting, and resuming scout workflows."""

from typing import Any, Literal
from uuid import uuid4

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from app.config.settings import get_settings
from app.graph.builder import build_scout_graph
from app.graph.checkpointer import create_memory_checkpointer
from app.services.job_providers.base import JobProvider

RunnerStatus = Literal[
    "interrupted",
    "completed",
    "completed_with_warnings",
    "clarification_limit_reached",
]


class ScoutRunResult(BaseModel):
    """Structured outcome returned to CLI, tests, or future web UI callers."""

    thread_id: str
    status: RunnerStatus
    interrupted: bool
    clarification_questions: list[str] = Field(default_factory=list)
    clarification_question_keys: list[str] = Field(default_factory=list)
    workflow_status: str = ""
    normalized_request: dict[str, Any] = Field(default_factory=dict)
    search_plan: dict[str, Any] | None = None
    search_attempt: int = 0
    retrieved_count: int = 0
    deduplicated_count: int = 0
    eligible_counts: dict[str, int] = Field(default_factory=dict)
    quality_report_summary: dict[str, Any] = Field(default_factory=dict)
    eligible_postings_demand: list[dict[str, Any]] = Field(default_factory=list)
    eligible_postings_salary: list[dict[str, Any]] = Field(default_factory=list)
    eligible_postings_skills: list[dict[str, Any]] = Field(default_factory=list)
    analytics_report: dict[str, Any] | None = None
    talent_market_brief: dict[str, Any] | None = None
    report_markdown: str | None = None
    report_json: str | None = None
    search_errors: list[str] = Field(default_factory=list)
    run_notes: list[str] = Field(default_factory=list)
    checkpoint_metadata: dict[str, Any] = Field(default_factory=dict)


class TalentMarketScoutRunner:
    """High-level coordinator around a compiled, checkpointed LangGraph workflow."""

    def __init__(
        self,
        provider: JobProvider | None = None,
        chat_model: Any | None = None,
        fetch_mode: Literal["direct_provider", "llm_tool_calling"] | None = None,
        narrative_model: Any | None = None,
        enable_llm_narrative: bool = False,
        checkpointer: BaseCheckpointSaver | None = None,
    ) -> None:
        self._checkpointer = checkpointer or create_memory_checkpointer()
        self._graph = build_scout_graph(
            provider=provider,
            checkpointer=self._checkpointer,
            chat_model=chat_model,
            fetch_mode=fetch_mode,
            narrative_model=narrative_model,
            enable_llm_narrative=enable_llm_narrative,
        )

    @property
    def graph(self) -> Any:
        """Expose compiled graph for advanced inspection or direct testing."""
        return self._graph

    def start_request(
        self,
        request: dict[str, Any] | str,
        thread_id: str | None = None,
        min_postings_target: int | None = None,
        max_retries: int | None = None,
        initial_metadata: dict[str, Any] | None = None,
    ) -> ScoutRunResult:
        """Start a new hiring request run under a stable thread_id."""
        settings = get_settings()
        active_thread_id = thread_id or str(uuid4())
        config = {"configurable": {"thread_id": active_thread_id}}
        resolved_target = (
            min_postings_target
            if min_postings_target is not None
            else settings.target_posting_count
        )
        resolved_retries = (
            max_retries
            if max_retries is not None
            else min(settings.max_search_retries, max(0, settings.max_search_attempts - 1))
        )
        meta = dict(initial_metadata or {})
        meta["thread_id"] = active_thread_id
        meta.setdefault("target_eligible_postings", resolved_target)
        meta.setdefault("max_raw_postings", settings.max_raw_postings)
        meta.setdefault("max_http_requests", settings.max_http_requests)
        meta.setdefault("max_search_attempts", settings.max_search_attempts)
        initial_state = {
            "original_request": request,
            "min_postings_target": resolved_target,
            "max_retries": resolved_retries,
            "checkpoint_metadata": meta,
        }
        raw_result = self._graph.invoke(initial_state, config=config)
        return self._build_run_result(active_thread_id, raw_result, config)

    def resume_request(
        self,
        thread_id: str,
        answers: dict[str, Any] | list[str] | str,
    ) -> ScoutRunResult:
        """Resume a paused thread using LangGraph Command(resume=...)."""
        config = {"configurable": {"thread_id": thread_id}}
        raw_result = self._graph.invoke(Command(resume=answers), config=config)
        return self._build_run_result(thread_id, raw_result, config)

    def get_state(self, thread_id: str) -> Any:
        """Inspect the persisted LangGraph StateSnapshot for thread_id."""
        return self._graph.get_state({"configurable": {"thread_id": thread_id}})

    def get_run_result(self, thread_id: str) -> ScoutRunResult | None:
        """Reconstruct a ScoutRunResult directly from checkpointed graph state."""
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = self._graph.get_state(config)
        values = getattr(snapshot, "values", None)
        if not values:
            return None
        return self._build_run_result(thread_id, dict(values), config)

    def _build_run_result(
        self,
        thread_id: str,
        raw_result: dict[str, Any],
        config: dict[str, Any],
    ) -> ScoutRunResult:
        snapshot = self._graph.get_state(config)
        state = dict(snapshot.values or raw_result or {})

        interrupts = raw_result.get("__interrupt__") or getattr(snapshot, "interrupts", ()) or ()
        is_interrupted = bool(interrupts)

        questions = list(state.get("clarification_questions") or [])
        question_keys = list(state.get("clarification_question_keys") or [])
        if is_interrupted:
            first = interrupts[0]
            payload = getattr(first, "value", first)
            if isinstance(payload, dict):
                questions = list(payload.get("questions") or questions)
                question_keys = list(payload.get("question_keys") or question_keys)

        workflow_status = str(state.get("workflow_status") or "")
        if is_interrupted:
            status: RunnerStatus = "interrupted"
        elif workflow_status == "clarification_limit_reached":
            status = "clarification_limit_reached"
        elif state.get("search_errors") or workflow_status == "completed_with_insufficient_data":
            status = "completed_with_warnings"
        else:
            status = "completed"

        demand_list = list(state.get("eligible_postings_demand") or [])
        salary_list = list(state.get("eligible_postings_salary") or [])
        skills_list = list(state.get("eligible_postings_skills") or [])

        return ScoutRunResult(
            thread_id=thread_id,
            status=status,
            interrupted=is_interrupted,
            clarification_questions=questions,
            clarification_question_keys=question_keys,
            workflow_status=workflow_status,
            normalized_request=dict(state.get("normalized_request") or {}),
            search_plan=state.get("search_plan"),
            search_attempt=int(state.get("search_attempt") or 0),
            retrieved_count=len(state.get("retrieved_postings") or []),
            deduplicated_count=len(state.get("deduplicated_postings") or []),
            eligible_counts={
                "demand": len(demand_list),
                "salary": len(salary_list),
                "skills": len(skills_list),
            },
            quality_report_summary=dict(state.get("quality_report_summary") or {}),
            eligible_postings_demand=demand_list,
            eligible_postings_salary=salary_list,
            eligible_postings_skills=skills_list,
            analytics_report=state.get("analytics_report"),
            talent_market_brief=state.get("talent_market_brief"),
            report_markdown=state.get("report_markdown"),
            report_json=state.get("report_json"),
            search_errors=list(state.get("search_errors") or []),
            run_notes=list(state.get("run_notes") or []),
            checkpoint_metadata=dict(state.get("checkpoint_metadata") or {}),
        )
