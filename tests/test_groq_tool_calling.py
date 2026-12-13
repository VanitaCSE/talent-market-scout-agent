"""Mocked unit & LangGraph integration tests for Groq tool calling."""

from datetime import datetime, timezone
import json
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI
import pytest

from app.config.settings import Settings
from app.runner import TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult
from app.services.llm.client import build_chat_model
from app.services.llm.tool_executor import JobSearchToolExecutor


class _MockGroqJobProvider(JobProvider):
    def __init__(self, postings: list[JobPosting]) -> None:
        self._postings = postings

    @property
    def provider_name(self) -> str:
        return "mock_adzuna_for_groq"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=len(self._postings),
            pages_fetched=1,
            postings=self._postings,
        )


def _mock_posting(job_id: str, company: str) -> JobPosting:
    return JobPosting(
        source="mock_adzuna_for_groq",
        source_job_id=job_id,
        title="Data Analyst",
        company=company,
        location="Bengaluru, India",
        description=f"SQL, Python, and Looker analytics ({job_id}) in Bengaluru.",
        salary_min=1100000,
        salary_max=1500000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        posted_at=datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc),
        job_url=f"https://example.invalid/jobs/{job_id}",
    )


def test_mocked_groq_bound_tool_calling_roundtrip(monkeypatch: pytest.MonkeyPatch) -> None:
    """[MOCKED] Groq ChatOpenAI + bind_tools executes search_jobs via mocked _generate."""
    settings = Settings(
        _env_file=None,
        LLM_PROVIDER="groq",
        GROQ_API_KEY="gsk_fake_groq_no_leak",
        GROQ_MODEL="openai/gpt-oss-120b",
        GROQ_BASE_URL="https://api.groq.com/openai/v1",
    )
    groq_model = build_chat_model(settings)
    assert isinstance(groq_model, ChatOpenAI)
    assert groq_model.model_name == "openai/gpt-oss-120b"
    assert groq_model.openai_api_base == "https://api.groq.com/openai/v1"

    seen_histories: list[list[BaseMessage]] = []
    seen_kwargs: list[dict[str, Any]] = []
    turns = iter(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_jobs",
                        "args": {
                            "job_role": "Data Analyst",
                            "location": "Bengaluru",
                            "country": "in",
                            "results_per_page": 3,
                            "page": 1,
                            "days_back": 30,
                        },
                        "id": "groq_call_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="Retrieved 1 Data Analyst posting in Bengaluru via search_jobs."),
        ]
    )

    def fake_generate(
        _self: Any,
        messages: list[BaseMessage],
        stop: Any = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        seen_histories.append(list(messages))
        seen_kwargs.append(dict(kwargs))
        return ChatResult(generations=[ChatGeneration(message=next(turns))])

    monkeypatch.setattr(ChatOpenAI, "_generate", fake_generate)

    executor = JobSearchToolExecutor(
        model=groq_model,
        provider=_MockGroqJobProvider([_mock_posting("grq-1", "GroqTestCo")]),
        settings=settings,
    )
    res = executor.run("Find Data Analyst jobs in Bengaluru", force_first_tool_call=True)

    assert res.status == "completed"
    assert res.rounds_executed == 2
    assert len(res.postings) == 1
    assert res.postings[0]["source_job_id"] == "grq-1"
    assert "Retrieved 1 Data Analyst posting" in res.final_text

    # Confirm bind_tools attached search_jobs and forced tool_choice on round 1 only
    assert seen_kwargs[0]["tools"][0]["function"]["name"] == "search_jobs"
    assert seen_kwargs[0].get("tool_choice") == {
        "type": "function",
        "function": {"name": "search_jobs"},
    }
    assert seen_kwargs[1].get("tool_choice") is None

    # Confirm ToolMessage preserved exact tool_call_id
    round2_tool_msgs = [m for m in seen_histories[1] if isinstance(m, ToolMessage)]
    assert len(round2_tool_msgs) == 1
    assert round2_tool_msgs[0].tool_call_id == "groq_call_1"
    payload = json.loads(str(round2_tool_msgs[0].content))
    assert payload["status"] == "ok"
    assert payload["returned_count"] == 1


def test_mocked_groq_invalid_args_and_max_rounds(monkeypatch: pytest.MonkeyPatch) -> None:
    """[MOCKED] Invalid tool args and infinite tool loops are capped safely on Groq."""
    settings = Settings(
        _env_file=None,
        LLM_PROVIDER="groq",
        GROQ_API_KEY="gsk_fake_groq_no_leak",
    )
    groq_model = build_chat_model(settings)

    def always_bad_call(
        _self: Any,
        _messages: list[BaseMessage],
        stop: Any = None,
        run_manager: Any = None,
        **_kwargs: Any,
    ) -> ChatResult:
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "search_jobs",
                                "args": {"job_role": "", "days_back": -1},
                                "id": "bad_groq_call",
                                "type": "tool_call",
                            }
                        ],
                    )
                )
            ]
        )

    monkeypatch.setattr(ChatOpenAI, "_generate", always_bad_call)

    executor = JobSearchToolExecutor(
        model=groq_model,
        provider=_MockGroqJobProvider([]),
        settings=settings,
        max_rounds=2,
    )
    res = executor.run("Search jobs")
    assert res.status == "max_rounds_reached"
    assert res.rounds_executed == 2
    assert len(res.errors) >= 2
    assert "gsk_fake_groq_no_leak" not in " ".join(res.errors)


def test_mocked_groq_langgraph_workflow_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    """[MOCKED] LangGraph llm_tool_calling + quality engine works with Groq ChatOpenAI."""
    settings = Settings(
        _env_file=None,
        LLM_PROVIDER="groq",
        GROQ_API_KEY="gsk_fake_groq_no_leak",
    )
    groq_model = build_chat_model(settings)
    turns = iter(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_jobs",
                        "args": {"job_role": "Data Analyst", "location": "Bengaluru, India"},
                        "id": "grq_graph_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="Fetched Data Analyst postings."),
        ]
    )

    def fake_generate(
        _self: Any,
        _messages: list[BaseMessage],
        stop: Any = None,
        run_manager: Any = None,
        **_kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=next(turns))])

    monkeypatch.setattr(ChatOpenAI, "_generate", fake_generate)

    runner = TalentMarketScoutRunner(
        provider=_MockGroqJobProvider(
            [_mock_posting("g-1", "Company A"), _mock_posting("g-2", "Company B")]
        ),
        chat_model=groq_model,
        fetch_mode="llm_tool_calling",
    )
    res = runner.start_request(
        "Find Data Analyst jobs in Bengaluru, India.",
        thread_id="mock-groq-graph-thread",
        min_postings_target=2,
    )
    assert res.status == "completed"
    assert res.eligible_counts["demand"] == 2
    assert any("mode=llm_tool_calling" in n for n in res.run_notes)


def test_direct_provider_mode_ignores_missing_groq_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct-provider mode runs without GROQ_API_KEY, GOOGLE_API_KEY, or OPENAI_API_KEY."""
    for var in ("GROQ_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    runner = TalentMarketScoutRunner(
        provider=_MockGroqJobProvider([_mock_posting("dp-1", "DirectCo")]),
        fetch_mode="direct_provider",
    )
    res = runner.start_request(
        "Find Data Analyst jobs in Bengaluru, India.",
        thread_id="direct-no-groq-key",
        min_postings_target=1,
    )
    assert res.status == "completed"
    assert res.eligible_counts["demand"] == 1
