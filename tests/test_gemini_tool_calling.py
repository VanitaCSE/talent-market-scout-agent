"""Mocked tests for Gemini tool-calling execution and direct-provider compatibility."""

from datetime import datetime, timezone
import json
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_google_genai import ChatGoogleGenerativeAI
import pytest

from app.config.settings import Settings
from app.runner import TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult
from app.services.llm.tool_executor import JobSearchToolExecutor


class _MockGeminiJobProvider(JobProvider):
    def __init__(self, postings: list[JobPosting]) -> None:
        self._postings = postings

    @property
    def provider_name(self) -> str:
        return "mock_adzuna_for_gemini"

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
        source="mock_adzuna_for_gemini",
        source_job_id=job_id,
        title="Data Analyst",
        company=company,
        location="Bengaluru, India",
        description=f"SQL, Python, and BI dashboards ({job_id}) in Bengaluru.",
        salary_min=1000000,
        salary_max=1400000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        posted_at=datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc),
        job_url=f"https://example.invalid/jobs/{job_id}",
    )


def test_mocked_gemini_bound_tool_calling_roundtrip(monkeypatch: pytest.MonkeyPatch) -> None:
    """[MOCKED] Real ChatGoogleGenerativeAI + bind_tools executes search_jobs via mocked generate."""
    settings = Settings(
        _env_file=None,
        LLM_PROVIDER="google",
        GOOGLE_API_KEY="fake-gemini-key-no-leak",
        GOOGLE_MODEL="gemini-2.5-flash",
    )
    gemini_model = ChatGoogleGenerativeAI(
        model=settings.google_model,
        google_api_key=settings.get_google_api_key(),
        temperature=0.0,
    )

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
                        "id": "gemini_call_1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="Found 1 Data Analyst posting in Bengaluru via search_jobs."),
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

    monkeypatch.setattr(ChatGoogleGenerativeAI, "_generate", fake_generate)

    executor = JobSearchToolExecutor(
        model=gemini_model,
        provider=_MockGeminiJobProvider([_mock_posting("gem-1", "GeminiTestCo")]),
        settings=settings,
    )
    res = executor.run("Find Data Analyst jobs in Bengaluru", force_first_tool_call=True)

    assert res.status == "completed"
    assert res.rounds_executed == 2
    assert len(res.postings) == 1
    assert res.postings[0]["source_job_id"] == "gem-1"
    assert "Found 1 Data Analyst posting" in res.final_text
    assert seen_kwargs[0]["tools"][0]["function"]["name"] == "search_jobs"
    assert seen_kwargs[0].get("tool_choice") == "search_jobs"
    assert seen_kwargs[1].get("tool_choice") is None

    # Confirm ToolMessage with matching tool_call_id reached Gemini on round 2
    round2_tool_msgs = [m for m in seen_histories[1] if isinstance(m, ToolMessage)]
    assert len(round2_tool_msgs) == 1
    assert round2_tool_msgs[0].tool_call_id == "gemini_call_1"
    payload = json.loads(str(round2_tool_msgs[0].content))
    assert payload["status"] == "ok"
    assert payload["returned_count"] == 1


def test_mocked_gemini_invalid_args_and_max_rounds(monkeypatch: pytest.MonkeyPatch) -> None:
    """[MOCKED] Invalid tool args and infinite tool loops are handled safely on Gemini."""
    settings = Settings(
        _env_file=None,
        LLM_PROVIDER="google",
        GOOGLE_API_KEY="fake-gemini-key-no-leak",
    )
    gemini_model = ChatGoogleGenerativeAI(
        model=settings.google_model,
        google_api_key=settings.get_google_api_key(),
        temperature=0.0,
    )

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
                                "id": "bad_call",
                                "type": "tool_call",
                            }
                        ],
                    )
                )
            ]
        )

    monkeypatch.setattr(ChatGoogleGenerativeAI, "_generate", always_bad_call)

    executor = JobSearchToolExecutor(
        model=gemini_model,
        provider=_MockGeminiJobProvider([]),
        settings=settings,
        max_rounds=2,
    )
    res = executor.run("Search jobs")
    assert res.status == "max_rounds_reached"
    assert res.rounds_executed == 2
    assert len(res.errors) >= 2
    assert "fake-gemini-key-no-leak" not in " ".join(res.errors)


def test_direct_provider_mode_works_without_any_llm_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct-provider LangGraph workflow works with zero Gemini or OpenAI keys."""
    for var in ("GOOGLE_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    runner = TalentMarketScoutRunner(
        provider=_MockGeminiJobProvider(
            [_mock_posting("dp-1", "Alpha"), _mock_posting("dp-2", "Beta")]
        ),
        fetch_mode="direct_provider",
    )
    res = runner.start_request(
        "Find Data Analyst jobs in Bengaluru, India.",
        thread_id="direct-no-llm-key",
        min_postings_target=2,
    )
    assert res.status == "completed"
    assert res.eligible_counts["demand"] == 2
