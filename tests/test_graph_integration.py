"""End-to-end LangGraph integration tests using compiled StateGraph and MemorySaver."""

from datetime import datetime, timedelta, timezone

from langgraph.types import Command

from app.graph.builder import build_scout_graph
from app.schemas.job import JobPosting
from app.services.job_providers.base import (
    JobProvider,
    JobProviderTransientError,
    JobSearchQuery,
    JobSearchResult,
)


def _make_posting(job_id: str, title: str = "Data Analyst", **extra: object) -> JobPosting:
    now = datetime.now(timezone.utc)
    defaults: dict[str, object] = {
        "source": "mock_integration",
        "source_job_id": job_id,
        "title": title,
        "company": f"Employer {job_id}",
        "description": f"Synthetic test posting {job_id} requiring SQL and Python analytics.",
        "location": "Bengaluru, India",
        "posted_at": now - timedelta(days=2),
        "job_url": f"https://example.invalid/jobs/{job_id}",
    }
    defaults.update(extra)
    return JobPosting(**defaults)  # type: ignore[arg-type]


class _ScriptedMockProvider(JobProvider):
    """Deterministic mock provider returning scripted results per search call."""

    def __init__(self, responses: list[list[JobPosting] | Exception]) -> None:
        self._responses = responses
        self.calls: list[JobSearchQuery] = []

    @property
    def provider_name(self) -> str:
        return "mock_integration"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        idx = len(self.calls)
        self.calls.append(query)
        outcome = self._responses[min(idx, len(self._responses) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=len(outcome),
            pages_fetched=1,
            postings=outcome,
        )


def test_clear_request_runs_to_end_without_interrupt() -> None:
    """Clear request skips clarify_request and reaches END with eligible postings."""
    postings = [_make_posting(f"c-{i}") for i in range(5)]
    provider = _ScriptedMockProvider([postings])
    graph = build_scout_graph(provider=provider)
    config = {"configurable": {"thread_id": "int-clear-1"}}

    result = graph.invoke(
        {
            "original_request": "Find Data Analyst jobs in Bengaluru, India.",
            "min_postings_target": 5,
        },
        config=config,
    )

    assert "__interrupt__" not in result
    assert result["workflow_status"] == "completed"
    assert result["search_attempt"] == 1
    assert len(result["eligible_postings_demand"]) == 5
    snapshot = graph.get_state(config)
    assert snapshot.next == ()


def test_ambiguous_request_interrupts_and_resumes_same_thread_to_end() -> None:
    """HITL flow pauses on thread_id, resumes via Command(resume=...), and completes."""
    postings = [
        _make_posting("h-1", title="Backend Engineer", salary_min=1500000, salary_max=2000000, salary_currency="INR", salary_period="annual", salary_is_disclosed=True),
        _make_posting("h-2", title="Backend Engineer"),
        _make_posting("h-2", title="Backend Engineer"),  # duplicate ID
        _make_posting("h-3", title="Backend Engineer", description="Pay registration fee and share your OTP."),
    ]
    provider = _ScriptedMockProvider([postings])
    graph = build_scout_graph(provider=provider)
    config = {"configurable": {"thread_id": "int-hitl-1"}}

    paused = graph.invoke(
        {"original_request": "Find engineering jobs.", "min_postings_target": 2},
        config=config,
    )
    assert "__interrupt__" in paused
    assert paused["__interrupt__"][0].value["attempt"] == 1
    assert graph.get_state(config).next != ()

    resumed = graph.invoke(
        Command(resume={"job_role": "Backend Engineer", "location": "Bengaluru, India"}),
        config=config,
    )
    assert "__interrupt__" not in resumed
    assert resumed["workflow_status"] == "completed"
    assert resumed["normalized_request"]["job_role"] == "Backend Engineer"
    assert len(resumed["clarification_history"]) == 1
    assert len(resumed["eligible_postings_demand"]) == 2  # h-1 and h-2 (deduped, h-3 high-risk excluded)
    assert len(resumed["eligible_postings_salary"]) == 1  # only h-1 has salary
    assert graph.get_state(config).next == ()


def test_retry_stops_after_maximum_two_retries_and_records_errors() -> None:
    """Sparse/failing results trigger initial attempt + max 2 retries (3 total), never 4."""
    provider = _ScriptedMockProvider(
        [
            [_make_posting("r-1", title="Rust Compiler Engineer")],  # attempt 1 -> 1 posting (< 5)
            JobProviderTransientError("Mock timeout on retry 1"),  # attempt 2 (retry 1)
            [_make_posting("r-2", title="Rust Compiler Engineer")],  # attempt 3 (retry 2) -> still < 5 -> stop!
            [_make_posting("should-never-run", title="Rust Compiler Engineer")],
        ]
    )
    graph = build_scout_graph(provider=provider)
    config = {"configurable": {"thread_id": "int-retry-cap"}}

    result = graph.invoke(
        {
            "original_request": "Find Rust Compiler Engineer jobs in Bengaluru, India.",
            "min_postings_target": 5,
            "max_retries": 2,
        },
        config=config,
    )

    assert result["search_attempt"] == 3
    assert len(provider.calls) == 3
    assert result["sufficiency_status"] == "retry_limit_reached"
    assert result["workflow_status"] == "completed_with_insufficient_data"
    assert len(result["search_errors"]) == 1
    assert "Mock timeout on retry 1" in result["search_errors"][0]
    assert len(result["eligible_postings_demand"]) == 2
    assert graph.get_state(config).next == ()


def test_one_retry_succeeds_when_second_attempt_reaches_target() -> None:
    """When retry 1 brings total eligible postings >= target, retry 2 does not run."""
    provider = _ScriptedMockProvider(
        [
            [_make_posting("o-1")],
            [_make_posting("o-2"), _make_posting("o-3"), _make_posting("o-4")],
        ]
    )
    graph = build_scout_graph(provider=provider)
    config = {"configurable": {"thread_id": "int-retry-one"}}

    result = graph.invoke(
        {
            "original_request": "Find Data Analyst jobs in Bengaluru, India.",
            "min_postings_target": 3,
            "max_retries": 2,
        },
        config=config,
    )

    assert result["search_attempt"] == 2
    assert result["sufficiency_status"] == "sufficient"
    assert result["workflow_status"] == "completed"


def test_different_thread_ids_maintain_isolated_checkpoints() -> None:
    """Resuming thread A must not affect or leak into paused thread B."""
    provider = _ScriptedMockProvider(
        [
            [
                _make_posting("t-1", title="Backend Engineer"),
                _make_posting("t-2", title="Backend Engineer"),
            ]
        ]
    )
    graph = build_scout_graph(provider=provider)
    cfg_a = {"configurable": {"thread_id": "thread-alpha"}}
    cfg_b = {"configurable": {"thread_id": "thread-beta"}}

    paused_a = graph.invoke({"original_request": "Find engineering jobs.", "min_postings_target": 2}, config=cfg_a)
    paused_b = graph.invoke({"original_request": "Find data person.", "min_postings_target": 2}, config=cfg_b)
    assert "__interrupt__" in paused_a and "__interrupt__" in paused_b

    resumed_a = graph.invoke(
        Command(resume={"job_role": "Backend Engineer", "location": "Bengaluru, India"}),
        config=cfg_a,
    )
    assert resumed_a["workflow_status"] == "completed"

    state_b = graph.get_state(cfg_b)
    assert state_b.next != ()  # thread B is still paused waiting for its own resume
    assert state_b.values["normalized_request"]["job_role"] == "data person"
