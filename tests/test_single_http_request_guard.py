"""Tests for LIVE_ENFORCE_SINGLE_HTTP_REQUEST guard and web max_retries wiring."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import httpx
from langchain_core.messages import AIMessage
import pytest

from app.config.settings import Settings
from app.nodes.search_control import assess_sufficiency, route_sufficiency
from app.runner import TalentMarketScoutRunner
from app.services.job_providers.adzuna import AdzunaJobProvider
from app.services.job_providers.base import JobProviderRequestLimitError, JobSearchQuery
from app.web.app import create_app


def _adzuna_page_payload(count: int = 25, num_items: int = 2) -> dict[str, Any]:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "count": count,
        "results": [
            {
                "id": f"adz-guard-{i}",
                "title": "Data Analyst",
                "company": {"display_name": f"Guard Employer {i}"},
                "location": {
                    "display_name": "Bengaluru, Karnataka",
                    "area": ["India", "Karnataka", "Bangalore"],
                },
                "description": f"Live Adzuna mock posting {i} requiring Python and SQL analytics.",
                "created": now_iso,
                "redirect_url": f"https://example.invalid/adz/{i}",
                "salary_is_predicted": "0",
            }
            for i in range(num_items)
        ],
    }


def _guarded_settings(tmp_path: Path, **overrides: Any) -> Settings:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    defaults: dict[str, Any] = {
        "_env_file": env_file,
        "ADZUNA_APP_ID": "test-id-secret",
        "ADZUNA_APP_KEY": "test-key-secret",
        "GROQ_API_KEY": "test-groq-secret",
        "APP_ALLOW_LIVE": True,
        "LIVE_ENFORCE_SINGLE_HTTP_REQUEST": True,
        "ADZUNA_MAX_RETRIES": 3,
        "ADZUNA_MAX_PAGES": 3,
        "MAX_SEARCH_RETRIES": 2,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_setting_defaults_false_for_backward_compatibility(tmp_path: Path) -> None:
    """LIVE_ENFORCE_SINGLE_HTTP_REQUEST defaults to False when unset."""
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    s = Settings(_env_file=env_file)
    assert s.live_enforce_single_http_request is False


def test_first_get_allowed_and_second_get_blocked_before_network(tmp_path: Path) -> None:
    """First Adzuna GET reaches transport; any second GET is blocked before network."""
    settings = _guarded_settings(tmp_path)
    network_calls = 0

    def _handler(_request: httpx.Request) -> httpx.Response:
        nonlocal network_calls
        network_calls += 1
        return httpx.Response(200, json=_adzuna_page_payload(count=2, num_items=2))

    async def _exercise() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        provider = AdzunaJobProvider(settings=settings, client=client)
        try:
            res = await provider.search(
                JobSearchQuery(query="Data Analyst", location="Bengaluru", country="in", max_pages=1)
            )
            assert len(res.postings) == 2
            assert provider.outbound_http_requests_count == 1
            assert network_calls == 1

            with pytest.raises(JobProviderRequestLimitError):
                await provider.search(
                    JobSearchQuery(query="Data Analyst", location="Bengaluru", country="in", max_pages=1)
                )
            assert network_calls == 1
            assert provider.outbound_http_requests_count == 1
        finally:
            await client.aclose()

    asyncio.run(_exercise())


def test_http_retries_and_pagination_cannot_bypass_single_request_guard(tmp_path: Path) -> None:
    """Neither HTTP retry loops (500s) nor multi-page pagination execute >1 network GET."""
    settings = _guarded_settings(tmp_path, ADZUNA_MAX_RETRIES=3, ADZUNA_MAX_PAGES=4)

    # 1. HTTP 500 on first attempt must NOT trigger retry attempt 2 over the wire
    retry_network_calls = 0

    def _fail_500(_request: httpx.Request) -> httpx.Response:
        nonlocal retry_network_calls
        retry_network_calls += 1
        return httpx.Response(500, json={"error": "upstream down"})

    async def _no_sleep(_seconds: float) -> None:
        return None

    async def _run_retry_check() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_fail_500))
        provider = AdzunaJobProvider(settings=settings, client=client, sleep_fn=_no_sleep)
        try:
            with pytest.raises(JobProviderRequestLimitError):
                await provider.search(
                    JobSearchQuery(query="Data Analyst", location="Bengaluru", country="in", max_pages=1)
                )
            assert retry_network_calls == 1
            assert provider.outbound_http_requests_count == 1
        finally:
            await client.aclose()

    asyncio.run(_run_retry_check())

    # 2. Multi-page query (max_pages=3 with 20 total results) must fail on page 2 before network
    page_network_calls = 0

    def _page_ok(_request: httpx.Request) -> httpx.Response:
        nonlocal page_network_calls
        page_network_calls += 1
        return httpx.Response(200, json=_adzuna_page_payload(count=20, num_items=2))

    async def _run_page_check() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(_page_ok))
        provider = AdzunaJobProvider(settings=settings, client=client)
        try:
            with pytest.raises(JobProviderRequestLimitError):
                await provider.search(
                    JobSearchQuery(
                        query="Data Analyst",
                        location="Bengaluru",
                        country="in",
                        results_per_page=2,
                        max_pages=3,
                    )
                )
            assert page_network_calls == 1
            assert provider.outbound_http_requests_count == 1
        finally:
            await client.aclose()

    asyncio.run(_run_page_check())


def test_broadening_and_multi_round_tool_calling_stopped_at_one_request(tmp_path: Path) -> None:
    """Graph search controller and HTTP budget prevent broadening and second tool HTTP calls."""
    # Direct assess_sufficiency unit check: guard active stops even if max_retries=2
    stopped = assess_sufficiency(
        {
            "eligible_postings_demand": [{"id": "1"}],
            "min_postings_target": 10,
            "search_attempt": 1,
            "max_retries": 2,
            "checkpoint_metadata": {"single_http_request_guard": True},
            "run_notes": [],
        }
    )
    assert stopped["sufficiency_status"] == "retry_limit_reached"
    assert stopped["workflow_status"] == "completed_with_insufficient_data"
    assert route_sufficiency(stopped) == "retry_limit_reached"

    # Full runner check with mocked transport + LLM trying TWO search_jobs calls
    settings = _guarded_settings(tmp_path)
    network_calls = 0

    def _ok_once(_request: httpx.Request) -> httpx.Response:
        nonlocal network_calls
        network_calls += 1
        return httpx.Response(200, json=_adzuna_page_payload(count=20, num_items=2))

    class _GreedyToolModel:
        def __init__(self) -> None:
            self.round = 0

        def bind_tools(self, _tools: Any, **_kwargs: Any) -> "_GreedyToolModel":
            return self

        def invoke(self, _messages: Any) -> AIMessage:
            self.round += 1
            if self.round <= 2:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": f"call_greedy_{self.round}",
                            "name": "search_jobs",
                            "args": {
                                "job_role": "Data Analyst",
                                "location": "Bengaluru",
                                "country": "in",
                                "days_back": 30,
                                "page": self.round,
                                "results_per_page": 5,
                            },
                        }
                    ],
                )
            return AIMessage(content="Finished.")

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(_ok_once))
    provider = AdzunaJobProvider(settings=settings, client=http_client)
    runner = TalentMarketScoutRunner(
        provider=provider,
        chat_model=_GreedyToolModel(),
        fetch_mode="llm_tool_calling",
    )
    try:
        res = runner.start_request(
            {"job_role": "Data Analyst", "location": "Bengaluru", "country": "in"},
            thread_id="guard-broaden-1",
            min_postings_target=10,  # 2 < 10 would broaden without guard
            max_retries=2,
            initial_metadata={"single_http_request_guard": True},
        )
    finally:
        asyncio.run(http_client.aclose())

    assert network_calls == 1
    assert provider.outbound_http_requests_count == 1
    assert res.search_attempt == 1
    assert res.retrieved_count == 2
    assert res.checkpoint_metadata["adzuna_http_requests_count"] == 1
    assert res.workflow_status == "completed_with_insufficient_data"
    assert any("Single-request HTTP guard blocked" in err for err in res.search_errors)


def test_web_handler_wires_max_retries_explicitly_and_preserves_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Web start_run passes MAX_SEARCH_RETRIES (or 0 under guard) and keeps offline normal."""
    # 1. When LIVE_ENFORCE_SINGLE_HTTP_REQUEST=False, configured MAX_SEARCH_RETRIES=1 is forwarded
    captured_start_kwargs: list[dict[str, Any]] = []
    from app import runner as runner_mod

    orig_start = runner_mod.TalentMarketScoutRunner.start_request

    def _spy_start(self: Any, request: Any, **kwargs: Any) -> Any:
        captured_start_kwargs.append(dict(kwargs))
        return orig_start(self, request, **kwargs)

    monkeypatch.setattr(runner_mod.TalentMarketScoutRunner, "start_request", _spy_start)

    settings_normal = _guarded_settings(
        tmp_path,
        LIVE_ENFORCE_SINGLE_HTTP_REQUEST=False,
        MAX_SEARCH_RETRIES=1,
    )
    app_normal = create_app(settings=settings_normal)
    with TestClient(app_normal) as client:
        off_res = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru", "country": "in", "mode": "offline"},
        )
        assert off_res.status_code == 200
        assert off_res.json()["adzuna_http_requests_count"] == 0
        assert captured_start_kwargs[-1]["max_retries"] == 1
        assert captured_start_kwargs[-1]["initial_metadata"]["single_http_request_guard"] is False

    # 2. When LIVE_ENFORCE_SINGLE_HTTP_REQUEST=True, live run forces max_retries=0 and records count=1
    settings_guarded = _guarded_settings(
        tmp_path,
        LIVE_ENFORCE_SINGLE_HTTP_REQUEST=True,
        MAX_SEARCH_RETRIES=2,
        PUBLIC_LIVE_MAX_RESULTS=5,
    )
    wire_calls = 0

    class _MockWireTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal wire_calls
            wire_calls += 1
            return httpx.Response(200, json=_adzuna_page_payload(count=50, num_items=3))

    import app.services.job_providers.adzuna as adz_mod

    orig_guarded_client = adz_mod._GuardedAsyncClient

    class _PatchedGuardedClient(orig_guarded_client):
        def __init__(self, budget: Any, **kwargs: Any) -> None:
            kwargs["transport"] = _MockWireTransport()
            super().__init__(budget=budget, **kwargs)

    monkeypatch.setattr(adz_mod, "_GuardedAsyncClient", _PatchedGuardedClient)

    class _OneShotGroq:
        def __init__(self) -> None:
            self.round = 0

        def bind_tools(self, _tools: Any, **_kwargs: Any) -> "_OneShotGroq":
            return self

        def invoke(self, _messages: Any) -> AIMessage:
            if self.round == 0:
                self.round += 1
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_web_guard_1",
                            "name": "search_jobs",
                            "args": {
                                "job_role": "Data Analyst",
                                "location": "Bengaluru",
                                "country": "in",
                                "days_back": 30,
                                "page": 1,
                                "results_per_page": 5,
                            },
                        }
                    ],
                )
            return AIMessage(content="Fetched 3 postings.")

    app_guarded = create_app(settings=settings_guarded, injected_chat_model=_OneShotGroq())
    with TestClient(app_guarded) as client:
        # Offline still works normally even with single-request guard enabled
        off_still_ok = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru", "country": "in", "mode": "offline"},
        )
        assert off_still_ok.status_code == 200
        assert off_still_ok.json()["adzuna_http_requests_count"] == 0

        # Live guarded run executes 1 wire request and enforces max_retries=0
        live_res = client.post(
            "/api/runs",
            json={
                "job_role": "Data Analyst",
                "location": "Bengaluru",
                "country": "in",
                "max_results": 5,
                "mode": "live",
            },
        )
        assert live_res.status_code == 200
        body = live_res.json()
        assert body["status"] == "completed"
        assert body["adzuna_http_requests_count"] == 1
        assert body["is_synthetic_data"] is False
        assert wire_calls == 1
        assert captured_start_kwargs[-1]["max_retries"] == 0
        assert captured_start_kwargs[-1]["initial_metadata"]["single_http_request_guard"] is True
        assert "test-id-secret" not in live_res.text
        assert "test-key-secret" not in live_res.text
        assert "test-groq-secret" not in live_res.text
