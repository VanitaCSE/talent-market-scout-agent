"""Mocked tests for LangChain tool-call execution loop and LangGraph integration seam."""

from datetime import datetime, timezone
import json
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
import pytest

from app.config.settings import Settings
from app.runner import TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.services.job_providers.base import (
    JobProvider,
    JobProviderTransientError,
    JobSearchQuery,
    JobSearchResult,
)
from app.services.llm.tool_executor import JobSearchToolExecutor


class _MockJobsProvider(JobProvider):
    def __init__(self, postings: list[JobPosting] | None = None, fail: bool = False) -> None:
        self._postings = postings or []
        self._fail = fail

    @property
    def provider_name(self) -> str:
        return "mock_jobs_api"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        if self._fail:
            raise JobProviderTransientError("Mock provider timeout")
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=len(self._postings),
            pages_fetched=1,
            postings=self._postings,
        )


class _ScriptedToolChatModel:
    """Deterministic mock chat model supporting bind_tools() and multi-turn messages."""

    def __init__(self, responses: list[AIMessage | Exception]) -> None:
        self._responses = responses
        self.bound_tools: list[Any] = []
        self.tool_choices_seen: list[Any] = []
        self.received_message_histories: list[list[BaseMessage]] = []

    def bind_tools(self, tools: list[Any], **kwargs: Any) -> "_BoundScriptedView":
        self.bound_tools = list(tools)
        return _BoundScriptedView(self, kwargs.get("tool_choice"))

    def _next_response(self, messages: list[BaseMessage], tool_choice: Any) -> AIMessage:
        idx = len(self.received_message_histories)
        self.tool_choices_seen.append(tool_choice)
        self.received_message_histories.append(list(messages))
        next_item = self._responses[min(idx, len(self._responses) - 1)]
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


class _BoundScriptedView:
    def __init__(self, parent: _ScriptedToolChatModel, tool_choice: Any) -> None:
        self._parent = parent
        self._tool_choice = tool_choice

    def invoke(self, messages: list[BaseMessage]) -> AIMessage:
        return self._parent._next_response(messages, self._tool_choice)


def _sample_posting(
    job_id: str = "exec-1",
    company: str = "Analytics Inc",
    title: str = "Data Analyst",
) -> JobPosting:
    return JobPosting(
        source="mock_jobs_api",
        source_job_id=job_id,
        title=title,
        company=company,
        location="Bengaluru, India",
        description=f"SQL, Python, and Looker dashboarding role ({job_id}) in Bengaluru.",
        salary_min=1100000,
        salary_max=1500000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        posted_at=datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc),
        job_url=f"https://example.invalid/jobs/{job_id}",
    )


def test_mocked_executor_runs_tool_call_and_returns_tool_message_to_model() -> None:
    """[MOCKED] Model requests search_jobs -> tool runs provider -> ToolMessage -> final AI answer."""
    model = _ScriptedToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_jobs",
                        "args": {"job_role": "Data Analyst", "location": "Bengaluru, India"},
                        "id": "call_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="Found 1 matching Data Analyst posting in Bengaluru."),
        ]
    )
    executor = JobSearchToolExecutor(
        model=model,
        provider=_MockJobsProvider([_sample_posting("exec-1")]),
    )
    result = executor.run(
        "Find Data Analyst jobs in Bengaluru, India.",
        force_first_tool_call=True,
    )

    assert result.status == "completed"
    assert model.tool_choices_seen == ["search_jobs", None]
    assert result.rounds_executed == 2
    assert len(result.postings) == 1
    assert result.postings[0]["source_job_id"] == "exec-1"
    assert "Found 1 matching" in result.final_text

    # Verify model received ToolMessage on round 2
    second_turn_messages = model.received_message_histories[1]
    tool_msgs = [m for m in second_turn_messages if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 1
    assert tool_msgs[0].tool_call_id == "call_1"
    parsed_payload = json.loads(str(tool_msgs[0].content))
    assert parsed_payload["status"] == "ok"
    assert parsed_payload["returned_count"] == 1


def test_mocked_executor_handles_unknown_tool_and_malformed_args_safely() -> None:
    """[MOCKED] Unknown tool names and invalid args produce error ToolMessages without crashing."""
    model = _ScriptedToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "nonexistent_tool",
                        "args": {"foo": "bar"},
                        "id": "call_unknown",
                        "type": "tool_call",
                    },
                    {
                        "name": "search_jobs",
                        "args": {"job_role": "", "days_back": -5},
                        "id": "call_bad_args",
                        "type": "tool_call",
                    },
                ],
            ),
            AIMessage(content="Handled errors."),
        ]
    )
    executor = JobSearchToolExecutor(model=model, provider=_MockJobsProvider([]))
    result = executor.run("Search jobs")

    assert result.status == "completed"
    assert len(result.errors) == 2
    assert any("Unknown tool" in e for e in result.errors)
    assert any("validation failed" in e for e in result.errors)


def test_mocked_executor_handles_provider_error_and_max_rounds() -> None:
    """[MOCKED] Provider failures do not crash, and max_rounds caps infinite tool loops."""
    infinite_tool_model = _ScriptedToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_jobs",
                        "args": {"job_role": "Data Analyst", "location": "Bengaluru"},
                        "id": "call_loop",
                        "type": "tool_call",
                    }
                ],
            )
        ]
    )
    executor = JobSearchToolExecutor(
        model=infinite_tool_model,
        provider=_MockJobsProvider(fail=True),
        max_rounds=2,
    )
    result = executor.run("Search Data Analyst")

    assert result.status == "max_rounds_reached"
    assert result.rounds_executed == 2
    assert len(result.errors) >= 2
    assert result.postings == []


def test_langgraph_runner_works_in_llm_tool_calling_mode_with_hitl_and_quality() -> None:
    """[MOCKED] Full LangGraph HITL + llm_tool_calling + quality engine works end-to-end."""
    model = _ScriptedToolChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_jobs",
                        "args": {"job_role": "Backend Engineer", "location": "Bengaluru, India"},
                        "id": "call_graph_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="Retrieved Backend Engineer postings."),
        ]
    )
    runner = TalentMarketScoutRunner(
        provider=_MockJobsProvider(
            [
                _sample_posting("g-1", company="Alpha Tech", title="Backend Engineer"),
                _sample_posting("g-2", company="Beta Systems", title="Backend Engineer"),
            ]
        ),
        chat_model=model,
        fetch_mode="llm_tool_calling",
    )

    paused = runner.start_request(
        "Find engineering jobs.",
        thread_id="tool-graph-thread",
        min_postings_target=2,
    )
    assert paused.interrupted is True

    resumed = runner.resume_request(
        thread_id="tool-graph-thread",
        answers={"job_role": "Backend Engineer", "location": "Bengaluru, India"},
    )
    assert resumed.interrupted is False
    assert resumed.status == "completed"
    assert resumed.eligible_counts["demand"] == 2
    assert any("mode=llm_tool_calling" in note for note in resumed.run_notes)


def test_llm_tool_calling_mode_without_api_key_records_config_error_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing LLM API key in llm_tool_calling mode records error without crashing or faking jobs."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    executor = JobSearchToolExecutor(
        model=None,
        provider=_MockJobsProvider([_sample_posting("never-used")]),
        settings=Settings(_env_file=None, LLM_PROVIDER="openai", OPENAI_API_KEY=None),
    )
    res = executor.run("Find Data Analyst jobs in Bengaluru")
    assert res.status == "config_error"
    assert res.postings == []
    assert any("OPENAI_API_KEY" in err for err in res.errors)
