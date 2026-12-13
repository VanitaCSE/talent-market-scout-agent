"""Tests for request clarity assessment and bounded clarification routing."""

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.graph.state import ScoutState
from app.nodes.clarification import assess_clarity, clarify_request, route_clarity
from app.nodes.intake import intake_request


def _build_clarity_only_graph():
    builder = StateGraph(ScoutState)
    builder.add_node("intake_request", intake_request)
    builder.add_node("assess_clarity", assess_clarity)
    builder.add_node("clarify_request", clarify_request)
    builder.add_edge(START, "intake_request")
    builder.add_edge("intake_request", "assess_clarity")
    builder.add_conditional_edges(
        "assess_clarity",
        route_clarity,
        {
            "clear": END,
            "ambiguous": "clarify_request",
            "clarification_limit": END,
        },
    )
    builder.add_edge("clarify_request", "assess_clarity")
    return builder.compile(checkpointer=MemorySaver())


def test_clear_request_skips_interrupt() -> None:
    """Clear request passes assess_clarity immediately without triggering interrupt()."""
    graph = _build_clarity_only_graph()
    config = {"configurable": {"thread_id": "clarity-clear-1"}}
    res = graph.invoke(
        {"original_request": "Find Data Analyst jobs in Bengaluru, India."},
        config=config,
    )
    assert "__interrupt__" not in res
    assert res["is_request_clear"] is True
    assert res["clarification_questions"] == []


def test_ambiguous_request_pauses_and_resumes_on_same_thread() -> None:
    """Ambiguous request pauses via interrupt(), then re-evaluates after Command(resume=...)."""
    graph = _build_clarity_only_graph()
    config = {"configurable": {"thread_id": "clarity-hitl-1"}}

    paused = graph.invoke({"original_request": "Find engineering jobs."}, config=config)
    assert "__interrupt__" in paused
    questions = paused["__interrupt__"][0].value["questions"]
    assert 1 <= len(questions) <= 3

    resumed = graph.invoke(
        Command(resume={"job_role": "Backend Engineer", "location": "Bengaluru, India"}),
        config=config,
    )
    assert "__interrupt__" not in resumed
    assert resumed["is_request_clear"] is True
    assert resumed["normalized_request"]["job_role"] == "Backend Engineer"
    assert resumed["normalized_request"]["location"] == "Bengaluru, India"
    assert len(resumed["clarification_history"]) == 1


def test_still_ambiguous_answers_trigger_controlled_reclarification_and_bound() -> None:
    """Repeated vague answers re-interrupt up to max_clarification_attempts without looping."""
    graph = _build_clarity_only_graph()
    config = {"configurable": {"thread_id": "clarity-loop-guard"}}

    paused_1 = graph.invoke(
        {"original_request": "Find engineering jobs.", "max_clarification_attempts": 2},
        config=config,
    )
    assert "__interrupt__" in paused_1

    # Answer 1 is still ambiguous (missing location)
    paused_2 = graph.invoke(
        Command(resume={"job_role": "Backend Engineer"}),
        config=config,
    )
    assert "__interrupt__" in paused_2
    assert paused_2["__interrupt__"][0].value["attempt"] == 2

    # Answer 2 is still vague; reaches max_clarification_attempts=2 and stops cleanly
    stopped = graph.invoke(
        Command(resume={"preferences": "full time"}),
        config=config,
    )
    assert "__interrupt__" not in stopped
    assert stopped["workflow_status"] == "clarification_limit_reached"
    assert stopped["is_request_clear"] is False
