"""Deterministic offline JobProvider used strictly for offline CLI runs and samples."""

from datetime import datetime, timedelta, timezone

from app.schemas.job import JobPosting
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult


class OfflineMockJobProvider(JobProvider):
    """Explicitly labeled deterministic mock provider making zero network or API calls."""

    def __init__(self, reference_now: datetime | None = None) -> None:
        self._now = reference_now or datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

    @property
    def provider_name(self) -> str:
        return "mock_offline_provider"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        """Generate deterministic, constraint-preserving mock postings offline."""
        target_count = min(max(1, query.results_per_page), 12)
        role_label = query.query.strip() or "Software Role"
        location_label = query.location.strip() if query.location else "Remote"
        currency = "USD" if query.country == "us" else "GBP" if query.country == "gb" else "INR"
        base_min = 95000 if currency == "USD" else 55000 if currency == "GBP" else 1000000

        skill_sets = [
            "Python, SQL, PostgreSQL, Docker, Communication",
            "Python, AWS, Kubernetes, FastAPI, Docker",
            "SQL, Tableau, Excel, Data Analysis, Communication",
            "Python, React, TypeScript, AWS, Communication",
        ]
        employers = [
            "Acme Analytics Labs",
            "Northstar Systems",
            "Vertex Cloud Co",
            "Summit Data Works",
            None,
        ]

        postings: list[JobPosting] = []
        for idx in range(target_count):
            disclosed = (idx % 4) != 3
            s_min = base_min + (idx * (5000 if currency in {"USD", "GBP"} else 120000)) if disclosed else None
            s_max = (s_min + (25000 if currency in {"USD", "GBP"} else 400000)) if s_min is not None else None
            city_part = location_label.split(",")[0].strip() if query.location else None
            emp_type = (
                "full_time"
                if query.full_time_only
                else "permanent"
                if query.permanent_only
                else ("full_time" if idx % 3 != 0 else "contract")
            )
            postings.append(
                JobPosting(
                    source=self.provider_name,
                    source_job_id=f"offline-{query.country}-{idx + 1}",
                    title=role_label,
                    company=employers[idx % len(employers)],
                    city=city_part if city_part and city_part.lower() != "remote" else None,
                    location=location_label,
                    employment_type=emp_type,
                    description=(
                        f"Offline mock vacancy #{idx + 1} team-{idx % 7} track-{idx // 7} for "
                        f"{role_label} in {location_label}: {skill_sets[idx % len(skill_sets)]}."
                    ),
                    salary_min=s_min,
                    salary_max=s_max,
                    salary_currency=currency if disclosed else None,
                    salary_period="annual" if disclosed else None,
                    salary_is_disclosed=disclosed,
                    posted_at=self._now - timedelta(days=(idx % 20) + 1),
                    job_url=f"https://example.invalid/offline/{query.country}/{idx + 1}",
                )
            )

        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=len(postings),
            pages_fetched=1,
            postings=postings,
        )
