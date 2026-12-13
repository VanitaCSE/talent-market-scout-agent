"""Mocked diagnostic & zero-result pipeline tests (zero external API calls)."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import httpx
from langchain_core.messages import AIMessage
import pytest

from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.generator import TalentMarketBriefGenerator, classify_hiring_outlook
from app.config.settings import Settings
from app.quality.trust_assessor import JobTrustAssessor
from app.runner import TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.schemas.output import TalentMarketBrief
from app.services.job_providers.adzuna import AdzunaJobProvider, normalize_adzuna_where
from app.services.job_providers.base import JobProviderTransientError, JobSearchQuery
from app.services.llm.tool_executor import JobSearchToolExecutor
from app.tools.jobs_search import build_search_jobs_tool
from app.web.app import create_app


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    defaults: dict[str, Any] = {
        "_env_file": env_file,
        "APP_ALLOW_LIVE": True,
        "ADZUNA_APP_ID": "mock-id-secret",
        "ADZUNA_APP_KEY": "mock-key-secret",
        "GROQ_API_KEY": "mock-groq-secret",
        "ADZUNA_MAX_RETRIES": 0,
        "ADZUNA_MAX_PAGES": 1,
        "MAX_SEARCH_RETRIES": 0,
        "LIVE_ENFORCE_SINGLE_HTTP_REQUEST": True,
        "PUBLIC_LIVE_MAX_RESULTS": 5,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _valid_adzuna_payload() -> dict[str, Any]:
    now_iso = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "count": 42,
        "results": [
            {
                "id": "adz-ai-1",
                "title": "Senior AI Engineer",
                "company": {"display_name": "DeepTech India"},
                "location": {
                    "display_name": "Bangalore, Karnataka",
                    "area": ["India", "Karnataka", "Bangalore"],
                },
                "description": "Build LLM services with Python, PyTorch, and SQL.",
                "created": now_iso,
                "salary_min": 2400000,
                "salary_max": 3200000,
                "salary_is_predicted": "0",
                "redirect_url": "https://www.adzuna.in/details/adz-ai-1",
            },
            {
                "id": "adz-ai-2",
                "title": "Machine Learning Engineer",
                "company": {"display_name": "CloudAI Labs"},
                "location": {
                    "display_name": "Bengaluru, Karnataka",
                    "area": ["India", "Karnataka", "Bengaluru"],
                },
                "description": "Production ML pipelines in Python and Kubernetes.",
                "created": now_iso,
                "redirect_url": "https://www.adzuna.in/details/adz-ai-2",
            },
        ],
    }


def test_normalize_adzuna_where_strips_redundant_country_and_indian_state_suffixes() -> None:
    assert normalize_adzuna_where("Bengaluru, India", "in") == "Bengaluru"
    assert normalize_adzuna_where("Bengaluru, Karnataka, IND", "in") == "Bengaluru"
    assert normalize_adzuna_where("Mumbai, Maharashtra, India", "in") == "Mumbai"
    assert normalize_adzuna_where("Austin, TX, USA", "us") == "Austin, TX"
    assert normalize_adzuna_where("India", "in") is None
    assert normalize_adzuna_where("Remote", "in") is None


def test_valid_adzuna_response_with_missing_salary_through_tool_and_langgraph(
    tmp_path: Path,
) -> None:
    """Covers tests 1, 5, 6, 7, 8, 9: valid Adzuna JSON -> tool -> LangGraph -> relevance."""
    captured_where: list[str | None] = []
    settings = _settings(tmp_path)

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_where.append(request.url.params.get("where"))
        return httpx.Response(200, json=_valid_adzuna_payload())

    class _MockToolModel:
        def __init__(self) -> None:
            self.round = 0

        def bind_tools(self, _tools: list[Any], **_kwargs: Any) -> "_MockToolModel":
            return self

        def invoke(self, _messages: Any) -> AIMessage:
            if self.round == 0:
                self.round += 1
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_ai_1",
                            "name": "search_jobs",
                            "args": {
                                "job_role": "AI Engineer",
                                "location": "Bengaluru, Karnataka, IND",
                                "country": "in",
                                "seniority": "Senior",
                                "results_per_page": 5,
                                "page": 1,
                            },
                        }
                    ],
                )
            return AIMessage(content="Retrieved matching AI Engineer jobs.")

    async def _check_provider_and_tool() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        provider = AdzunaJobProvider(settings=settings, client=client)
        try:
            res = await provider.search(
                JobSearchQuery(query="AI Engineer", location="Bengaluru, Karnataka, IND", country="in")
            )
            assert len(res.postings) == 2
            assert res.total_results == 42
            assert res.postings[0].salary_is_disclosed is True
            assert res.postings[1].salary_is_disclosed is False
            assert captured_where[0] == "Bengaluru"
        finally:
            await client.aclose()

    asyncio.run(_check_provider_and_tool())

    # Tool wrapper test
    client_tool = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    provider_tool = AdzunaJobProvider(settings=settings, client=client_tool)
    try:
        tool = build_search_jobs_tool(provider=provider_tool)
        out = tool.invoke({"job_role": "AI Engineer", "location": "Bengaluru, India", "country": "in"})
        assert out["status"] == "ok"
        assert out["total_results"] == 42
        assert len(out["postings"]) == 2
    finally:
        asyncio.run(client_tool.aclose())

    # End-to-end LangGraph runner with mocked HTTP + mocked tool-calling model
    client_graph = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    provider_graph = AdzunaJobProvider(settings=settings, client=client_graph)
    try:
        runner = TalentMarketScoutRunner(
            provider=provider_graph,
            chat_model=_MockToolModel(),
            fetch_mode="llm_tool_calling",
        )
        run_res = runner.start_request(
            {
                "job_role": "AI Engineer",
                "seniority": "Senior",
                "location": "Bengaluru, Karnataka, IND",
                "country": "in",
            },
            thread_id="ai-eng-mock-1",
            min_postings_target=2,
            max_retries=0,
            initial_metadata={"single_http_request_guard": True},
        )
        assert run_res.retrieved_count == 2
        assert run_res.eligible_counts["demand"] == 2
        assert run_res.eligible_counts["skills"] == 2
        assert run_res.eligible_counts["salary"] == 1
        assert provider_graph.outbound_http_requests_count == 1
    finally:
        asyncio.run(client_graph.aclose())


def test_empty_api_results_vs_invalid_payload_vs_api_error(tmp_path: Path) -> None:
    """Covers tests 2, 3, 4, 12: distinguish valid 200 empty, invalid structure, and API errors."""
    settings = _settings(tmp_path)

    # 2. Successful 200 empty response -> Insufficient evidence outlook, NEVER Hard to fill
    class _EmptyToolModel:
        def __init__(self) -> None:
            self.round = 0

        def bind_tools(self, _tools: list[Any], **_kwargs: Any) -> "_EmptyToolModel":
            return self

        def invoke(self, _messages: Any) -> AIMessage:
            if self.round == 0:
                self.round += 1
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_empty_1",
                            "name": "search_jobs",
                            "args": {
                                "job_role": "Data Analytics Engineer",
                                "location": "Bengaluru, India",
                                "country": "in",
                                "results_per_page": 5,
                                "page": 1,
                            },
                        }
                    ],
                )
            return AIMessage(content="Provider returned 0 results.")

    client_empty = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"count": 0, "results": []}))
    )
    provider_empty = AdzunaJobProvider(settings=settings, client=client_empty)
    try:
        app_empty = create_app(
            settings=settings,
            injected_provider=provider_empty,
            injected_chat_model=_EmptyToolModel(),
        )
        with TestClient(app_empty) as client:
            res = client.post(
                "/api/runs",
                json={
                    "job_role": "Data Analytics Engineer",
                    "seniority": "Senior",
                    "location": "Bengaluru, India",
                    "country": "in",
                    "mode": "live",
                    "provider_mode": "llm_tool_calling",
                },
            ).json()
            assert res["status"] == "completed_with_warnings"
            assert res["retrieved_count"] == 0
            assert "HTTP 200: 0 matching postings" in res["data_source_label"]
            assert res["warnings"]
            brief = TalentMarketBrief.model_validate(res["talent_market_brief"])
            assert brief.data_quality_and_confidence.confidence.level == "LOW"
            assert brief.hiring_outlook.rating == "Insufficient evidence"
            assert brief.hiring_outlook.rating != "Hard to fill"
            assert brief.recommendation_summary is not None
            assert brief.recommendation_summary.suggested_job_title == "Senior Data Analytics Engineer"
            assert brief.recommendation_summary.top_skills == []
    finally:
        asyncio.run(client_empty.aclose())

    # 3. Invalid response structure (missing results list) raises transient error -> status="failed"
    client_bad = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"count": 5, "items": []}))
    )
    provider_bad = AdzunaJobProvider(settings=settings, client=client_bad)
    try:
        with pytest.raises(JobProviderTransientError):
            asyncio.run(provider_bad.search(JobSearchQuery(query="AI Engineer", country="in")))
    finally:
        asyncio.run(client_bad.aclose())

    # 4. HTTP 401 API error -> failed status cleanly without exposing credentials
    client_err = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(401, json={"error": "denied"}))
    )
    provider_err = AdzunaJobProvider(settings=settings, client=client_err)
    try:
        app_err = create_app(
            settings=settings,
            injected_provider=provider_err,
            injected_chat_model=_EmptyToolModel(),
        )
        with TestClient(app_err) as client:
            res_err = client.post(
                "/api/runs",
                json={
                    "job_role": "AI Engineer",
                    "location": "Bengaluru, India",
                    "country": "in",
                    "mode": "live",
                    "provider_mode": "llm_tool_calling",
                },
            ).json()
            assert res_err["status"] == "failed"
            assert res_err["retrieved_count"] == 0
            assert "401" in (res_err["error_message"] or "")
            assert "mock-id-secret" not in str(res_err)
            assert "mock-key-secret" not in str(res_err)
    finally:
        asyncio.run(client_err.aclose())


def test_llm_no_tool_call_reports_error_rather_than_silent_empty() -> None:
    """If LLM returns text on round 1 without calling search_jobs, executor records an error."""
    class _RefusingModel:
        def bind_tools(self, _tools: list[Any], **_kwargs: Any) -> "_RefusingModel":
            return self

        def invoke(self, _messages: Any) -> AIMessage:
            return AIMessage(content="I will answer without calling any tool.")

    executor = JobSearchToolExecutor(model=_RefusingModel())
    exec_res = executor.run("Find AI Engineer jobs", force_first_tool_call=True)
    assert exec_res.retrieval_outcome == "no_tool_call"
    assert exec_res.errors
    assert "without invoking the search_jobs tool" in exec_res.errors[0]


def test_all_postings_rejected_by_relevance_yields_explicit_diagnostics_and_insufficient_evidence(
    tmp_path: Path,
) -> None:
    """Covers tests 10, 11, 12: all postings filtered out -> retrieved>0, eligible=0, explicit diagnosis."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    now_iso = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    irrelevant_payload = {
        "count": 2,
        "results": [
            {
                "id": "irr-1",
                "title": "Delivery Driver",
                "company": {"display_name": "Logistics Co"},
                "location": {"display_name": "London, UK", "area": ["UK", "London"]},
                "description": "Van delivery driver shifts.",
                "created": now_iso,
                "redirect_url": "https://www.adzuna.co.uk/details/irr-1",
            }
        ],
    }
    assessor = JobTrustAssessor(target_role="AI Engineer", target_location="Bengaluru", target_country="in")
    posting = JobPosting(
        source="adzuna",
        source_job_id="irr-1",
        title="Delivery Driver",
        company="Logistics Co",
        location="London, UK",
        country="UK",
        description="Van delivery driver shifts.",
        posted_at=now - timedelta(days=1),
    )
    report = assessor.assess_batch([posting], reference_now=now)
    assert report.irrelevant_count == 1
    assert report.eligible_for_demand == 0

    analytics = MarketAnalyticsEngine().analyze([posting], assessments=report.assessments, reference_now=now)
    outlook = classify_hiring_outlook(analytics)
    assert outlook.rating == "Insufficient evidence"
    assert "0 remained eligible" in outlook.explanation.lower()

    # End-to-end through web app confirming status & label distinguish filtered-out vs API-empty
    settings = _settings(tmp_path)
    client_irr = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json=irrelevant_payload))
    )
    provider_irr = AdzunaJobProvider(settings=settings, client=client_irr)

    class _MockTool:
        def __init__(self) -> None:
            self.round = 0

        def bind_tools(self, _tools: list[Any], **_kwargs: Any) -> "_MockTool":
            return self

        def invoke(self, _messages: Any) -> AIMessage:
            if self.round == 0:
                self.round += 1
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_irr_1",
                            "name": "search_jobs",
                            "args": {"job_role": "AI Engineer", "location": "Bengaluru", "country": "in"},
                        }
                    ],
                )
            return AIMessage(content="Done.")

    try:
        app = create_app(settings=settings, injected_provider=provider_irr, injected_chat_model=_MockTool())
        with TestClient(app) as client:
            res = client.post(
                "/api/runs",
                json={
                    "job_role": "AI Engineer",
                    "location": "Bengaluru",
                    "country": "in",
                    "mode": "live",
                    "provider_mode": "llm_tool_calling",
                },
            ).json()
            assert res["retrieved_count"] == 1
            assert res["eligible_counts"]["demand"] == 0
            assert "0 retained after quality/relevance filters" in res["data_source_label"]
            assert any("0 remained eligible" in w for w in res["warnings"])
            brief = TalentMarketBrief.model_validate(res["talent_market_brief"])
            assert brief.hiring_outlook.rating == "Insufficient evidence"
            assert brief.data_quality_and_confidence.confidence.level == "LOW"
            assert brief.executive_summary.important_limitations
    finally:
        asyncio.run(client_irr.aclose())

    # Confirm brief generator leaves demand unbiased on zero retrieved postings
    empty_analytics = MarketAnalyticsEngine().analyze([], reference_now=now)
    empty_brief = TalentMarketBriefGenerator().generate(
        analytics=empty_analytics,
        normalized_request={"job_role": "Data Analytics Engineer", "seniority": "Lead", "location": "Bengaluru, India"},
        data_source="adzuna",
        total_api_matches=0,
    )
    assert empty_brief.hiring_outlook.rating == "Insufficient evidence"
    assert "does not prove low market demand" in " ".join(empty_brief.executive_summary.main_observations)
    assert empty_brief.recommendation_summary is not None
    assert empty_brief.recommendation_summary.suggested_job_title == "Lead Data Analytics Engineer"
    assert empty_brief.recommendation_summary.top_skills == []
