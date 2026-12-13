"""Tests for 25-posting retrieval capacity, budgets, pagination, retries, and 200-item analytics batching."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.renderer import render_brief_json, render_brief_markdown
from app.config.settings import Settings
from app.nodes.search_planning import build_search_plan
from app.quality.trust_assessor import JobTrustAssessor
from app.runner import TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.schemas.output import TalentMarketBrief
from app.services.job_providers.adzuna import AdzunaJobProvider, OutboundHttpRequestBudget
from app.services.job_providers.base import (
    JobProvider,
    JobProviderRateLimitError,
    JobProviderRequestLimitError,
    JobSearchQuery,
    JobSearchResult,
)
from app.web.app import create_app


_ROOT = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    defaults: dict[str, Any] = {
        "_env_file": env_file,
        "ADZUNA_APP_ID": "test-adzuna-id-secret",
        "ADZUNA_APP_KEY": "test-adzuna-key-secret",
        "GROQ_API_KEY": "test-groq-key-secret",
        "LLM_PROVIDER": "groq",
        "APP_ALLOW_LIVE": True,
        "LIVE_ENFORCE_SINGLE_HTTP_REQUEST": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _adzuna_page_items(
    *,
    start_idx: int,
    count: int,
    title: str = "Data Analyst",
    location: str = "Bengaluru, India",
    salary_min: float | None = 1200000.0,
    salary_max: float | None = 1800000.0,
) -> list[dict[str, Any]]:
    now_iso = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat().replace("+00:00", "Z")
    items: list[dict[str, Any]] = []
    for offset in range(count):
        idx = start_idx + offset
        item: dict[str, Any] = {
            "id": f"adz-{idx}",
            "title": title,
            "description": "Data Analyst role requiring Python, SQL, Tableau, Power BI, and Excel reporting.",
            "redirect_url": f"https://example.invalid/jobs/{idx}",
            "created": now_iso,
            "company": {"display_name": f"Analytics Corp {idx}"},
            "location": {"display_name": location, "area": ["India", "Karnataka", "Bengaluru"]},
            "contract_time": "full_time",
            "salary_is_predicted": "0",
        }
        if salary_min is not None and salary_max is not None:
            item["salary_min"] = salary_min + (idx * 10000)
            item["salary_max"] = salary_max + (idx * 10000)
        items.append(item)
    return items


def _make_posting(
    idx: int,
    *,
    title: str = "Data Analyst",
    location: str = "Bengaluru, India",
    salary_min: float | None = 1100000.0,
    salary_max: float | None = 1600000.0,
    age_days: int = 3,
    description: str = "Analyze metrics using Python, SQL, Tableau, and Power BI.",
) -> JobPosting:
    now = datetime.now(timezone.utc)
    return JobPosting(
        source="adzuna",
        source_job_id=f"job-{idx}",
        title=title,
        company=f"Employer {idx}",
        location=location,
        work_mode="hybrid" if idx % 2 == 0 else "onsite",
        employment_type="full_time",
        description=description,
        salary_min=salary_min,
        salary_max=salary_max,
        salary_currency="INR" if salary_min is not None else None,
        salary_period="annual" if salary_min is not None else None,
        salary_is_disclosed=salary_min is not None,
        salary_is_predicted=False,
        posted_at=now - timedelta(days=age_days),
        job_url=f"https://example.invalid/job/{idx}",
        retrieved_at=now,
    )


def test_default_retrieval_and_batching_settings(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    settings = Settings(_env_file=env_file)

    assert settings.target_posting_count == 25
    assert settings.min_sufficient_postings == 25
    assert settings.max_raw_postings == 50
    assert settings.max_search_attempts == 3
    assert settings.max_search_retries == 2
    assert settings.max_http_requests == 5
    assert settings.analysis_batch_size == 200
    assert settings.public_live_max_results == 25
    assert settings.adzuna_results_per_page == 50
    assert settings.adzuna_max_pages == 5
    assert settings.live_enforce_single_http_request is False

    env_example = (_ROOT / ".env.example").read_text(encoding="utf-8")
    for line in (
        "TARGET_POSTING_COUNT=25",
        "MAX_RAW_POSTINGS=50",
        "MAX_SEARCH_ATTEMPTS=3",
        "MAX_SEARCH_RETRIES=2",
        "MAX_HTTP_REQUESTS=5",
        "ANALYSIS_BATCH_SIZE=200",
        "PUBLIC_LIVE_MAX_RESULTS=25",
    ):
        assert line in env_example


def test_adzuna_pagination_deduplication_and_raw_cap(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, MAX_HTTP_REQUESTS=5)
    calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        page_num = 1 if "/search/1" in str(request.url) else 2
        if page_num == 1:
            items = _adzuna_page_items(start_idx=1, count=15)
        else:
            # First 5 items duplicate page 1 IDs; next 15 are unique (total 30 raw seen, 25 unique).
            items = _adzuna_page_items(start_idx=1, count=5) + _adzuna_page_items(start_idx=16, count=15)
        return httpx.Response(200, json={"count": 120, "results": items})

    async def _run() -> JobSearchResult:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        provider = AdzunaJobProvider(settings=settings, client=client)
        try:
            return await provider.search(
                JobSearchQuery(
                    query="Data Analyst",
                    location="Bengaluru",
                    country="in",
                    results_per_page=15,
                    max_pages=4,
                    max_raw_postings=25,
                )
            )
        finally:
            await client.aclose()

    result = asyncio.run(_run())
    assert calls == 2
    assert result.pages_fetched == 2
    assert result.total_results == 120
    assert len(result.postings) == 25
    assert len({p.source_job_id for p in result.postings}) == 25


def test_runner_reaches_target_25_across_retries_with_relevance_and_stops_early() -> None:
    """Initial + retry 1 reach >= 25 eligible postings after relevance/duplicate removal; retry 2 is not run."""
    calls: list[dict[str, Any]] = []

    class _RetryingProvider(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            calls.append({"query": query.query, "page": query.page, "results_per_page": query.results_per_page})
            if len(calls) == 1:
                # 16 relevant + 2 irrelevant + 2 duplicates = 20 raw, 16 relevant eligible (< 25)
                relevant = [_make_posting(i, title="Data Analyst") for i in range(1, 17)]
                irrelevant = [
                    _make_posting(101, title="Registered Nurse", location="Bengaluru, India"),
                    _make_posting(102, title="Senior Data Analyst", location="London, UK"),
                ]
                dup = [_make_posting(1, title="Data Analyst"), _make_posting(2, title="Data Analyst")]
                return JobSearchResult(
                    provider="adzuna",
                    query=query,
                    total_results=111,
                    pages_fetched=1,
                    postings=[*relevant, *irrelevant, *dup],
                )
            if len(calls) == 2:
                # Next query yields 12 unique relevant postings -> cumulative 28 >= 25
                more = [_make_posting(i, title="Business Intelligence Analyst") for i in range(20, 32)]
                return JobSearchResult(
                    provider="adzuna",
                    query=query,
                    total_results=111,
                    pages_fetched=1,
                    postings=more,
                )
            return JobSearchResult(provider="adzuna", query=query, total_results=111, pages_fetched=1, postings=[])

    runner = TalentMarketScoutRunner(provider=_RetryingProvider(), fetch_mode="direct_provider")
    result = runner.start_request(
        {
            "job_role": "Data Analyst",
            "location": "Bengaluru",
            "country": "in",
            "currency": "INR",
            "seniority": "mid",
            "work_mode": "hybrid",
            "max_results": 25,
        },
        thread_id="test-target-25-retry",
        min_postings_target=25,
        max_retries=2,
        initial_metadata={
            "max_raw_postings": 50,
            "max_http_requests": 5,
            "max_search_attempts": 3,
        },
    )

    assert result.search_attempt == 2  # Initial + 1 retry (retry 2 skipped)
    assert result.status == "completed"
    brief_dict = result.talent_market_brief
    assert brief_dict is not None
    brief = TalentMarketBrief.model_validate(brief_dict)
    assert brief.metadata.unique_eligible_postings == 28
    assert brief.metadata.target_eligible_postings == 25
    assert brief.metadata.target_reached is True
    assert brief.metadata.search_attempts == 2
    assert brief.run_notes.retries == 1
    assert brief.run_notes.total_api_matches == 111
    assert brief.run_notes.irrelevant_excluded_count == 2


def test_runner_stops_at_max_raw_cap_50_and_reports_honest_diagnostics() -> None:
    """When 50 raw postings yield <25 relevant postings, stop at max_raw_postings without extra retries."""
    calls = 0

    class _RawCapProvider(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            nonlocal calls
            calls += 1
            # 12 relevant + 38 off-role postings = 50 raw postings (hits max_raw_postings=50)
            relevant = [_make_posting(i, title="Data Analyst") for i in range(1, 13)]
            off_role = [_make_posting(200 + i, title="Warehouse Forklift Operator") for i in range(38)]
            return JobSearchResult(
                provider="adzuna",
                query=query,
                total_results=140,
                pages_fetched=2,
                postings=[*relevant, *off_role],
            )

    runner = TalentMarketScoutRunner(provider=_RawCapProvider(), fetch_mode="direct_provider")
    result = runner.start_request(
        {
            "job_role": "Data Analyst",
            "location": "Bengaluru",
            "country": "in",
            "seniority": "mid",
            "work_mode": "hybrid",
            "max_results": 25,
        },
        thread_id="test-raw-cap-50",
        min_postings_target=25,
        max_retries=2,
        initial_metadata={"max_raw_postings": 50, "max_http_requests": 5, "max_search_attempts": 3},
    )

    assert calls == 1
    assert result.status == "completed_with_warnings"
    assert result.talent_market_brief is not None
    brief = TalentMarketBrief.model_validate(result.talent_market_brief)
    assert brief.metadata.unique_eligible_postings == 12
    assert brief.metadata.target_reached is False
    assert "raw posting cap" in (brief.metadata.retrieval_stop_reason or "").lower()


def test_runner_stops_at_max_two_broadening_retries_when_target_not_reached() -> None:
    calls = 0

    class _SmallResultsProvider(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            nonlocal calls
            calls += 1
            base = calls * 10
            postings = [_make_posting(base + i, title="Data Analyst") for i in range(1, 3)]
            return JobSearchResult(
                provider="adzuna",
                query=query,
                total_results=12,
                pages_fetched=1,
                postings=postings,
            )

    runner = TalentMarketScoutRunner(provider=_SmallResultsProvider(), fetch_mode="direct_provider")
    result = runner.start_request(
        {
            "job_role": "Data Analyst",
            "location": "Bengaluru",
            "country": "in",
            "seniority": "mid",
            "work_mode": "onsite",
            "max_results": 25,
        },
        thread_id="test-max-2-retries",
        min_postings_target=25,
        max_retries=2,
        initial_metadata={"max_raw_postings": 50, "max_http_requests": 5, "max_search_attempts": 3},
    )

    assert result.search_attempt == 3  # 1 initial + 2 broadening retries
    assert result.status == "completed_with_warnings"
    assert result.talent_market_brief is not None
    brief = TalentMarketBrief.model_validate(result.talent_market_brief)
    assert brief.metadata.search_attempts == 3
    assert brief.run_notes.retries == 2
    assert brief.metadata.unique_eligible_postings < 25
    assert brief.metadata.target_reached is False


def test_http_budget_exhaustion_preserves_partial_results_cleanly(tmp_path: Path) -> None:
    """Multi-page pagination stops cleanly at budget exhaustion and preserves page 1 postings."""
    settings = _make_settings(tmp_path, MAX_HTTP_REQUESTS=2)
    budget = OutboundHttpRequestBudget(max_requests=2)
    calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"count": 90, "results": _adzuna_page_items(start_idx=calls * 100, count=10)},
        )

    async def _run() -> JobSearchResult:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        provider = AdzunaJobProvider(settings=settings, client=client, request_budget=budget)
        try:
            return await provider.search(
                JobSearchQuery(
                    query="Data Analyst",
                    location="Bengaluru",
                    country="in",
                    results_per_page=10,
                    max_pages=4,
                    max_raw_postings=50,
                )
            )
        finally:
            await client.aclose()

    result = asyncio.run(_run())
    assert calls == 2
    assert budget.count == 2
    assert len(result.postings) == 20
    assert any("budget" in w.lower() for w in result.warnings)


def test_rate_limit_429_and_zero_results_fail_safely_without_mock_fallback(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, ADZUNA_MAX_RETRIES=0, MAX_HTTP_REQUESTS=3)

    def _handler_429(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": "rate_limit"})

    async def _no_sleep(_seconds: float) -> None:
        return None

    async def _run_429() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler_429))
        provider = AdzunaJobProvider(settings=settings, client=client, sleep_fn=_no_sleep)
        try:
            with pytest.raises(JobProviderRateLimitError):
                await provider.search(JobSearchQuery(query="Data Analyst", location="Bengaluru", country="in"))
        finally:
            await client.aclose()

    asyncio.run(_run_429())

    # Zero-result live response must complete honestly with 0 postings and NO synthetic fallback.
    def _handler_zero(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"count": 0, "results": []})

    async def _run_zero() -> JobSearchResult:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler_zero))
        provider = AdzunaJobProvider(settings=settings, client=client)
        try:
            return await provider.search(JobSearchQuery(query="Data Analyst", location="Bengaluru", country="in"))
        finally:
            await client.aclose()

    zero_result = asyncio.run(_run_zero())
    assert zero_result.total_results == 0
    assert zero_result.postings == []


def test_single_http_request_guard_with_public_live_25_enforces_one_get(tmp_path: Path) -> None:
    settings = _make_settings(
        tmp_path,
        APP_ALLOW_LIVE=True,
        PUBLIC_LIVE_MAX_RESULTS=25,
        LIVE_ENFORCE_SINGLE_HTTP_REQUEST=True,
        MAX_SEARCH_RETRIES=2,
        MAX_HTTP_REQUESTS=5,
    )
    outbound_gets = 0

    def _handler(_request: httpx.Request) -> httpx.Response:
        nonlocal outbound_gets
        outbound_gets += 1
        return httpx.Response(200, json={"count": 111, "results": _adzuna_page_items(start_idx=1, count=10)})

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    provider = AdzunaJobProvider(settings=settings, client=http_client)

    class _MockGroqModel:
        def __init__(self) -> None:
            self.round = 0

        def bind_tools(self, _tools: list[Any], **_kwargs: Any) -> "_MockGroqModel":
            return self

        def invoke(self, _messages: Any) -> AIMessage:
            if self.round == 0:
                self.round += 1
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_1",
                            "name": "search_jobs",
                            "args": {
                                "job_role": "Data Analyst",
                                "location": "Bengaluru",
                                "country": "in",
                                "days_back": 30,
                                "page": 1,
                                "results_per_page": 25,
                                "max_pages": 1,
                            },
                        }
                    ],
                )
            return AIMessage(content="Fetched initial postings.")

    app = create_app(
        settings=settings,
        injected_provider=provider,
        injected_chat_model=_MockGroqModel(),
    )
    try:
        with TestClient(app) as client:
            res = client.post(
                "/api/runs",
                json={"job_role": "Data Analyst", "location": "Bengaluru", "country": "in", "mode": "live"},
            )
            assert res.status_code == 200
            body = res.json()
            assert outbound_gets == 1
            assert body["adzuna_http_requests_count"] == 1
            assert body["talent_market_brief"]["metadata"]["is_synthetic_data"] is False
            assert body["talent_market_brief"]["metadata"]["unique_eligible_postings"] == 10
            assert body["talent_market_brief"]["metadata"]["target_eligible_postings"] == 25
            assert body["talent_market_brief"]["metadata"]["target_reached"] is False
            assert body["talent_market_brief"]["run_notes"]["http_requests_count"] == 1
            # Extra direct multi-page call must fail before hitting network
            with pytest.raises(JobProviderRequestLimitError):
                asyncio.run(
                    provider.search(
                        JobSearchQuery(query="Data Analyst", location="Bengaluru", country="in", max_pages=2)
                    )
                )
            assert outbound_gets == 1
    finally:
        asyncio.run(http_client.aclose())


def test_deterministic_analytics_at_25_50_and_225_postings() -> None:
    for size in (25, 50, 225):
        postings = [
            _make_posting(
                i,
                title="Data Analyst",
                salary_min=1000000.0 + (i % 10) * 50000.0,
                salary_max=1500000.0 + (i % 10) * 50000.0,
                age_days=(i % 25) + 1,
            )
            for i in range(1, size + 1)
        ]
        assessor = JobTrustAssessor(
            stale_days=45,
            exclude_stale_from_analysis=True,
            expected_currency="INR",
            target_role="Data Analyst",
            title_variants=["Data Analyst"],
            target_location="Bengaluru",
            target_country="in",
        )
        assessment_result = assessor.assess_batch(postings)
        eligible_demand = [
            p for p, a in zip(postings, assessment_result.assessments, strict=True) if a.eligibility.demand
        ]
        eligible_assessments = [a for a in assessment_result.assessments if a.eligibility.demand]
        batched = MarketAnalyticsEngine(chunk_size=200).analyze(
            eligible_demand,
            assessments=eligible_assessments,
            expected_currency="INR",
        )
        single_pass = MarketAnalyticsEngine(chunk_size=500).analyze(
            eligible_demand,
            assessments=eligible_assessments,
            expected_currency="INR",
        )
        assert batched.demand.unique_eligible_count == size
        assert batched.demand.by_role == single_pass.demand.by_role
        assert len(batched.salary.groups) == 1
        assert len(single_pass.salary.groups) == 1
        assert batched.salary.groups[0].median_salary == single_pass.salary.groups[0].median_salary
        assert batched.salary.groups[0].percentile_25 == single_pass.salary.groups[0].percentile_25
        assert batched.salary.groups[0].percentile_75 == single_pass.salary.groups[0].percentile_75
        assert [(s.skill, s.count) for s in batched.skills.skills] == [
            (s.skill, s.count) for s in single_pass.skills.skills
        ]
        assert (
            batched.recency.within_7_days,
            batched.recency.days_8_to_30,
            batched.recency.older_than_30_days,
        ) == (
            single_pass.recency.within_7_days,
            single_pass.recency.days_8_to_30,
            single_pass.recency.older_than_30_days,
        )
        if size == 225:
            assert batched.metadata.chunks_processed == 2


def test_json_and_markdown_diagnostics_and_no_secret_leakage() -> None:
    postings = [_make_posting(i, title="Data Analyst") for i in range(1, 26)]

    provider_calls = 0

    class _Provider(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        @property
        def outbound_http_requests_count(self) -> int:
            return 2

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            nonlocal provider_calls
            provider_calls += 1
            batch = postings if provider_calls == 1 else []
            return JobSearchResult(
                provider="adzuna",
                query=query,
                total_results=111,
                pages_fetched=2 if provider_calls == 1 else 0,
                postings=batch,
            )

    runner = TalentMarketScoutRunner(provider=_Provider(), fetch_mode="direct_provider")
    result = runner.start_request(
        {
            "job_role": "Data Analyst",
            "location": "Bengaluru",
            "country": "in",
            "seniority": "mid",
            "work_mode": "hybrid",
            "max_results": 25,
        },
        thread_id="test-brief-diagnostics",
        min_postings_target=25,
        max_retries=2,
        initial_metadata={
            "adzuna_http_requests_count": 2,
            "max_raw_postings": 50,
            "max_http_requests": 5,
            "max_search_attempts": 3,
        },
    )
    assert result.talent_market_brief is not None
    brief = TalentMarketBrief.model_validate(result.talent_market_brief)
    rendered_json = render_brief_json(brief)
    rendered_md = render_brief_markdown(brief)
    parsed = TalentMarketBrief.model_validate(json.loads(rendered_json))

    assert parsed.metadata.unique_eligible_postings == 25
    assert parsed.metadata.target_eligible_postings == 25
    assert parsed.metadata.target_reached is True
    assert parsed.metadata.search_attempts == 1
    assert parsed.metadata.http_requests_count == 2
    assert parsed.metadata.pages_retrieved == 2
    assert parsed.run_notes.total_api_matches == 111

    assert "**Search Attempts:** 1" in rendered_md
    assert "**Outbound HTTP Requests:** 2" in rendered_md
    assert "**Pages Retrieved:** 2" in rendered_md
    assert "**Target (25) Reached:** True" in rendered_md

    for secret in ("test-adzuna-id-secret", "test-adzuna-key-secret", "test-groq-key-secret"):
        assert secret not in rendered_json
        assert secret not in rendered_md


def test_search_plan_default_max_results_25_and_constraints() -> None:
    plan = build_search_plan({"job_role": "Data Analyst", "location": "Bengaluru", "country": "in"})
    assert plan.max_results == 25
    assert plan.max_pages == 2
    assert plan.title_variants[0] == "Data Analyst"
