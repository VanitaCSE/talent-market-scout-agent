"""Mocked unit tests for the LangChain @tool search_jobs definition."""

from datetime import datetime, timezone
import json

from langchain_core.tools import BaseTool
from pydantic import ValidationError
import pytest

from app.schemas.job import JobPosting
from app.services.job_providers.base import (
    JobProvider,
    JobProviderAuthError,
    JobSearchQuery,
    JobSearchResult,
)
from app.tools.jobs_search import (
    SearchJobsInput,
    build_search_jobs_tool,
    search_jobs,
)


class _MockToolProvider(JobProvider):
    def __init__(
        self,
        postings: list[JobPosting] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._postings = postings or []
        self._error = error
        self.received_queries: list[JobSearchQuery] = []

    @property
    def provider_name(self) -> str:
        return "mock_tool_provider"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        self.received_queries.append(query)
        if self._error is not None:
            raise self._error
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=len(self._postings),
            pages_fetched=1,
            postings=self._postings,
        )


def test_search_jobs_is_valid_langchain_tool_with_schema() -> None:
    """search_jobs must be a real LangChain BaseTool with SearchJobsInput schema."""
    assert isinstance(search_jobs, BaseTool)
    assert search_jobs.name == "search_jobs"
    assert search_jobs.args_schema is SearchJobsInput
    schema_fields = set(SearchJobsInput.model_fields.keys())
    assert {
        "job_role",
        "location",
        "country",
        "work_mode",
        "employment_type",
        "seniority",
        "days_back",
        "page",
        "results_per_page",
    }.issubset(schema_fields)


def test_search_jobs_input_rejects_invalid_arguments() -> None:
    """Invalid role, country code, days_back, or page must fail validation."""
    with pytest.raises(ValidationError):
        SearchJobsInput(job_role=" ")

    with pytest.raises(ValidationError):
        SearchJobsInput(job_role="Data Analyst", country="india")

    with pytest.raises(ValidationError):
        SearchJobsInput(job_role="Data Analyst", days_back=0)

    with pytest.raises(ValidationError):
        SearchJobsInput(job_role="Data Analyst", page=99)


def test_search_jobs_input_coerces_null_enums_to_defaults() -> None:
    """Null work_mode/employment_type from LLM JSON args coerce cleanly to defaults."""
    parsed = SearchJobsInput(
        job_role="Data Analyst",
        work_mode=None,
        employment_type=None,
    )
    assert parsed.work_mode == "unspecified"
    assert parsed.employment_type == "any"


def test_mocked_tool_calls_provider_and_returns_serializable_postings() -> None:
    """[MOCKED] Tool invokes injected provider, preserves constraints, and serializes."""
    posting = JobPosting(
        source="mock_tool_provider",
        source_job_id="jt-1",
        title="Senior Data Analyst",
        company="DataCorp",
        location="Bengaluru, India",
        salary_min=1200000,
        salary_max=1600000,
        salary_currency="INR",
        salary_period="annual",
        salary_is_disclosed=True,
        posted_at=datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc),
        job_url="https://example.invalid/jobs/jt-1",
    )
    provider = _MockToolProvider([posting])
    tool = build_search_jobs_tool(provider=provider)

    output = tool.invoke(
        {
            "job_role": "Data Analyst",
            "location": "Bengaluru, India",
            "seniority": "Senior",
            "days_back": 14,
            "page": 2,
            "results_per_page": 25,
        }
    )

    # JSON serializable check
    dumped = json.dumps(output)
    assert "jt-1" in dumped

    assert output["status"] == "ok"
    assert output["provider"] == "mock_tool_provider"
    assert output["returned_count"] == 1
    assert output["postings"][0]["source"] == "mock_tool_provider"
    assert output["postings"][0]["source_job_id"] == "jt-1"
    assert output["postings"][0]["job_url"] == "https://example.invalid/jobs/jt-1"

    sent_query = provider.received_queries[0]
    assert sent_query.query == "Senior Data Analyst"
    assert sent_query.location == "Bengaluru, India"
    assert sent_query.country == "in"
    assert sent_query.days_back == 14
    assert sent_query.page == 2
    assert sent_query.results_per_page == 25


def test_mocked_tool_handles_empty_results_and_provider_errors_safely() -> None:
    """[MOCKED] Empty responses and provider exceptions return structured outputs without secrets."""
    empty_tool = build_search_jobs_tool(provider=_MockToolProvider([]))
    empty_out = empty_tool.invoke({"job_role": "Rust Compiler Engineer", "location": "Boise, ID"})
    assert empty_out["status"] == "empty"
    assert empty_out["returned_count"] == 0
    assert empty_out["postings"] == []

    err_tool = build_search_jobs_tool(
        provider=_MockToolProvider(
            error=JobProviderAuthError("Auth failed with app_id=secret123&app_key=secret456")
        )
    )
    err_out = err_tool.invoke({"job_role": "Data Analyst", "location": "Bengaluru"})
    assert err_out["status"] == "error"
    assert err_out["postings"] == []
    assert "secret123" not in err_out["message"]
    assert "secret456" not in err_out["message"]
