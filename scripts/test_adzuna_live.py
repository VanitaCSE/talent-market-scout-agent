"""Live smoke test for the Adzuna Job Search API.

Reads credentials exclusively from the local `.env` file (or environment)
without ever printing secret values.
"""

import asyncio
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config.settings import load_settings
from app.services.job_providers import (
    AdzunaJobProvider,
    JobProviderError,
    JobSearchQuery,
)


def _print_credential_instructions() -> None:
    print()
    print("How to configure Adzuna API credentials:")
    print("  1. Register a free developer account at https://developer.adzuna.com/")
    print("  2. Create an application to obtain your App ID and App Key.")
    print("  3. Copy .env.example to .env in the project root:")
    print("       Copy-Item .env.example .env")
    print("  4. Set ADZUNA_APP_ID and ADZUNA_APP_KEY in .env (do NOT commit .env).")
    print("  5. Re-run: python scripts/test_adzuna_live.py")


async def main() -> int:
    """Execute a small live Adzuna query if credentials are configured."""
    settings = load_settings(ROOT / ".env")
    print(f"Configured provider: {settings.jobs_api_provider}")
    print(f"Configured country:  {settings.adzuna_country}")

    if not settings.has_adzuna_credentials():
        print("LIVE TEST: BLOCKED — API credentials missing.")
        _print_credential_instructions()
        return 2

    print("Adzuna credentials detected (values hidden). Running live smoke query...")
    provider = AdzunaJobProvider(settings=settings)
    query = JobSearchQuery(
        query="Data Analyst",
        location="Bengaluru",
        country=settings.adzuna_country,
        results_per_page=5,
        max_pages=1,
    )

    try:
        result = await provider.search(query)
    except JobProviderError as exc:
        print(f"LIVE TEST: FAIL — {exc}")
        return 1

    print(f"API total results reported: {result.total_results}")
    print(f"Pages fetched:              {result.pages_fetched}")
    print(f"Postings retrieved:         {len(result.postings)}")

    if result.warnings:
        print(f"Warnings:                   {len(result.warnings)}")

    if not result.postings:
        print("No postings returned for this query.")
        return 0

    print("\nSample retrieved postings:")
    for idx, posting in enumerate(result.postings[:5], start=1):
        if posting.salary_min is not None or posting.salary_max is not None:
            salary_str = (
                f"{posting.salary_min} - {posting.salary_max} {posting.salary_currency or ''} "
                f"({posting.salary_period}, disclosed={posting.salary_is_disclosed})"
            )
        else:
            salary_str = "Not disclosed"

        print(f"  {idx}. [{posting.source}] {posting.title}")
        print(f"     Employer:  {posting.company or 'Unknown'}")
        print(f"     Location:  {posting.location or 'Unknown'}")
        print(f"     Salary:    {salary_str}")
        print(f"     Posted at: {posting.posted_at.isoformat() if posting.posted_at else 'Unknown'}")
        print(f"     URL:       {posting.job_url or 'N/A'}")

    print("\nLIVE TEST: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
