"""Tests for LangGraph analyse_market integration across direct and tool-calling modes."""

from datetime import datetime, timezone
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage
from langgraph.types import Command

from app.analytics.models import MarketAnalyticsResult
from app.runner import TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult


class _FixtureAnalyticsProvider(JobProvider):
    @property
    def provider_name(self) -> str:
        return "fixture_provider"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
        postings = [
            JobPosting(
                source=self.provider_name,
                source_job_id="lg-1",
                title="Data Analyst",
                company="Alpha Analytics",
                city="Bengaluru",
                location="Bengaluru, India",
                description="Python, SQL, and Tableau analytics.",
                salary_min=1000000,
                salary_max=1400000,
                salary_currency="INR",
                salary_period="annual",
                salary_is_disclosed=True,
                posted_at=now,
                job_url="https://example.invalid/lg-1",
            ),
            JobPosting(
                source=self.provider_name,
                source_job_id="lg-2",
                title="Data Analyst",
                company="Beta Tech",
                city="Bengaluru",
                location="Bengaluru, India",
                description="SQL, Excel, and Communication skills.",
                posted_at=now,
                job_url="https://example.invalid/lg-2",
            ),
        ]
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=2,
            pages_fetched=1,
            postings=postings,
        )


class _MockToolModel:
    def __init__(self) -> None:
        self._turn = 0

    def bind_tools(self, _tools: list[Any], **_: Any) -> "_MockToolModel":
        return self

    def invoke(self, _messages: list[BaseMessage]) -> AIMessage:
        self._turn += 1
        if self._turn == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_jobs",
                        "args": {"job_role": "Data Analyst", "location": "Bengaluru, India"},
                        "id": "call_analytics_1",
                        "type": "tool_call",
                    }
                ],
            )
        return AIMessage(content="Fetched 2 postings.")


def test_langgraph_direct_provider_mode_runs_analytics_without_llm_keys(
    monkeypatch: Any,
) -> None:
    """Direct-provider mode runs HITL + quality + deterministic analytics with zero LLM keys."""
    for var in ("GROQ_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    runner = TalentMarketScoutRunner(
        provider=_FixtureAnalyticsProvider(),
        fetch_mode="direct_provider",
    )

    paused = runner.start_request(
        "Find engineering jobs.",
        thread_id="analytics-hitl-thread",
        min_postings_target=2,
    )
    assert paused.interrupted is True

    resumed = runner.resume_request(
        thread_id="analytics-hitl-thread",
        answers={"job_role": "Data Analyst", "location": "Bengaluru, India"},
    )
    assert resumed.status == "completed"
    assert resumed.analytics_report is not None

    report = MarketAnalyticsResult.model_validate(resumed.analytics_report)
    assert report.counts.eligible_for_demand == 2
    assert report.counts.eligible_for_salary == 1
    assert report.salary.status == "available"
    assert report.salary.groups[0].median_salary == 1200000.0
    assert "SQL" in report.skills.top_skills


def test_langgraph_llm_tool_calling_mode_produces_analytics_report() -> None:
    """[MOCKED] llm_tool_calling mode populates analytics_report at workflow completion."""
    runner = TalentMarketScoutRunner(
        provider=_FixtureAnalyticsProvider(),
        chat_model=_MockToolModel(),
        fetch_mode="llm_tool_calling",
    )
    res = runner.start_request(
        "Find Data Analyst jobs in Bengaluru, India.",
        thread_id="analytics-tool-thread",
        min_postings_target=2,
    )
    assert res.status == "completed"
    assert res.analytics_report is not None
    report = MarketAnalyticsResult.model_validate(res.analytics_report)
    assert report.demand.unique_eligible_count == 2
    assert report.employers.unique_known_employers == 2
