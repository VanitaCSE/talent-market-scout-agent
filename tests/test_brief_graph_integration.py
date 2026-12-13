"""End-to-end LangGraph integration tests for generate_brief, fallback safety, and HITL."""

from datetime import datetime, timedelta, timezone
import json
from typing import Any

from langchain_core.messages import AIMessage

from app.nodes.brief import generate_brief
from app.runner import TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.schemas.output import TalentMarketBrief
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult


class _MockProvider(JobProvider):
    def __init__(self, postings: list[JobPosting]) -> None:
        self._postings = postings

    @property
    def provider_name(self) -> str:
        return "mock_provider"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=len(self._postings),
            pages_fetched=1,
            postings=self._postings,
        )


def _fixtures() -> list[JobPosting]:
    now = datetime.now(timezone.utc)
    return [
        JobPosting(
            source="mock_provider",
            source_job_id=f"g-{i}",
            title="Data Analyst",
            company=f"Mock Co {i}",
            city="Bengaluru",
            location="Bengaluru, India",
            description=f"Unique opening {i}: SQL, Python, Tableau, Communication.",
            salary_min=900000 + i * 50000,
            salary_max=1300000 + i * 50000,
            salary_currency="INR",
            salary_period="annual",
            salary_is_disclosed=True,
            posted_at=now - timedelta(days=i + 1),
            job_url=f"https://example.invalid/g/{i}",
        )
        for i in range(6)
    ]


class _BrokenNarrativeModel:
    def with_structured_output(self, _schema: Any) -> "_BrokenNarrativeModel":
        return self

    def invoke(self, _messages: Any) -> Any:
        raise RuntimeError("Simulated narrative LLM failure")


def test_generate_brief_node_handles_missing_analytics_report_safely() -> None:
    """Direct node invocation with missing analytics_report produces valid empty brief."""
    out = generate_brief({"normalized_request": {"job_role": "Data Analyst", "location": "Pune"}})
    brief = TalentMarketBrief.model_validate(out["talent_market_brief"])
    assert brief.metadata.unique_eligible_postings == 0
    assert brief.data_quality_and_confidence.confidence.level == "LOW"
    assert isinstance(out["report_json"], str)
    assert isinstance(out["report_markdown"], str)


def test_langgraph_hitl_and_brief_generation_preserve_analytics_on_narrative_failure() -> None:
    """Ambiguous request pauses via interrupt(), resumes same thread, runs analytics + brief."""
    runner = TalentMarketScoutRunner(
        provider=_MockProvider(_fixtures()),
        fetch_mode="direct_provider",
        narrative_model=_BrokenNarrativeModel(),
        enable_llm_narrative=True,
    )

    paused = runner.start_request("Find engineering roles", thread_id="brief-hitl-thread", min_postings_target=5)
    assert paused.interrupted is True
    assert paused.talent_market_brief is None

    resumed = runner.resume_request(
        "brief-hitl-thread",
        answers={"job_role": "Data Analyst", "location": "Bengaluru, India"},
    )
    assert resumed.interrupted is False
    assert resumed.status == "completed"
    # Narrative failure falls back cleanly without breaking analytics_report
    assert resumed.analytics_report is not None
    assert resumed.talent_market_brief is not None
    assert resumed.report_json is not None
    assert resumed.report_markdown is not None

    brief = TalentMarketBrief.model_validate(resumed.talent_market_brief)
    assert brief.metadata.is_synthetic_data is True
    assert brief.metadata.narrative_mode == "deterministic_fallback"
    assert brief.metadata.unique_eligible_postings == 6
    assert "SYNTHETIC FIXTURE DEMONSTRATION" in resumed.report_markdown

    # JSON output matches validated brief
    reparsed = TalentMarketBrief.model_validate(json.loads(resumed.report_json))
    assert reparsed.metadata.requested_role == "Data Analyst"


class _MockToolAndNarrativeChatModel:
    """Supports both bind_tools tool execution and optional narrative step."""

    def __init__(self) -> None:
        self._tool_round = 0

    def bind_tools(self, _tools: list[Any], **_kwargs: Any) -> "_MockToolAndNarrativeChatModel":
        return self

    def invoke(self, _messages: Any) -> AIMessage:
        if self._tool_round == 0:
            self._tool_round += 1
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_brief_1",
                        "name": "search_jobs",
                        "args": {
                            "job_role": "Data Analyst",
                            "location": "Bengaluru, India",
                            "country": "in",
                            "days_back": 30,
                            "page": 1,
                            "results_per_page": 10,
                        },
                    }
                ],
            )
        return AIMessage(content="Fetched 6 Data Analyst postings via tool calling.")


def test_langgraph_llm_tool_calling_mode_produces_brief_outputs() -> None:
    """llm_tool_calling mode populates talent_market_brief, report_markdown, and report_json."""
    runner = TalentMarketScoutRunner(
        provider=_MockProvider(_fixtures()),
        chat_model=_MockToolAndNarrativeChatModel(),
        fetch_mode="llm_tool_calling",
    )
    res = runner.start_request(
        "Find Data Analyst jobs in Bengaluru, India",
        thread_id="brief-tool-thread",
        min_postings_target=5,
    )
    assert res.status == "completed"
    assert res.talent_market_brief is not None
    assert res.report_markdown is not None
    assert res.report_json is not None
    brief = TalentMarketBrief.model_validate(res.talent_market_brief)
    assert brief.metadata.narrative_mode == "deterministic_template"
    assert brief.skills_insights.eligible_posting_count == 6
