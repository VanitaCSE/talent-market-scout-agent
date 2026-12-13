"""Adzuna Job Search API provider implementation."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import hashlib
import logging
import re
import threading
from typing import Any

import httpx
from pydantic import ValidationError

from app.config.settings import Settings, get_settings
from app.schemas.job import JobPosting
from app.services.job_providers.base import (
    JobProvider,
    JobProviderAuthError,
    JobProviderBadRequestError,
    JobProviderConfigError,
    JobProviderRateLimitError,
    JobProviderRequestLimitError,
    JobProviderTransientError,
    JobSearchQuery,
    JobSearchResult,
)

logger = logging.getLogger(__name__)

# Official Adzuna country code -> local salary currency mapping
ADZUNA_COUNTRY_CURRENCIES: dict[str, str] = {
    "at": "EUR",
    "au": "AUD",
    "be": "EUR",
    "br": "BRL",
    "ca": "CAD",
    "ch": "CHF",
    "de": "EUR",
    "es": "EUR",
    "fr": "EUR",
    "gb": "GBP",
    "in": "INR",
    "it": "EUR",
    "nl": "EUR",
    "nz": "NZD",
    "pl": "PLN",
    "sg": "SGD",
    "us": "USD",
    "za": "ZAR",
}

_SECRET_QUERY_RE = re.compile(r"(app_id|app_key)=[^&\s]+", re.IGNORECASE)


def redact_sensitive_text(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Remove credential query parameters and known secret strings from text."""
    cleaned = _SECRET_QUERY_RE.sub(r"\1=[REDACTED]", text)
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


_REDUNDANT_COUNTRY_SUFFIXES: frozenset[str] = frozenset(
    {
        "in",
        "ind",
        "india",
        "us",
        "usa",
        "u.s.",
        "u.s.a.",
        "united states",
        "united states of america",
        "uk",
        "gb",
        "great britain",
        "england",
        "united kingdom",
        "ca",
        "canada",
        "au",
        "australia",
        "de",
        "germany",
        "fr",
        "france",
        "sg",
        "sgp",
        "singapore",
        "nl",
        "netherlands",
    }
)

_INDIA_CITY_BY_STATE_HINTS: dict[str, frozenset[str]] = {
    "karnataka": frozenset({"bengaluru", "bangalore", "mysuru", "mysore", "mangaluru"}),
    "maharashtra": frozenset({"mumbai", "pune", "nagpur", "thane", "navi mumbai"}),
    "tamil nadu": frozenset({"chennai", "coimbatore", "madurai"}),
    "telangana": frozenset({"hyderabad", "secunderabad", "warangal"}),
    "haryana": frozenset({"gurugram", "gurgaon", "faridabad"}),
    "uttar pradesh": frozenset({"noida", "greater noida", "lucknow", "kanpur"}),
    "west bengal": frozenset({"kolkata", "calcutta"}),
    "delhi": frozenset({"delhi", "new delhi"}),
}


def normalize_adzuna_where(location: str | None, country: str | None = None) -> str | None:
    """Strip redundant country/remote suffixes when calling a country-scoped Adzuna endpoint."""
    if not location:
        return None
    parts = [re.sub(r"\s+", " ", part.strip()) for part in location.split(",") if part.strip()]
    while parts and parts[-1].lower() in _REDUNDANT_COUNTRY_SUFFIXES:
        parts.pop()
    if not parts:
        return None
    if len(parts) == 1 and parts[0].lower() in {"remote", "anywhere", "global", "work from home"}:
        return None
    cc = (country or "").strip().lower()
    if cc == "in" and len(parts) == 2:
        city_lower = parts[0].lower()
        state_lower = parts[1].lower()
        if city_lower in _INDIA_CITY_BY_STATE_HINTS.get(state_lower, frozenset()):
            return parts[0]
    return ", ".join(parts)


class OutboundHttpRequestBudget:
    """Thread-safe counter enforcing a hard cap on outbound Adzuna HTTP GET attempts."""

    def __init__(self, max_requests: int | None = None) -> None:
        if max_requests is not None and max_requests < 1:
            raise ValueError("max_requests must be >= 1 when configured.")
        self._max_requests = max_requests
        self._count = 0
        self._lock = threading.Lock()

    @property
    def count(self) -> int:
        """Return the number of outbound HTTP GET attempts authorized."""
        with self._lock:
            return self._count

    @property
    def max_requests(self) -> int | None:
        """Return the configured maximum outbound requests, or None if unbounded."""
        return self._max_requests

    def consume(self) -> int:
        """Authorize one outbound attempt before network I/O, or raise before connecting."""
        with self._lock:
            if self._max_requests is not None and self._count >= self._max_requests:
                raise JobProviderRequestLimitError(
                    f"Single-request HTTP guard blocked additional Adzuna GET request "
                    f"(limit={self._max_requests}, executed={self._count})."
                )
            self._count += 1
            return self._count


class _GuardedAsyncClient(httpx.AsyncClient):
    """AsyncClient enforcing OutboundHttpRequestBudget at the HTTP GET boundary."""

    def __init__(self, budget: OutboundHttpRequestBudget, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._budget = budget

    async def get(self, url: httpx.URL | str, **kwargs: Any) -> httpx.Response:  # type: ignore[override]
        self._budget.consume()
        return await super().get(url, **kwargs)


class AdzunaJobProvider(JobProvider):
    """Async client for the official Adzuna Job Search API.

    Endpoint:
        GET https://api.adzuna.com/v1/api/jobs/{country}/search/{page}
    """

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.AsyncClient | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        max_outbound_http_requests: int | None = None,
        request_budget: OutboundHttpRequestBudget | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._sleep = sleep_fn
        effective_cap = max_outbound_http_requests
        if effective_cap is None:
            effective_cap = (
                1
                if self._settings.live_enforce_single_http_request
                else self._settings.max_http_requests
            )
        self._budget = request_budget or OutboundHttpRequestBudget(max_requests=effective_cap)

    @property
    def outbound_http_requests_count(self) -> int:
        """Return actual outbound HTTP GET attempts made through this provider."""
        return self._budget.count

    @property
    def provider_name(self) -> str:
        return "adzuna"

    def _require_credentials(self) -> tuple[str, str]:
        if not self._settings.has_adzuna_credentials():
            raise JobProviderConfigError(
                "Adzuna API credentials are missing. Set ADZUNA_APP_ID and ADZUNA_APP_KEY."
            )
        assert self._settings.adzuna_app_id is not None
        assert self._settings.adzuna_app_key is not None
        return (
            self._settings.adzuna_app_id.get_secret_value().strip(),
            self._settings.adzuna_app_key.get_secret_value().strip(),
        )

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        """Execute paginated search against Adzuna and return normalized JobPostings."""
        app_id, app_key = self._require_credentials()
        country = (query.country or self._settings.adzuna_country).lower()
        results_per_page = min(query.results_per_page, self._settings.adzuna_results_per_page)
        if query.max_raw_postings is not None:
            results_per_page = min(results_per_page, query.max_raw_postings)
        max_pages = min(query.max_pages, self._settings.adzuna_max_pages)

        postings: list[JobPosting] = []
        seen_ids: set[str] = set()
        warnings: list[str] = []
        total_results: int | None = None
        pages_fetched = 0
        raw_items_seen = 0

        async def _run_with_client(http_client: httpx.AsyncClient) -> None:
            nonlocal total_results, pages_fetched, raw_items_seen

            start_page = query.page
            for page in range(start_page, start_page + max_pages):
                if query.max_raw_postings is not None and len(postings) >= query.max_raw_postings:
                    break
                if (
                    page > start_page
                    and not self._settings.live_enforce_single_http_request
                    and self._budget.max_requests is not None
                    and self._budget.max_requests > 1
                    and self._budget.count >= self._budget.max_requests
                ):
                    warnings.append(
                        f"Stopped pagination at page {page} because HTTP request budget "
                        f"({self._budget.max_requests}) was reached."
                    )
                    break

                try:
                    payload = await self._fetch_page(
                        http_client=http_client,
                        country=country,
                        page=page,
                        query=query,
                        results_per_page=results_per_page,
                        app_id=app_id,
                        app_key=app_key,
                    )
                except (
                    JobProviderRequestLimitError,
                    JobProviderRateLimitError,
                    JobProviderTransientError,
                ) as exc:
                    if (
                        page > start_page
                        and postings
                        and not self._settings.live_enforce_single_http_request
                        and self._budget.max_requests != 1
                    ):
                        warnings.append(
                            f"Stopped pagination at page {page} while preserving {len(postings)} "
                            f"posting(s) from prior page(s): {exc}"
                        )
                        break
                    raise
                pages_fetched += 1

                raw_count = payload.get("count")
                if total_results is None:
                    if isinstance(raw_count, int) and not isinstance(raw_count, bool):
                        total_results = raw_count
                    elif isinstance(raw_count, float) and raw_count.is_integer():
                        total_results = int(raw_count)
                    elif isinstance(raw_count, str) and raw_count.strip().isdigit():
                        total_results = int(raw_count.strip())

                raw_results = payload.get("results")
                if not isinstance(raw_results, list):
                    raise JobProviderTransientError(
                        "Adzuna API returned an unexpected payload without a 'results' list."
                    )

                if not raw_results:
                    break

                raw_items_seen += len(raw_results)
                retrieved_at = datetime.now(timezone.utc)
                for item in raw_results:
                    normalized = self._normalize_item(
                        item=item,
                        country=country,
                        retrieved_at=retrieved_at,
                        warnings=warnings,
                    )
                    if normalized is not None:
                        if normalized.source_job_id in seen_ids:
                            continue
                        seen_ids.add(normalized.source_job_id)
                        postings.append(normalized)
                        if query.max_raw_postings is not None and len(postings) >= query.max_raw_postings:
                            break

                if query.max_raw_postings is not None and len(postings) >= query.max_raw_postings:
                    break
                if len(raw_results) < results_per_page:
                    break
                if total_results is not None and raw_items_seen >= total_results:
                    break

        if self._client is not None:
            await _run_with_client(self._client)
        else:
            timeout = httpx.Timeout(
                self._settings.adzuna_timeout_seconds,
                connect=min(10.0, self._settings.adzuna_timeout_seconds),
            )
            async with _GuardedAsyncClient(budget=self._budget, timeout=timeout) as owned_client:
                await _run_with_client(owned_client)

        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=total_results,
            pages_fetched=pages_fetched,
            postings=postings,
            warnings=warnings,
        )

    async def _fetch_page(
        self,
        http_client: httpx.AsyncClient,
        country: str,
        page: int,
        query: JobSearchQuery,
        results_per_page: int,
        app_id: str,
        app_key: str,
    ) -> dict[str, Any]:
        """Fetch a single Adzuna search page with bounded exponential backoff."""
        base_url = self._settings.adzuna_base_url.rstrip("/")
        url = f"{base_url}/{country}/search/{page}"
        params: dict[str, str | int] = {
            "app_id": app_id,
            "app_key": app_key,
            "results_per_page": results_per_page,
            "what": query.query,
            "content-type": "application/json",
        }
        where_param = normalize_adzuna_where(query.location, country)
        if where_param:
            params["where"] = where_param
        if query.days_back is not None:
            params["max_days_old"] = query.days_back
        if query.full_time_only:
            params["full_time"] = 1
        if query.permanent_only:
            params["permanent"] = 1

        max_retries = self._settings.adzuna_max_retries
        secrets = (app_id, app_key)

        for attempt in range(max_retries + 1):
            if not isinstance(http_client, _GuardedAsyncClient):
                self._budget.consume()
            try:
                response = await http_client.get(
                    url, params=params, headers={"Accept": "application/json"}
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                safe_err = redact_sensitive_text(str(exc), secrets)
                logger.warning(
                    "Adzuna transient request error on country=%s page=%s attempt=%s: %s",
                    country,
                    page,
                    attempt + 1,
                    safe_err,
                )
                if attempt >= max_retries:
                    raise JobProviderTransientError(
                        f"Adzuna request failed after {max_retries + 1} attempts: {safe_err}"
                    ) from exc
                await self._sleep(self._compute_backoff(attempt))
                continue

            status = response.status_code
            logger.info(
                "Adzuna response country=%s page=%s status=%s", country, page, status
            )

            if status in (401, 403):
                raise JobProviderAuthError(
                    f"Adzuna authentication failed with HTTP {status}. Verify ADZUNA_APP_ID and ADZUNA_APP_KEY."
                )

            if status in (400, 404, 422):
                raise JobProviderBadRequestError(
                    f"Adzuna rejected request parameters with HTTP {status}."
                )

            if status == 429:
                if attempt >= max_retries:
                    raise JobProviderRateLimitError(
                        f"Adzuna rate limit exceeded (HTTP 429) after {max_retries + 1} attempts."
                    )
                retry_after = self._parse_retry_after(response.headers.get("Retry-After"))
                delay = retry_after if retry_after is not None else self._compute_backoff(attempt)
                await self._sleep(delay)
                continue

            if status >= 500:
                if attempt >= max_retries:
                    raise JobProviderTransientError(
                        f"Adzuna server error HTTP {status} persisted after {max_retries + 1} attempts."
                    )
                await self._sleep(self._compute_backoff(attempt))
                continue

            if status >= 400:
                raise JobProviderBadRequestError(
                    f"Adzuna returned unexpected client error HTTP {status}."
                )

            try:
                data = response.json()
            except ValueError as exc:
                raise JobProviderTransientError(
                    "Adzuna API returned invalid JSON."
                ) from exc

            if not isinstance(data, dict):
                raise JobProviderTransientError(
                    "Adzuna API returned a non-object JSON payload."
                )
            return data

        raise JobProviderTransientError("Adzuna request terminated unexpectedly.")

    def _compute_backoff(self, attempt: int) -> float:
        base = self._settings.adzuna_retry_backoff_seconds
        return min(10.0, base * (2**attempt))

    @staticmethod
    def _parse_retry_after(header_value: str | None) -> float | None:
        if not header_value:
            return None
        try:
            seconds = float(header_value.strip())
        except ValueError:
            return None
        return max(0.0, min(10.0, seconds))

    def _normalize_item(
        self,
        item: Any,
        country: str,
        retrieved_at: datetime,
        warnings: list[str],
    ) -> JobPosting | None:
        """Map one Adzuna JSON result dict into a validated JobPosting."""
        if not isinstance(item, dict):
            warnings.append("Skipped non-object job item in Adzuna response.")
            return None

        job_id = item.get("id")
        title = item.get("title")
        if not str(title or "").strip():
            warnings.append("Skipped Adzuna item missing required title.")
            return None

        raw_id_str = str(job_id).strip() if job_id is not None else ""
        if not raw_id_str:
            redirect = str(item.get("redirect_url") or "").strip()
            comp_raw = item.get("company")
            comp_str = (
                str(comp_raw.get("display_name") or "").strip()
                if isinstance(comp_raw, dict)
                else ""
            )
            loc_raw = item.get("location")
            loc_str = (
                str(loc_raw.get("display_name") or "").strip()
                if isinstance(loc_raw, dict)
                else ""
            )
            desc_str = str(item.get("description") or "").strip()
            if not (redirect or comp_str or len(desc_str) >= 20):
                warnings.append("Skipped Adzuna item missing id and identifying evidence.")
                return None
            identity_basis = "|".join(
                [
                    country,
                    str(title).strip().lower(),
                    comp_str.lower(),
                    loc_str.lower(),
                    redirect.lower(),
                    desc_str[:200].lower(),
                ]
            )
            digest = hashlib.sha256(identity_basis.encode("utf-8")).hexdigest()[:16]
            raw_id_str = f"missing-id-{digest}"
            warnings.append(
                f"Adzuna item '{str(title).strip()}' omitted id; assigned fallback identity {raw_id_str}."
            )

        company_obj = item.get("company")
        company_name = (
            company_obj.get("display_name") if isinstance(company_obj, dict) else None
        )

        location_obj = item.get("location")
        location_display = None
        area_country = None
        area_city = None
        if isinstance(location_obj, dict):
            location_display = location_obj.get("display_name")
            area = location_obj.get("area")
            if isinstance(area, list) and area:
                area_country = str(area[0]).strip() or None
                if len(area) > 1:
                    area_city = str(area[-1]).strip() or None

        if not area_country:
            area_country = country.upper()

        employment_parts = [
            str(part).strip()
            for part in (item.get("contract_time"), item.get("contract_type"))
            if part and str(part).strip()
        ]
        employment_type = " / ".join(employment_parts) if employment_parts else None

        raw_min = self._safe_float(item.get("salary_min"))
        raw_max = self._safe_float(item.get("salary_max"))
        clean_min = raw_min if (raw_min is not None and raw_min > 0) else None
        clean_max = raw_max if (raw_max is not None and raw_max > 0) else None
        has_positive_salary = clean_min is not None or clean_max is not None

        raw_predicted = item.get("salary_is_predicted")
        salary_is_predicted: bool | None = None
        if raw_predicted is not None:
            salary_is_predicted = str(raw_predicted).strip().lower() in {"1", "true"}

        currency = ADZUNA_COUNTRY_CURRENCIES.get(country) if has_positive_salary else None
        period = "annual" if has_positive_salary else None
        is_disclosed = bool(has_positive_salary and not salary_is_predicted)

        posted_at = item.get("created")
        job_url = item.get("redirect_url")

        candidate: dict[str, Any] = {
            "source": self.provider_name,
            "source_job_id": raw_id_str,
            "title": str(title).strip(),
            "company": company_name,
            "description": item.get("description"),
            "location": location_display,
            "country": area_country,
            "city": area_city,
            "employment_type": employment_type,
            "salary_min": clean_min,
            "salary_max": clean_max,
            "salary_currency": currency,
            "salary_period": period,
            "salary_is_disclosed": is_disclosed,
            "salary_is_predicted": salary_is_predicted,
            "raw_salary_min": raw_min,
            "raw_salary_max": raw_max,
            "raw_salary_currency": ADZUNA_COUNTRY_CURRENCIES.get(country) if (raw_min is not None or raw_max is not None) else None,
            "raw_salary_period": "annual" if (raw_min is not None or raw_max is not None) else None,
            "posted_at": posted_at,
            "raw_posted_at": str(posted_at) if posted_at is not None else None,
            "job_url": job_url,
            "raw_job_url": str(job_url) if job_url is not None else None,
            "retrieved_at": retrieved_at,
        }

        try:
            return JobPosting.model_validate(candidate)
        except ValidationError as exc:
            error_fields = {
                str(err["loc"][0]) for err in exc.errors() if err.get("loc")
            }
            if "posted_at" in error_fields:
                candidate["posted_at"] = None
                warnings.append(f"Posting {job_id}: ignored invalid posted_at timestamp.")
            if "job_url" in error_fields:
                candidate["job_url"] = None
                warnings.append(f"Posting {job_id}: ignored invalid job_url.")
            try:
                return JobPosting.model_validate(candidate)
            except ValidationError:
                warnings.append(f"Skipped Adzuna item {job_id} due to schema validation error.")
                return None

    @staticmethod
    def _safe_float(value: object) -> float | None:
        if value is None or value == "":
            return None
        try:
            return float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
