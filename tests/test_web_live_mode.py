"""Tests for live web mode gating, Groq tool-calling selection, and error honesty."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.config.settings import Settings
from app.schemas.job import JobPosting
from app.services.job_providers.base import (
    JobProvider,
    JobProviderAuthError,
    JobSearchQuery,
    JobSearchResult,
)
from app.web.app import create_app


def test_live_mode_rejects_missing_adzuna_or_groq_credentials(tmp_path: Path) -> None:
    """When APP_ALLOW_LIVE=true, missing Adzuna or missing Groq rejects with HTTP 503."""
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")

    # Missing Adzuna
    s_no_adzuna = Settings(
        _env_file=env_file,
        APP_ALLOW_LIVE=True,
        ADZUNA_APP_ID=None,
        ADZUNA_APP_KEY=None,
        GROQ_API_KEY="fake-groq-token",
    )
    with TestClient(create_app(settings=s_no_adzuna)) as c1:
        r1 = c1.post("/api/runs", json={"job_role": "Data Analyst", "location": "Bengaluru", "mode": "live"})
        assert r1.status_code == 503
        assert "Adzuna" in r1.json()["detail"]

    # Adzuna present, Groq missing
    s_no_groq = Settings(
        _env_file=env_file,
        APP_ALLOW_LIVE=True,
        ADZUNA_APP_ID="fake-adzuna-id",
        ADZUNA_APP_KEY="fake-adzuna-key",
        GROQ_API_KEY=None,
        LLM_PROVIDER="groq",
    )
    with TestClient(create_app(settings=s_no_groq)) as c2:
        r2 = c2.post("/api/runs", json={"job_role": "Data Analyst", "location": "Bengaluru", "mode": "live"})
        assert r2.status_code == 503
        assert "Groq" in r2.json()["detail"]


def test_live_mode_uses_tool_calling_and_surfaces_real_source_without_synthetic_fallback(
    tmp_path: Path,
) -> None:
    """Live web mode runs llm_tool_calling through Groq + search_jobs and marks real Adzuna data."""
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    settings = Settings(
        _env_file=env_file,
        APP_ALLOW_LIVE=True,
        PUBLIC_LIVE_MAX_RESULTS=5,
        ADZUNA_APP_ID="secret-adzuna-id",
        ADZUNA_APP_KEY="secret-adzuna-key",
        GROQ_API_KEY="secret-groq-key",
        LLM_PROVIDER="groq",
    )

    class _MockAdzuna(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            now = datetime.now(timezone.utc)
            items = [
                JobPosting(
                    source="adzuna",
                    source_job_id=f"adz-{i}",
                    title="Data Analyst",
                    company=f"Verified Co {i}",
                    location="Bengaluru, India",
                    description="Requires Python, SQL, Tableau.",
                    salary_min=1100000,
                    salary_max=1500000,
                    salary_currency="INR",
                    salary_period="annual",
                    salary_is_disclosed=True,
                    posted_at=now - timedelta(days=1),
                    job_url=f"https://example.invalid/adz/{i}",
                )
                for i in range(4)
            ]
            return JobSearchResult(provider="adzuna", query=query, total_results=4, pages_fetched=1, postings=items)

    class _MockGroqModel:
        def __init__(self) -> None:
            self.round = 0

        def bind_tools(self, _tools: list[Any], **_kwargs: Any) -> "_MockGroqModel":
            return self

        def invoke(self, _messages: Any) -> AIMessage:
            if self.round == 0:
                self.round += 1
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_live_web_1",
                            "name": "search_jobs",
                            "args": {
                                "job_role": "Data Analyst",
                                "location": "Bengaluru, India",
                                "country": "in",
                                "days_back": 30,
                                "page": 1,
                                "results_per_page": 5,
                            },
                        }
                    ],
                )
            return AIMessage(content="Retrieved 4 Data Analyst postings from Adzuna.")

    app = create_app(
        settings=settings,
        injected_provider=_MockAdzuna(),
        injected_chat_model=_MockGroqModel(),
    )
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru, India", "mode": "live"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "completed"
        assert body["mode"] == "live"
        assert body["provider_mode"] == "llm_tool_calling"
        assert body["actual_provider"] == "adzuna"
        assert body["is_synthetic_data"] is False
        assert "Real Adzuna API data" in body["data_source_label"]
        assert body["talent_market_brief"]["metadata"]["is_synthetic_data"] is False
        assert "secret-adzuna-id" not in res.text
        assert "secret-groq-key" not in res.text


def test_live_mode_failure_reports_failed_without_synthetic_data(tmp_path: Path) -> None:
    """Live provider auth/quota failures return failed status cleanly without faking postings."""
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    settings = Settings(
        _env_file=env_file,
        APP_ALLOW_LIVE=True,
        ADZUNA_APP_ID="secret-adzuna-id",
        ADZUNA_APP_KEY="secret-adzuna-key",
        GROQ_API_KEY="secret-groq-key",
    )

    class _FailingAdzuna(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            raise JobProviderAuthError("Adzuna authentication failed with HTTP 401.")

    app = create_app(settings=settings, injected_provider=_FailingAdzuna())
    with TestClient(app) as client:
        res = client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru, India", "mode": "live"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "failed"
        assert body["retrieved_count"] == 0
        assert body["is_synthetic_data"] is False
        assert "401" in (body["error_message"] or "")
        assert "mock" not in body["actual_provider"].lower()
