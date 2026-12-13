"""Mocked unit tests for AdzunaJobProvider (no live network requests)."""

import asyncio
import logging

import httpx
import pytest

from app.config.settings import Settings
from app.services.job_providers import (
    AdzunaJobProvider,
    JobProviderAuthError,
    JobProviderBadRequestError,
    JobProviderConfigError,
    JobProviderRateLimitError,
    JobProviderTransientError,
    JobSearchQuery,
)


def _test_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "ADZUNA_APP_ID": "test_app_id_secret",
        "ADZUNA_APP_KEY": "test_app_key_secret",
        "ADZUNA_COUNTRY": "in",
        "ADZUNA_RESULTS_PER_PAGE": 50,
        "ADZUNA_MAX_PAGES": 5,
        "ADZUNA_TIMEOUT_SECONDS": 5.0,
        "ADZUNA_MAX_RETRIES": 2,
        "ADZUNA_RETRY_BACKOFF_SECONDS": 0.01,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[arg-type]


async def _no_op_sleep(_: float) -> None:
    return None


def test_missing_credentials_fail_before_network() -> None:
    """Missing API credentials must raise JobProviderConfigError cleanly."""
    settings = Settings(_env_file=None, ADZUNA_APP_ID=None, ADZUNA_APP_KEY=None)
    provider = AdzunaJobProvider(settings=settings, sleep_fn=_no_op_sleep)

    with pytest.raises(JobProviderConfigError):
        asyncio.run(provider.search(JobSearchQuery(query="Data Analyst")))


def test_mocked_valid_adzuna_response_and_field_mapping() -> None:
    """[MOCKED] Parses Adzuna search JSON into normalized JobPosting records."""
    captured_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.append(dict(request.url.params))
        return httpx.Response(
            200,
            json={
                "count": 2,
                "results": [
                    {
                        "id": "55001",
                        "title": "Senior Data Analyst",
                        "company": {"display_name": "FinTech Corp"},
                        "location": {
                            "display_name": "Bengaluru, Karnataka",
                            "area": ["India", "Karnataka", "Bengaluru"],
                        },
                        "description": "SQL, Python, Tableau dashboarding.",
                        "created": "2026-12-01T08:00:00Z",
                        "salary_min": 1200000,
                        "salary_max": 1800000,
                        "salary_is_predicted": "0",
                        "contract_time": "full_time",
                        "contract_type": "permanent",
                        "redirect_url": "https://www.adzuna.in/land/ad/55001",
                    },
                    {
                        "id": "55002",
                        "title": "Junior Analyst",
                        "salary_min": 600000,
                        "salary_max": 800000,
                        "salary_is_predicted": "1",
                    },
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    async def run() -> None:
        async with httpx.AsyncClient(transport=transport) as client:
            provider = AdzunaJobProvider(
                settings=_test_settings(), client=client, sleep_fn=_no_op_sleep
            )
            result = await provider.search(
                JobSearchQuery(
                    query="Data Analyst",
                    location="Bengaluru",
                    days_back=30,
                    results_per_page=10,
                    max_pages=2,
                )
            )

        assert result.provider == "adzuna"
        assert result.total_results == 2
        assert result.pages_fetched == 1  # Stopped early since 2 < results_per_page(10)
        assert len(result.postings) == 2

        first = result.postings[0]
        assert first.source == "adzuna"
        assert first.source_job_id == "55001"
        assert first.company == "FinTech Corp"
        assert first.country == "India"
        assert first.city == "Bengaluru"
        assert first.employment_type == "full_time / permanent"
        assert first.salary_min == 1200000
        assert first.salary_currency == "INR"
        assert first.salary_period == "annual"
        assert first.salary_is_disclosed is True

        second = result.postings[1]
        assert second.company is None
        assert second.salary_is_predicted is True
        assert second.salary_is_disclosed is False
        assert second.raw_salary_min == 600000

    asyncio.run(run())
    assert captured_params[0]["what"] == "Data Analyst"
    assert captured_params[0]["where"] == "Bengaluru"
    assert captured_params[0]["max_days_old"] == "30"


def test_mocked_pagination_across_multiple_pages() -> None:
    """[MOCKED] Fetches subsequent pages until fewer than results_per_page or max_pages."""
    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        if request.url.path.endswith("/search/1"):
            return httpx.Response(
                200,
                json={
                    "count": 3,
                    "results": [
                        {"id": "1", "title": "Role 1"},
                        {"id": "2", "title": "Role 2"},
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "count": 3,
                "results": [{"id": "3", "title": "Role 3"}],
            },
        )

    transport = httpx.MockTransport(handler)
    async def run() -> None:
        async with httpx.AsyncClient(transport=transport) as client:
            provider = AdzunaJobProvider(
                settings=_test_settings(), client=client, sleep_fn=_no_op_sleep
            )
            result = await provider.search(
                JobSearchQuery(query="Python", results_per_page=2, max_pages=3)
            )
        assert result.pages_fetched == 2
        assert [p.source_job_id for p in result.postings] == ["1", "2", "3"]

    asyncio.run(run())
    assert requested_paths == ["/v1/api/jobs/in/search/1", "/v1/api/jobs/in/search/2"]


def test_mocked_auth_error_does_not_retry() -> None:
    """[MOCKED] HTTP 401/403 must fail immediately without retrying."""
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"error": "Unauthorized"})

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = AdzunaJobProvider(
                settings=_test_settings(), client=client, sleep_fn=_no_op_sleep
            )
            with pytest.raises(JobProviderAuthError):
                await provider.search(JobSearchQuery(query="Engineer"))

    asyncio.run(run())
    assert calls == 1


def test_mocked_bad_request_does_not_retry() -> None:
    """[MOCKED] HTTP 400 must fail immediately without retrying."""
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": "Invalid params"})

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = AdzunaJobProvider(
                settings=_test_settings(), client=client, sleep_fn=_no_op_sleep
            )
            with pytest.raises(JobProviderBadRequestError):
                await provider.search(JobSearchQuery(query="Engineer"))

    asyncio.run(run())
    assert calls == 1


def test_mocked_rate_limit_retries_then_recovers_and_stops_at_limit() -> None:
    """[MOCKED] HTTP 429 retries up to max_retries and raises when exhausted."""
    calls = 0

    def recovering_handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"count": 1, "results": [{"id": "9", "title": "DE"}]})

    async def run_recover() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(recovering_handler)
        ) as client:
            provider = AdzunaJobProvider(
                settings=_test_settings(ADZUNA_MAX_RETRIES=2),
                client=client,
                sleep_fn=_no_op_sleep,
            )
            result = await provider.search(JobSearchQuery(query="Data Engineer"))
            assert len(result.postings) == 1

    asyncio.run(run_recover())
    assert calls == 2

    exhausted_calls = 0

    def always_limited_handler(_: httpx.Request) -> httpx.Response:
        nonlocal exhausted_calls
        exhausted_calls += 1
        return httpx.Response(429)

    async def run_exhausted() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(always_limited_handler)
        ) as client:
            provider = AdzunaJobProvider(
                settings=_test_settings(ADZUNA_MAX_RETRIES=2),
                client=client,
                sleep_fn=_no_op_sleep,
            )
            with pytest.raises(JobProviderRateLimitError):
                await provider.search(JobSearchQuery(query="Data Engineer"))

    asyncio.run(run_exhausted())
    assert exhausted_calls == 3  # Initial attempt + 2 retries


def test_mocked_timeout_retries_and_redacts_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """[MOCKED] Timeouts retry cleanly and secrets never appear in logs or errors."""
    calls = 0

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout(
            f"Timed out requesting {request.url}",
            request=request,
        )

    async def run() -> str:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(timeout_handler)
        ) as client:
            provider = AdzunaJobProvider(
                settings=_test_settings(ADZUNA_MAX_RETRIES=1),
                client=client,
                sleep_fn=_no_op_sleep,
            )
            try:
                await provider.search(JobSearchQuery(query="Data Analyst"))
            except JobProviderTransientError as exc:
                return str(exc)
        raise AssertionError("Expected JobProviderTransientError")

    with caplog.at_level(logging.WARNING):
        error_msg = asyncio.run(run())

    assert calls == 2  # Initial attempt + 1 retry
    assert "test_app_id_secret" not in error_msg
    assert "test_app_key_secret" not in error_msg
    assert "test_app_id_secret" not in caplog.text
    assert "test_app_key_secret" not in caplog.text


def test_mocked_invalid_json_payload_raises_transient_error() -> None:
    """[MOCKED] Non-JSON or malformed top-level payload raises JobProviderTransientError."""

    def bad_json_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>gateway error</html>")

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(bad_json_handler)
        ) as client:
            provider = AdzunaJobProvider(
                settings=_test_settings(), client=client, sleep_fn=_no_op_sleep
            )
            with pytest.raises(JobProviderTransientError):
                await provider.search(JobSearchQuery(query="Python"))

    asyncio.run(run())
