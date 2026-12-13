"""Typed LangGraph state definition for the Talent Market Scout workflow."""

from typing import Any, Literal, TypedDict

SufficiencyStatus = Literal["sufficient", "broaden", "retry_limit_reached"]


class ScoutState(TypedDict, total=False):
    """Shared typed state passed between LangGraph nodes.

    Security rule:
        Never store API keys, `.env` secrets, or credentials anywhere in graph state.
    """

    # 1-2. Request intake & normalization
    original_request: dict[str, Any] | str
    normalized_request: dict[str, Any]

    # 3-5. Clarification & human-in-the-loop tracking
    is_request_clear: bool
    clarification_questions: list[str]
    clarification_question_keys: list[str]
    user_answers: list[dict[str, Any]]
    clarification_history: list[dict[str, Any]]
    clarification_attempts: int
    max_clarification_attempts: int

    # 6-8. Search planning & bounded retry state
    search_plan: dict[str, Any] | None
    search_attempt: int
    max_retries: int
    min_postings_target: int
    sufficiency_status: SufficiencyStatus
    fetch_execution_mode: Literal["direct_provider", "llm_tool_calling"]

    # 9-12. Postings, deduplication, quality & analysis eligibility
    retrieved_postings: list[dict[str, Any]]
    deduplicated_postings: list[dict[str, Any]]
    quality_assessments: list[dict[str, Any]]
    quality_report_summary: dict[str, Any]
    eligible_postings_demand: list[dict[str, Any]]
    eligible_postings_salary: list[dict[str, Any]]
    eligible_postings_skills: list[dict[str, Any]]
    analytics_report: dict[str, Any] | None
    talent_market_brief: dict[str, Any] | None
    report_markdown: str | None
    report_json: str | None

    # 13-16. Diagnostics, audit trail, status & checkpoint metadata
    search_errors: list[str]
    run_notes: list[str]
    workflow_status: str
    checkpoint_metadata: dict[str, Any]
