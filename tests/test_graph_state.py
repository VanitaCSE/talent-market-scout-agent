"""Tests for ScoutState typed schema and additive state preservation across nodes."""

from typing import get_type_hints

from app.graph.state import ScoutState
from app.nodes.intake import intake_request
from app.nodes.search_planning import plan_search


def test_scout_state_declares_expected_typed_fields() -> None:
    """ScoutState exposes all required typed fields for workflow inspection."""
    hints = get_type_hints(ScoutState)
    expected_keys = {
        "original_request",
        "normalized_request",
        "is_request_clear",
        "clarification_questions",
        "user_answers",
        "clarification_history",
        "search_plan",
        "search_attempt",
        "max_retries",
        "retrieved_postings",
        "deduplicated_postings",
        "quality_assessments",
        "eligible_postings_demand",
        "eligible_postings_salary",
        "eligible_postings_skills",
        "search_errors",
        "run_notes",
        "workflow_status",
        "checkpoint_metadata",
    }
    assert expected_keys.issubset(hints.keys())


def test_state_updates_preserve_prior_run_notes_and_original_request() -> None:
    """Subsequent node updates append run_notes without erasing prior node data."""
    state: ScoutState = {
        "original_request": "Find Data Analyst jobs in Bengaluru, India.",
        "run_notes": ["Caller initialized run."],
    }
    after_intake = {**state, **intake_request(state)}
    after_plan = {**after_intake, **plan_search(after_intake)}

    assert after_plan["original_request"] == "Find Data Analyst jobs in Bengaluru, India."
    assert len(after_plan["run_notes"]) >= 3
    assert after_plan["run_notes"][0] == "Caller initialized run."
