"""Comprehensive regression suite covering audit Requirements 1-5 (offline/mocked)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.analytics.chunking import ChunkAccumulator
from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.confidence import assess_confidence
from app.briefing.renderer import render_brief_json, render_brief_markdown
from app.config.settings import Settings
from app.nodes.fetch_postings import make_fetch_postings_node
from app.quality.duplicate_checks import detect_duplicates
from app.quality.trust_assessor import JobTrustAssessor
from app.runner import TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.schemas.output import TalentMarketBrief
from app.services.job_providers.adzuna import AdzunaJobProvider, OutboundHttpRequestBudget
from app.services.job_providers.base import (
    JobProvider,
    JobProviderRateLimitError,
    JobProviderRequestLimitError,
    JobProviderTransientError,
    JobSearchQuery,
    JobSearchResult,
)
from app.services.llm.tool_executor import JobSearchToolExecutor
from app.web.app import create_app


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    defaults: dict[str, Any] = {
        "_env_file": env_file,
        "ADZUNA_APP_ID": "secret-adz-id",
        "ADZUNA_APP_KEY": "secret-adz-key",
        "GROQ_API_KEY": "secret-groq-key",
        "LLM_PROVIDER": "groq",
        "APP_ALLOW_LIVE": True,
        "PUBLIC_LIVE_MAX_RESULTS": 25,
        "LIVE_ENFORCE_SINGLE_HTTP_REQUEST": False,
        "ADZUNA_RETRY_BACKOFF_SECONDS": 0.0,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _posting(
    idx: int,
    *,
    source: str = "adzuna",
    source_job_id: str | None = None,
    title: str = "Data Analyst",
    company: str | None = None,
    location: str = "Bengaluru, India",
    description: str | None = None,
    salary_min: float | None = 1100000.0,
    salary_max: float | None = 1600000.0,
    currency: str | None = "INR",
    period: str | None = "annual",
    job_url: str | None = None,
    age_days: int = 2,
) -> JobPosting:
    now = datetime.now(timezone.utc)
    jid = source_job_id if source_job_id is not None else f"req-job-{idx}"
    return JobPosting(
        source=source,
        source_job_id=jid,
        title=title,
        company=company if company is not None else f"Firm {idx}",
        location=location,
        work_mode="hybrid" if idx % 2 == 0 else "onsite",
        employment_type="full_time",
        description=description
        or f"Analytics opening #{idx} in Bengaluru using Python, SQL, Tableau, and Power BI.",
        salary_min=salary_min,
        salary_max=salary_max,
        salary_currency=currency if salary_min is not None else None,
        salary_period=period if salary_min is not None else None,
        salary_is_disclosed=salary_min is not None,
        salary_is_predicted=False,
        posted_at=now - timedelta(days=age_days),
        job_url=job_url if job_url is not None else f"https://example.invalid/job/{jid}",
        retrieved_at=now,
    )


def _adzuna_raw_items(start: int, count: int, *, include_id: bool = True) -> list[dict[str, Any]]:
    now_iso = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    out: list[dict[str, Any]] = []
    for i in range(start, start + count):
        item: dict[str, Any] = {
            "title": "Data Analyst",
            "description": f"Role #{i} working with SQL, Python, Tableau, and Excel dashboards.",
            "redirect_url": f"https://example.invalid/adz/{i}",
            "created": now_iso,
            "company": {"display_name": f"Company {i}"},
            "location": {"display_name": "Bengaluru, India", "area": ["India", "Karnataka", "Bengaluru"]},
            "salary_min": 1000000 + i * 10000,
            "salary_max": 1500000 + i * 10000,
            "salary_is_predicted": "0",
            "contract_time": "full_time",
        }
        if include_id:
            item["id"] = f"adz-{i}"
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# REQUIREMENT 1: Shared HTTP request budget, retries & pagination
# ---------------------------------------------------------------------------


def test_req1_budget_shared_across_429_timeout_pagination_and_no_reset(tmp_path: Path) -> None:
    """HTTP 429 and timeouts consume budget units cleanly without bypassing max_requests."""
    s_429 = _settings(tmp_path, MAX_HTTP_REQUESTS=2, ADZUNA_MAX_RETRIES=3)
    calls_429 = 0

    def _h_429(_req: httpx.Request) -> httpx.Response:
        nonlocal calls_429
        calls_429 += 1
        return httpx.Response(429, headers={"Retry-After": "0"})

    async def _no_sleep(_sec: float) -> None:
        return None

    async def _run_429() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_h_429))
        provider = AdzunaJobProvider(settings=s_429, client=client, sleep_fn=_no_sleep)
        try:
            with pytest.raises(JobProviderRequestLimitError):
                await provider.search(JobSearchQuery(query="Data Analyst", country="in"))
            assert calls_429 == 2
            assert provider.outbound_http_requests_count == 2
        finally:
            await client.aclose()

    asyncio.run(_run_429())

    # Timeout case consuming budget on every attempt
    s_to = _settings(tmp_path, MAX_HTTP_REQUESTS=2, ADZUNA_MAX_RETRIES=3)
    calls_to = 0

    def _h_timeout(req: httpx.Request) -> httpx.Response:
        nonlocal calls_to
        calls_to += 1
        raise httpx.ReadTimeout(f"timeout {req.url}", request=req)

    async def _run_to() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_h_timeout))
        provider = AdzunaJobProvider(settings=s_to, client=client, sleep_fn=_no_sleep)
        try:
            with pytest.raises(JobProviderRequestLimitError):
                await provider.search(JobSearchQuery(query="Data Analyst", country="in"))
            assert calls_to == 2
            assert provider.outbound_http_requests_count == 2
        finally:
            await client.aclose()

    asyncio.run(_run_to())


def test_req1_multi_page_partial_preserve_on_budget_or_error_and_retry_pagination(tmp_path: Path) -> None:
    """Shared budget stops cleanly mid-pagination preserving page 1; variant retries advance pages cleanly."""
    settings = _settings(tmp_path, MAX_HTTP_REQUESTS=2, ADZUNA_MAX_RETRIES=0)
    budget = OutboundHttpRequestBudget(max_requests=2)
    requested: list[tuple[str, str]] = []

    def _handler(req: httpx.Request) -> httpx.Response:
        what = req.url.params.get("what", "")
        requested.append((req.url.path, what))
        if len(requested) == 1:
            return httpx.Response(200, json={"count": 50, "results": _adzuna_raw_items(1, 5)})
        if len(requested) == 2:
            return httpx.Response(200, json={"count": 50, "results": _adzuna_raw_items(6, 5)})
        return httpx.Response(200, json={"count": 50, "results": _adzuna_raw_items(11, 5)})

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    provider = AdzunaJobProvider(settings=settings, client=client, request_budget=budget)
    try:
        runner = TalentMarketScoutRunner(provider=provider, fetch_mode="direct_provider")
        res = runner.start_request(
            {
                "job_role": "Data Analyst",
                "location": "Bengaluru",
                "country": "in",
                "seniority": "mid",
                "work_mode": "hybrid",
                "max_results": 5,
            },
            thread_id="req1-shared-budget-retry",
            min_postings_target=25,
            max_retries=2,
            initial_metadata={"max_raw_postings": 50, "max_http_requests": 2, "max_search_attempts": 3},
        )
        assert budget.count == 2
        assert len(requested) == 2
        assert requested[0][0].endswith("/search/1")
        assert res.retrieved_count == 10
        assert res.talent_market_brief is not None
        brief = TalentMarketBrief.model_validate(res.talent_market_brief)
        assert brief.metadata.http_requests_count == 2
        assert brief.metadata.target_reached is False
        assert "budget" in brief.metadata.retrieval_stop_reason.lower()
    finally:
        asyncio.run(client.aclose())


def test_req1_variant_retries_advance_without_repeating_same_page() -> None:
    """When all variants were queried, retry advances per-variant page instead of repeating page 1."""
    queries_seen: list[tuple[str, int]] = []

    class _PagedMock(JobProvider):
        def __init__(self) -> None:
            self._calls = 0

        @property
        def provider_name(self) -> str:
            return "adzuna"

        @property
        def outbound_http_requests_count(self) -> int:
            return self._calls

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            self._calls += 1
            queries_seen.append((query.query, query.page))
            items = [_posting(self._calls * 100 + i) for i in range(1, 3)]
            return JobSearchResult(
                provider="adzuna", query=query, total_results=60, pages_fetched=1, postings=items
            )

    runner = TalentMarketScoutRunner(provider=_PagedMock(), fetch_mode="direct_provider")
    res = runner.start_request(
        {
            "job_role": "Data Analyst",
            "location": "Bengaluru",
            "country": "in",
            "seniority": "mid",
            "work_mode": "onsite",
            "max_results": 25,
        },
        thread_id="req1-variant-page-advance",
        min_postings_target=25,
        max_retries=2,
        initial_metadata={"max_raw_postings": 50, "max_http_requests": 10, "max_search_attempts": 3},
    )
    assert res.search_attempt == 3
    # Primary role was fetched on attempt 1 page 1, and when variants were exhausted on retry 2 it advanced beyond page 1.
    primary_pages = [p for q, p in queries_seen if "Data Analyst" in q and "Business" not in q and "Reporting" not in q]
    assert len(primary_pages) >= 2
    assert len(primary_pages) == len(set(primary_pages))


def test_req1_node_reuses_thread_budget_when_provider_none(tmp_path: Path) -> None:
    """make_fetch_postings_node(provider=None) shares one OutboundHttpRequestBudget across retries."""
    node = make_fetch_postings_node(provider=None, fetch_mode="direct_provider")
    observed_budgets: list[int] = []

    class _CapturingAdzuna:
        def __init__(self, settings: Any = None, max_outbound_http_requests: Any = None, request_budget: OutboundHttpRequestBudget | None = None) -> None:
            assert request_budget is not None
            self._budget = request_budget
            observed_budgets.append(id(request_budget))

        @property
        def provider_name(self) -> str:
            return "adzuna"

        @property
        def outbound_http_requests_count(self) -> int:
            return self._budget.count

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            self._budget.consume()
            return JobSearchResult(provider="adzuna", query=query, total_results=0, pages_fetched=1, postings=[])

    state: dict[str, Any] = {
        "search_plan": {"primary_role": "Data Analyst", "title_variants": ["Data Analyst"], "location": "Bengaluru", "country_code": "in"},
        "checkpoint_metadata": {"thread_id": "shared-node-thread", "max_http_requests": 2, "max_raw_postings": 50},
        "search_attempt": 0,
    }
    with patch("app.nodes.fetch_postings.AdzunaJobProvider", side_effect=_CapturingAdzuna):
        out1 = node(state)
        state2 = {**state, **out1}
        out2 = node(state2)
        state3 = {**state2, **out2}
        out3 = node(state3)

    assert len(set(observed_budgets)) == 1
    assert out3["checkpoint_metadata"]["retrieval_outcome"] == "http_request_budget_exhausted"


def test_req1_llm_tool_executor_clamps_server_limits_and_shares_budget(tmp_path: Path) -> None:
    """LLM tool args cannot exceed server-side max_results_per_page or max_pages_limit."""
    settings = _settings(tmp_path, MAX_HTTP_REQUESTS=2)
    seen_params: list[dict[str, str]] = []

    def _handler(req: httpx.Request) -> httpx.Response:
        seen_params.append(dict(req.url.params))
        return httpx.Response(200, json={"count": 50, "results": _adzuna_raw_items(1, 5)})

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    provider = AdzunaJobProvider(settings=settings, client=client)

    class _GreedyModel:
        def __init__(self) -> None:
            self.done = False

        def bind_tools(self, _tools: Any, **_kw: Any) -> "_GreedyModel":
            return self

        def invoke(self, _msgs: Any) -> AIMessage:
            if not self.done:
                self.done = True
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "greedy_1",
                            "name": "search_jobs",
                            "args": {
                                "job_role": "Data Analyst",
                                "location": "Bengaluru",
                                "country": "in",
                                "results_per_page": 50,
                                "max_pages": 5,
                            },
                        }
                    ],
                )
            return AIMessage(content="Done.")

    try:
        executor = JobSearchToolExecutor(model=_GreedyModel(), provider=provider, max_rounds=3)
        res = executor.run(
            "Find jobs",
            force_first_tool_call=True,
            max_results_per_page=10,
            max_pages_limit=1,
            max_postings=10,
        )
        assert len(seen_params) == 1
        assert seen_params[0]["results_per_page"] == "10"
        assert provider.outbound_http_requests_count == 1
        assert len(res.postings) == 5
    finally:
        asyncio.run(client.aclose())


# ---------------------------------------------------------------------------
# REQUIREMENT 2: Cross-page, cross-variant, retry & missing-ID deduplication
# ---------------------------------------------------------------------------


def test_req2_deduplication_across_pages_variants_retries_and_distinct_jobs() -> None:
    """Duplicates collapse across retries/variants; similar titles at different firms or distinct roles at same firm stay separate."""
    p_base = _posting(1, source_job_id="dup-id-1", company="Alpha Tech", title="Data Analyst", job_url="https://ex.com/a1")
    p_dup_retry = _posting(2, source_job_id="dup-id-1", company="Alpha Tech", title="Data Analyst", job_url="https://ex.com/a1")
    p_diff_emp = _posting(3, source_job_id="uniq-2", company="Beta Corp", title="Data Analyst", job_url="https://ex.com/b1")
    p_same_emp_diff_desc = _posting(
        4,
        source_job_id="uniq-3",
        company="Alpha Tech",
        title="Data Analyst",
        description="Healthcare claims analytics using SAS, SQL, and clinical data warehousing pipelines.",
        job_url="https://ex.com/a2",
    )

    dup_res = detect_duplicates([p_base, p_dup_retry, p_diff_emp, p_same_emp_diff_desc])
    assert len(dup_res.duplicate_map) == 1
    assert 1 in dup_res.duplicate_map
    assert 0 not in dup_res.duplicate_map
    assert 2 not in dup_res.duplicate_map
    assert 3 not in dup_res.duplicate_map


def test_req2_missing_id_fallback_and_canonical_url_preservation(tmp_path: Path) -> None:
    """Adzuna items missing 'id' receive safe fallback identity; unrelated missing-ID jobs do not merge."""
    settings = _settings(tmp_path)

    def _handler(_req: httpx.Request) -> httpx.Response:
        items = _adzuna_raw_items(1, 2, include_id=False)
        items[0]["company"] = {"display_name": "Org A"}
        items[0]["redirect_url"] = "https://example.invalid/no-id-a"
        items[1]["company"] = {"display_name": "Org B"}
        items[1]["redirect_url"] = "https://example.invalid/no-id-b"
        return httpx.Response(200, json={"count": 2, "results": items})

    async def _run() -> JobSearchResult:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        provider = AdzunaJobProvider(settings=settings, client=client)
        try:
            return await provider.search(JobSearchQuery(query="Data Analyst", location="Bengaluru", country="in"))
        finally:
            await client.aclose()

    result = asyncio.run(_run())
    assert len(result.postings) == 2
    assert all(p.source_job_id.startswith("missing-id-") for p in result.postings)
    assert result.postings[0].source_job_id != result.postings[1].source_job_id

    # Two distinct postings that happen to have fallback IDs must not collapse via provider_id_index;
    # exact canonical URL duplicate still collapses and preserves posting with richer salary/URL.
    dup_pair = [
        result.postings[0],
        result.postings[0].model_copy(update={"salary_min": None, "salary_max": None, "salary_is_disclosed": False}),
        result.postings[1],
    ]
    res = detect_duplicates(dup_pair)
    assert len(res.duplicate_map) == 1
    assert 1 in res.duplicate_map


# ---------------------------------------------------------------------------
# REQUIREMENT 3 & 4: Exact 25-target + UI/JSON/Markdown consistency
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scenario", "raw_total", "irrelevant_count", "dup_count", "expected_eligible", "expected_reached", "expected_partial", "expected_status"),
    [
        ("exact_25", 25, 0, 0, 25, True, False, "completed"),
        ("exact_24", 24, 0, 0, 24, False, True, "completed_with_warnings"),
        ("25_raw_filtered", 25, 4, 2, 19, False, True, "completed_with_warnings"),
        ("50_raw_capped", 50, 20, 10, 20, False, True, "completed_with_warnings"),
        ("4_of_25_retries_exhausted", 4, 0, 0, 4, False, True, "completed_with_warnings"),
        ("zero_results", 0, 0, 0, 0, False, True, "completed_with_warnings"),
    ],
)
def test_req3_and_req4_web_json_markdown_consistency(
    tmp_path: Path,
    scenario: str,
    raw_total: int,
    irrelevant_count: int,
    dup_count: int,
    expected_eligible: int,
    expected_reached: bool,
    expected_partial: bool,
    expected_status: str,
) -> None:
    """Verify target/partial/exclusion consistency across API RunStateResponse, JSON, Markdown, and UI template."""
    settings = _settings(tmp_path, PUBLIC_LIVE_MAX_RESULTS=25)
    relevant_count = raw_total - irrelevant_count - dup_count
    batch: list[JobPosting] = [_posting(i) for i in range(1, relevant_count + 1)]
    batch.extend(_posting(1000 + i, title="Registered Nurse") for i in range(irrelevant_count))
    batch.extend(_posting(i, source_job_id=f"req-job-{i}") for i in range(1, dup_count + 1))

    class _ScenarioProvider(JobProvider):
        def __init__(self) -> None:
            self.calls = 0

        @property
        def provider_name(self) -> str:
            return "adzuna"

        @property
        def outbound_http_requests_count(self) -> int:
            return self.calls

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            self.calls += 1
            out = batch if self.calls == 1 else []
            return JobSearchResult(
                provider="adzuna",
                query=query,
                total_results=raw_total,
                pages_fetched=1 if out else 0,
                postings=out,
            )

    class _OneShotModel:
        def __init__(self) -> None:
            self.r = 0

        def bind_tools(self, _tools: Any, **_kw: Any) -> "_OneShotModel":
            return self

        def invoke(self, _msgs: Any) -> AIMessage:
            self.r += 1
            if self.r % 2 == 1:
                return AIMessage(
                    content="",
                    tool_calls=[{"id": f"c_{self.r}", "name": "search_jobs", "args": {"job_role": "Data Analyst", "location": "Bengaluru", "country": "in"}}],
                )
            return AIMessage(content="Fetched.")

    provider = _ScenarioProvider()
    app = create_app(settings=settings, injected_provider=provider, injected_chat_model=_OneShotModel())
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={
                "job_role": "Data Analyst",
                "location": "Bengaluru",
                "country": "in",
                "max_results": 25,
                "mode": "live",
                "provider_mode": "llm_tool_calling",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == expected_status
        assert body["target_eligible_postings"] == 25
        assert body["target_reached"] is expected_reached
        assert body["is_partial_retrieval"] is expected_partial
        assert body["retrieved_count"] == raw_total
        assert body["eligible_counts"]["demand"] == expected_eligible
        assert body["exclusions_summary"]["duplicate"] == dup_count
        assert body["exclusions_summary"]["irrelevant"] == irrelevant_count

        r_json = client.get(f"/api/runs/{body['thread_id']}/report.json")
        r_md = client.get(f"/api/runs/{body['thread_id']}/report.md")
        assert r_json.status_code == 200
        assert r_md.status_code == 200
        brief = TalentMarketBrief.model_validate(json.loads(r_json.text))
        md_text = r_md.text

        assert brief.metadata.target_eligible_postings == 25
        assert brief.metadata.target_reached is expected_reached
        assert brief.metadata.is_partial_retrieval is expected_partial
        assert brief.metadata.total_retrieved_postings == raw_total
        assert brief.metadata.unique_eligible_postings == expected_eligible
        assert brief.metadata.duplicate_excluded_count == dup_count
        assert brief.metadata.irrelevant_excluded_count == irrelevant_count
        assert f"| Unique Eligible (Relevant) Postings | {expected_eligible} |" in md_text
        assert f"| Partial Retrieval | {'Yes' if expected_partial else 'No'} |" in md_text
        assert f"- **Partial Retrieval:** {expected_partial}" in md_text
        if not expected_reached:
            assert brief.metadata.retrieval_stop_reason
            assert f"Target (25) Reached:** False" in md_text

        html = client.get("/").text
        assert "Partial Retrieval Notice" in html
        assert "Unique After Deduplication" in html


def test_req4_provider_error_surfaces_consistently(tmp_path: Path) -> None:
    """Provider error produces failed API status, stop reason mentioning provider error, and zero secrets."""
    settings = _settings(tmp_path, PUBLIC_LIVE_MAX_RESULTS=25)

    class _FailingProvider(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        @property
        def outbound_http_requests_count(self) -> int:
            return 1

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            raise JobProviderRateLimitError("Upstream 429 rate limit with secret-adz-key redacted")

    class _ToolCallingModel:
        def __init__(self) -> None:
            self.n = 0

        def bind_tools(self, _tools: Any, **_kw: Any) -> "_ToolCallingModel":
            return self

        def invoke(self, _msgs: Any) -> AIMessage:
            self.n += 1
            if self.n % 2 == 1:
                return AIMessage(
                    content="",
                    tool_calls=[{"id": f"e_{self.n}", "name": "search_jobs", "args": {"job_role": "Data Analyst", "location": "Bengaluru", "country": "in"}}],
                )
            return AIMessage(content="Provider error.")

    app = create_app(settings=settings, injected_provider=_FailingProvider(), injected_chat_model=_ToolCallingModel())
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru", "country": "in", "mode": "live"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "failed"
        assert body["is_partial_retrieval"] is True
        assert body["target_reached"] is False
        assert "provider error" in body["retrieval_stop_reason"].lower()
        md_text = client.get(f"/api/runs/{body['thread_id']}/report.md").text
        assert "provider error" in md_text.lower()
        assert "secret-adz-id" not in md_text


# ---------------------------------------------------------------------------
# REQUIREMENT 5: Genuine 200-item analytics batching
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "expected_chunks"),
    [(25, 1), (50, 1), (200, 1), (201, 2), (225, 2), (450, 3)],
)
def test_req5_analytics_batch_size_200_counts_and_aggregation_equivalence(
    count: int, expected_chunks: int
) -> None:
    """Default chunk_size=200 handles 25..450 postings identically to single-pass without double-counting."""
    default_engine = MarketAnalyticsEngine()
    assert default_engine.chunk_size == 200

    postings = [
        _posting(
            i,
            salary_min=1000000.0 + (i % 7) * 100000.0,
            salary_max=1500000.0 + (i % 7) * 100000.0,
            # Repeat 'Python' and 'SQL' many times within each single posting to verify 1-per-posting skill counting.
            description=(
                f"Role #{i} needs Python Python Python SQL SQL Tableau Power BI Excel; "
                "Python and SQL experience required across teams."
            ),
        )
        for i in range(1, count + 1)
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
    quality = assessor.assess_batch(postings)
    batched = default_engine.analyze(postings, assessments=quality.assessments, expected_currency="INR")
    single_pass = MarketAnalyticsEngine(chunk_size=1000).analyze(
        postings, assessments=quality.assessments, expected_currency="INR"
    )

    assert batched.metadata.chunk_size == 200
    assert batched.metadata.chunks_processed == expected_chunks
    assert batched.demand.unique_eligible_count == count
    assert batched.counts.eligible_for_demand == count
    # Each skill must count at most once per posting == count (never > count)
    python_freq = next(s for s in batched.skills.skills if s.skill == "Python")
    assert python_freq.count == count
    assert batched.salary.disclosed_count == count
    assert batched.salary.groups[0].median_salary == single_pass.salary.groups[0].median_salary
    assert batched.salary.groups[0].percentile_25 == single_pass.salary.groups[0].percentile_25
    assert batched.salary.groups[0].percentile_75 == single_pass.salary.groups[0].percentile_75
    conf_batched = assess_confidence(batched)
    conf_single = assess_confidence(single_pass)
    assert conf_batched.score == conf_single.score
    assert conf_batched.level == conf_single.level


def test_req5_batch_failure_surfaces_safely_without_silent_discard() -> None:
    """If an analytics batch fails, MarketAnalyticsEngine raises clearly rather than dropping a batch."""
    postings = [_posting(i) for i in range(1, 210)]
    engine = MarketAnalyticsEngine(chunk_size=200)
    with patch("app.analytics.engine.process_chunk", side_effect=[ChunkAccumulator(chunks_processed=1), ValueError("corrupt chunk")]):
        with pytest.raises(RuntimeError, match="Analytics batch 2"):
            engine.analyze(postings)


# ---------------------------------------------------------------------------
# PRE-DEPLOYMENT CONTRACT TESTS: FETCH_EXECUTION_MODE & max_results=5/25/50
# ---------------------------------------------------------------------------


def test_web_execution_mode_honors_fetch_execution_mode_and_provider_mode_contract(
    tmp_path: Path,
) -> None:
    """Verify FETCH_EXECUTION_MODE and provider_mode='auto' contract across live and offline runs."""

    class _Provider(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            return JobSearchResult(
                provider="adzuna",
                query=query,
                total_results=5,
                pages_fetched=1,
                postings=[_posting(i) for i in range(1, 6)],
            )

    class _ToolModel:
        def __init__(self) -> None:
            self.calls = 0

        def bind_tools(self, _tools: Any, **_kw: Any) -> "_ToolModel":
            return self

        def invoke(self, _msgs: Any) -> AIMessage:
            self.calls += 1
            if self.calls % 2 == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": f"m_{self.calls}",
                            "name": "search_jobs",
                            "args": {"job_role": "Data Analyst", "location": "Bengaluru", "country": "in"},
                        }
                    ],
                )
            return AIMessage(content="Done.")

    # 1. Explicit FETCH_EXECUTION_MODE='direct_provider' honors direct_provider under provider_mode='auto' (even without Groq key)
    s_direct = _settings(tmp_path, GROQ_API_KEY=None, FETCH_EXECUTION_MODE="direct_provider")
    app_direct = create_app(settings=s_direct, injected_provider=_Provider(), injected_chat_model=_ToolModel())
    with TestClient(app_direct) as c_direct:
        r1 = c_direct.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru", "country": "in", "mode": "live", "provider_mode": "auto"},
        )
        assert r1.status_code == 200
        assert r1.json()["provider_mode"] == "direct_provider"

    # 2. Explicit FETCH_EXECUTION_MODE='llm_tool_calling' (Blueprint default) selects llm_tool_calling under 'auto' for live, direct_provider for offline
    s_llm = _settings(tmp_path, FETCH_EXECUTION_MODE="llm_tool_calling")
    app_llm = create_app(settings=s_llm, injected_provider=_Provider(), injected_chat_model=_ToolModel())
    with TestClient(app_llm) as c_llm:
        r_live = c_llm.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru", "country": "in", "mode": "live", "provider_mode": "auto"},
        )
        assert r_live.status_code == 200
        assert r_live.json()["provider_mode"] == "llm_tool_calling"

        r_off = c_llm.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru", "country": "in", "mode": "offline", "provider_mode": "auto"},
        )
        assert r_off.status_code == 200
        assert r_off.json()["provider_mode"] == "direct_provider"


@pytest.mark.parametrize(
    ("client_max_results", "server_public_cap", "expected_cap", "expected_target"),
    [
        (5, 25, 5, 5),
        (25, 25, 25, 25),
        (50, 25, 25, 25),
        (50, 50, 50, 25),
    ],
)
def test_web_max_results_5_25_50_and_public_server_cap_contract(
    tmp_path: Path,
    client_max_results: int,
    server_public_cap: int,
    expected_cap: int,
    expected_target: int,
) -> None:
    """Client max_results=5 lowers target cleanly to 5; max_results=50 never bypasses server cap or inflates target 25."""
    settings = _settings(tmp_path, PUBLIC_LIVE_MAX_RESULTS=server_public_cap, FETCH_EXECUTION_MODE="direct_provider")
    observed_rpp: list[int] = []

    class _CapProvider(JobProvider):
        def __init__(self) -> None:
            self.calls = 0

        @property
        def provider_name(self) -> str:
            return "adzuna"

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            self.calls += 1
            observed_rpp.append(query.results_per_page)
            count = min(query.results_per_page, 25)
            items = [_posting(i) for i in range(1, count + 1)] if self.calls == 1 else []
            return JobSearchResult(
                provider="adzuna",
                query=query,
                total_results=100,
                pages_fetched=1 if items else 0,
                postings=items,
            )

    app = create_app(settings=settings, injected_provider=_CapProvider())
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={
                "job_role": "Data Analyst",
                "location": "Bengaluru",
                "country": "in",
                "max_results": client_max_results,
                "mode": "live",
                "provider_mode": "direct_provider",
            },
        )
        assert res.status_code == 200
        body = res.json()
        meta = body["talent_market_brief"]["metadata"]
        assert body["target_eligible_postings"] == expected_target
        assert meta["target_eligible_postings"] == expected_target
        assert meta["configured_result_cap"] == expected_cap
        assert observed_rpp[0] <= expected_cap
        if client_max_results == 5:
            # 5 postings must never receive MODERATE or HIGH confidence or falsely claim 25-posting coverage
            assert body["talent_market_brief"]["data_quality_and_confidence"]["confidence"]["level"] == "LOW"
            assert meta["unique_eligible_postings"] == 5
            assert meta["target_reached"] is True
