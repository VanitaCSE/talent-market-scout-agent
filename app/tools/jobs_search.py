"""LangChain @tool wrapper exposing the JobProvider abstraction to LLMs."""

import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal, TypeVar

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field, field_validator

from app.services.job_providers.adzuna import AdzunaJobProvider, redact_sensitive_text
from app.services.job_providers.base import JobProvider, JobProviderError, JobSearchQuery
from app.utils.location import infer_country_code

_T = TypeVar("_T")


def _run_coro_sync(coro_fn: Callable[[], Coroutine[Any, Any, _T]]) -> _T:
    """Run an async provider call safely from synchronous LangChain tool execution."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_fn())

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro_fn())).result()


class SearchJobsInput(BaseModel):
    """Validated argument schema exposed to LLM tool calling."""

    job_role: str = Field(
        ...,
        min_length=2,
        description="Target job title or role keywords (e.g., 'Data Analyst', 'Backend Engineer').",
    )
    location: str | None = Field(
        default=None,
        description="City, state, or region name (e.g., 'Bengaluru, India'). Omit if remote without city.",
    )
    country: str | None = Field(
        default=None,
        description="2-letter ISO country code (e.g., 'in', 'us', 'gb').",
    )
    work_mode: Literal["onsite", "hybrid", "remote", "unspecified"] | None = Field(
        default="unspecified",
        description="Work arrangement preference ('onsite', 'hybrid', 'remote', or 'unspecified').",
    )
    employment_type: Literal["full_time", "part_time", "contract", "permanent", "any"] | None = Field(
        default="any",
        description="Employment contract filter ('full_time', 'part_time', 'contract', 'permanent', or 'any').",
    )
    seniority: str | None = Field(
        default=None,
        description="Optional seniority modifier (e.g., 'Junior', 'Senior', 'Principal').",
    )
    days_back: int = Field(
        default=30,
        ge=1,
        le=365,
        description="Lookback window in days for posting recency (1-365).",
    )
    page: int = Field(
        default=1,
        ge=1,
        le=5,
        description="1-based page index for pagination (1-5).",
    )
    results_per_page: int = Field(
        default=25,
        ge=1,
        le=50,
        description="Maximum postings to fetch per page (1-50).",
    )
    max_pages: int = Field(
        default=1,
        ge=1,
        le=5,
        description="Maximum consecutive pages to fetch in this tool invocation (1-5).",
    )

    @field_validator("job_role", mode="before")
    @classmethod
    def _clean_role(cls, value: object) -> str:
        text = str(value or "").strip()
        if len(text) < 2:
            raise ValueError("job_role must be at least 2 characters.")
        return text

    @field_validator("work_mode", mode="before")
    @classmethod
    def _default_work_mode(cls, value: object) -> str:
        if value is None or str(value).strip() == "":
            return "unspecified"
        return str(value).strip().lower()

    @field_validator("employment_type", mode="before")
    @classmethod
    def _default_employment_type(cls, value: object) -> str:
        if value is None or str(value).strip() == "":
            return "any"
        return str(value).strip().lower()

    @field_validator("location", "seniority", mode="before")
    @classmethod
    def _clean_optional(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text if text else None

    @field_validator("country", mode="before")
    @classmethod
    def _normalize_country(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip().lower()
        if not text:
            return None
        if text == "uk":
            return "gb"
        if len(text) != 2 or not text.isalpha():
            raise ValueError("country must be a 2-letter ISO code.")
        return text


class SearchJobsToolOutput(BaseModel):
    """Serializable, structured output returned to the LLM as a ToolMessage payload."""

    status: Literal["ok", "empty", "error"]
    provider: str
    query: dict[str, Any]
    total_results: int | None = None
    returned_count: int = 0
    pages_fetched: int = 0
    postings: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    message: str


def _build_provider_query(args: SearchJobsInput) -> JobSearchQuery:
    """Convert validated tool arguments into a provider query without broadening constraints."""
    role = args.job_role
    if args.seniority and args.seniority.lower() not in role.lower():
        role = f"{args.seniority} {role}".strip()
    if args.work_mode == "remote" and "remote" not in role.lower():
        role = f"{role} remote".strip()

    country = args.country or (
        infer_country_code(args.location) if args.location else None
    )

    return JobSearchQuery(
        query=role,
        location=args.location,
        country=country,
        days_back=args.days_back,
        page=args.page,
        results_per_page=args.results_per_page,
        max_pages=args.max_pages,
        full_time_only=(args.employment_type == "full_time"),
        permanent_only=(args.employment_type == "permanent"),
    )


def build_search_jobs_tool(provider: JobProvider | None = None) -> BaseTool:
    """Construct a LangChain @tool bound to the given (or default) JobProvider."""
    active_provider = provider or AdzunaJobProvider()

    @tool("search_jobs", args_schema=SearchJobsInput)
    def search_jobs(
        job_role: str,
        location: str | None = None,
        country: str | None = None,
        work_mode: Literal["onsite", "hybrid", "remote", "unspecified"] = "unspecified",
        employment_type: Literal[
            "full_time", "part_time", "contract", "permanent", "any"
        ] = "any",
        seniority: str | None = None,
        days_back: int = 30,
        page: int = 1,
        results_per_page: int = 25,
        max_pages: int = 1,
    ) -> dict[str, Any]:
        """Search authorized job-data providers for real job postings matching a hiring request.

        Preserves user-specified role, location, seniority, and work_mode constraints without
        silently broadening them. Returns normalized postings with source provenance and URLs.
        """
        validated = SearchJobsInput(
            job_role=job_role,
            location=location,
            country=country,
            work_mode=work_mode,
            employment_type=employment_type,
            seniority=seniority,
            days_back=days_back,
            page=page,
            results_per_page=results_per_page,
            max_pages=max_pages,
        )
        provider_query = _build_provider_query(validated)

        try:
            result = _run_coro_sync(lambda: active_provider.search(provider_query))
        except JobProviderError as exc:
            safe_error = redact_sensitive_text(str(exc))
            return SearchJobsToolOutput(
                status="error",
                provider=active_provider.provider_name,
                query=provider_query.model_dump(),
                total_results=None,
                returned_count=0,
                pages_fetched=0,
                postings=[],
                warnings=[safe_error],
                message=f"Job search failed via '{active_provider.provider_name}': {safe_error}",
            ).model_dump(mode="json")

        serialized_postings = [p.model_dump(mode="json") for p in result.postings]
        if not serialized_postings:
            return SearchJobsToolOutput(
                status="empty",
                provider=result.provider,
                query=provider_query.model_dump(),
                total_results=result.total_results,
                returned_count=0,
                pages_fetched=result.pages_fetched,
                postings=[],
                warnings=result.warnings,
                message=(
                    f"No job postings found on '{result.provider}' for '{provider_query.query}'."
                ),
            ).model_dump(mode="json")

        return SearchJobsToolOutput(
            status="ok",
            provider=result.provider,
            query=provider_query.model_dump(),
            total_results=result.total_results,
            returned_count=len(serialized_postings),
            pages_fetched=result.pages_fetched,
            postings=serialized_postings,
            warnings=result.warnings,
            message=(
                f"Retrieved {len(serialized_postings)} job posting(s) from '{result.provider}'."
            ),
        ).model_dump(mode="json")

    return search_jobs


search_jobs = build_search_jobs_tool()
