"""Tests for the public TalentMarketScoutRunner interface."""

from datetime import datetime, timezone

from app.runner import TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult


class _RunnerMockProvider(JobProvider):
    @property
    def provider_name(self) -> str:
        return "mock_runner"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        now = datetime.now(timezone.utc)
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=2,
            pages_fetched=1,
            postings=[
                JobPosting(
                    source=self.provider_name,
                    source_job_id="run-1",
                    title=query.query,
                    company="RunnerCo",
                    description="Python and SQL data role.",
                    posted_at=now,
                    job_url="https://example.invalid/jobs/run-1",
                ),
                JobPosting(
                    source=self.provider_name,
                    source_job_id="run-2",
                    title=query.query,
                    company="RunnerCo 2",
                    description="Python and SQL analytics role.",
                    posted_at=now,
                    job_url="https://example.invalid/jobs/run-2",
                ),
            ],
        )


def test_runner_start_pause_resume_lifecycle() -> None:
    """Runner cleanly exposes interruption questions and resumes on same thread_id."""
    runner = TalentMarketScoutRunner(provider=_RunnerMockProvider())

    paused = runner.start_request(
        "Find engineering jobs.",
        thread_id="runner-thread-1",
        min_postings_target=2,
    )
    assert paused.interrupted is True
    assert paused.status == "interrupted"
    assert paused.thread_id == "runner-thread-1"
    assert len(paused.clarification_questions) >= 1

    resumed = runner.resume_request(
        thread_id="runner-thread-1",
        answers={"job_role": "Backend Engineer", "location": "Bengaluru, India"},
    )
    assert resumed.interrupted is False
    assert resumed.status == "completed"
    assert resumed.thread_id == "runner-thread-1"
    assert resumed.eligible_counts["demand"] == 2
    assert len(resumed.run_notes) >= 4
