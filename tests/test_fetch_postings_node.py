"""Tests for fetch_postings node with deterministic mocked and failing providers."""

from datetime import datetime, timezone

from app.nodes.fetch_postings import make_fetch_postings_node
from app.schemas.job import JobPosting
from app.services.job_providers.base import (
    JobProvider,
    JobProviderTransientError,
    JobSearchQuery,
    JobSearchResult,
)


class _MockSuccessProvider(JobProvider):
    def __init__(self, postings: list[JobPosting]) -> None:
        self._postings = postings
        self.queries: list[JobSearchQuery] = []

    @property
    def provider_name(self) -> str:
        return "mock_provider"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        self.queries.append(query)
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=len(self._postings),
            pages_fetched=1,
            postings=self._postings,
        )


class _MockFailingProvider(JobProvider):
    @property
    def provider_name(self) -> str:
        return "mock_failing"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        raise JobProviderTransientError("Simulated network timeout")


def test_fetch_postings_retrieves_and_preserves_provenance() -> None:
    """First fetch stores normalized postings with source, ID, and URL intact."""
    posting = JobPosting(
        source="mock_provider",
        source_job_id="m-1",
        title="Data Analyst",
        company="MockCo",
        location="Bengaluru, India",
        posted_at=datetime.now(timezone.utc),
        job_url="https://example.invalid/jobs/m-1",
    )
    provider = _MockSuccessProvider([posting])
    node = make_fetch_postings_node(provider=provider)

    update = node(
        {
            "search_plan": {
                "primary_role": "Data Analyst",
                "title_variants": ["Data Analyst"],
                "location": "Bengaluru, India",
                "country_code": "in",
                "days_back": 30,
                "max_results": 50,
                "max_pages": 2,
            },
            "search_attempt": 0,
            "retrieved_postings": [],
            "search_errors": [],
            "run_notes": [],
        }
    )

    assert update["search_attempt"] == 1
    assert len(update["retrieved_postings"]) == 1
    assert update["retrieved_postings"][0]["source"] == "mock_provider"
    assert update["retrieved_postings"][0]["source_job_id"] == "m-1"
    assert update["search_errors"] == []


def test_fetch_postings_handles_empty_results_and_provider_errors_honestly() -> None:
    """Empty results and provider failures never fabricate fake postings."""
    empty_node = make_fetch_postings_node(provider=_MockSuccessProvider([]))
    empty_update = empty_node(
        {
            "search_plan": {"primary_role": "Data Analyst", "title_variants": ["Data Analyst"]},
            "search_attempt": 0,
            "retrieved_postings": [],
            "search_errors": [],
            "run_notes": [],
        }
    )
    assert empty_update["retrieved_postings"] == []
    assert empty_update["search_errors"] == []

    fail_node = make_fetch_postings_node(provider=_MockFailingProvider())
    fail_update = fail_node(
        {
            "search_plan": {"primary_role": "Data Analyst", "title_variants": ["Data Analyst"]},
            "search_attempt": 0,
            "retrieved_postings": [],
            "search_errors": [],
            "run_notes": [],
        }
    )
    assert fail_update["retrieved_postings"] == []
    assert len(fail_update["search_errors"]) == 1
    assert "Simulated network timeout" in fail_update["search_errors"][0]
