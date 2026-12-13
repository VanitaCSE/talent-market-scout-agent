"""CLI demonstration of the LangGraph Talent Market Scout workflow and HITL resume."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config.settings import load_settings
from app.runner import ScoutRunResult, TalentMarketScoutRunner
from app.schemas.job import JobPosting
from app.services.job_providers.adzuna import AdzunaJobProvider
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult


class DemoMockJobProvider(JobProvider):
    """Explicitly labeled deterministic mock provider for offline CLI demos."""

    @property
    def provider_name(self) -> str:
        return "mock_demo"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        now = datetime.now(timezone.utc)
        postings = [
            JobPosting(
                source=self.provider_name,
                source_job_id=f"demo-{i}",
                title=f"{query.query} ({i})",
                company=f"Demo Employer {i}",
                description=(
                    f"Mock posting {i} for {query.query} requiring SQL, Python, and analytics."
                ),
                location=query.location or "Bengaluru, India",
                salary_min=1000000 + (i * 100000),
                salary_max=1400000 + (i * 100000),
                salary_currency="INR",
                salary_period="annual",
                salary_is_disclosed=True,
                posted_at=now,
                job_url=f"https://example.invalid/jobs/demo-{i}",
            )
            for i in range(1, 6)
        ]
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=len(postings),
            pages_fetched=1,
            postings=postings,
        )


def _print_result(label: str, result: ScoutRunResult) -> None:
    print(f"\n=== {label} ===")
    print(f"Thread ID:       {result.thread_id}")
    print(f"Runner Status:   {result.status}")
    print(f"Workflow Status: {result.workflow_status}")
    print(f"Interrupted:     {result.interrupted}")
    if result.clarification_questions:
        print("Clarification Questions:")
        for idx, q in enumerate(result.clarification_questions, start=1):
            print(f"  {idx}. {q}")
    print(f"Search Attempts: {result.search_attempt}")
    print(f"Eligible Counts: {result.eligible_counts}")
    if result.search_errors:
        print(f"Errors:          {result.search_errors}")
    print("Run Notes:")
    for note in result.run_notes:
        print(f"  - {note}")


def main() -> int:
    """Demonstrate clear, ambiguous-interrupted, and resumed execution flows."""
    parser = argparse.ArgumentParser(description="Run Talent Market Scout LangGraph demo.")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Use AdzunaJobProvider if local .env credentials exist.",
    )
    args = parser.parse_args()

    settings = load_settings(ROOT / ".env")
    if args.live and settings.has_adzuna_credentials():
        print("Provider mode: LIVE Adzuna API (credentials loaded from .env)")
        provider: JobProvider = AdzunaJobProvider(settings=settings)
    else:
        if args.live:
            print("Live credentials missing in .env; falling back to DemoMockJobProvider.")
        else:
            print("Provider mode: DETERMINISTIC MOCK DEMO (not real market evidence)")
        provider = DemoMockJobProvider()

    runner = TalentMarketScoutRunner(provider=provider)

    # 1. Clear request skips interrupt()
    clear_res = runner.start_request(
        "Find Data Analyst jobs in Bengaluru, India.",
        thread_id="demo-clear-thread",
        min_postings_target=5,
    )
    _print_result("1. CLEAR REQUEST FLOW", clear_res)

    # 2. Ambiguous request pauses via interrupt()
    paused_res = runner.start_request(
        "Find engineering jobs.",
        thread_id="demo-hitl-thread",
        min_postings_target=5,
    )
    _print_result("2. AMBIGUOUS REQUEST (PAUSED)", paused_res)

    # 3. Resume SAME thread_id using Command(resume=...)
    resumed_res = runner.resume_request(
        thread_id="demo-hitl-thread",
        answers={
            "job_role": "Backend Engineer",
            "location": "Bengaluru, India",
            "preferences": "Senior, hybrid",
        },
    )
    _print_result("3. RESUMED SAME THREAD (COMPLETED)", resumed_res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
