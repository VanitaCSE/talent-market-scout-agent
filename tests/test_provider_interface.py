"""Tests for the provider-agnostic JobProvider interface contract."""

import asyncio

import pytest

from app.config.settings import Settings
from app.schemas.job import JobPosting
from app.services.job_providers import (
    AdzunaJobProvider,
    JobProvider,
    JobSearchQuery,
    JobSearchResult,
)


class _StubSecondaryProvider(JobProvider):
    """Minimal in-memory provider verifying polymorphic multi-provider support."""

    @property
    def provider_name(self) -> str:
        return "stub_secondary"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=1,
            pages_fetched=1,
            postings=[
                JobPosting(
                    source=self.provider_name,
                    source_job_id="stub-1",
                    title=query.query,
                    location=query.location,
                )
            ],
        )


def test_job_provider_abc_cannot_be_instantiated() -> None:
    """Abstract base class enforces implementation of provider_name and search."""
    with pytest.raises(TypeError):
        JobProvider()  # type: ignore[abstract]


def test_adzuna_implements_job_provider() -> None:
    """AdzunaJobProvider satisfies the JobProvider contract."""
    provider = AdzunaJobProvider(settings=Settings(_env_file=None))
    assert isinstance(provider, JobProvider)
    assert provider.provider_name == "adzuna"


def test_multiple_providers_share_identical_search_contract() -> None:
    """Upstream callers can swap or combine providers without changing query/result types."""
    provider: JobProvider = _StubSecondaryProvider()
    result = asyncio.run(
        provider.search(JobSearchQuery(query="Data Scientist", location="Bengaluru"))
    )

    assert result.provider == "stub_secondary"
    assert len(result.postings) == 1
    assert result.postings[0].source == "stub_secondary"
    assert result.postings[0].source_job_id == "stub-1"
