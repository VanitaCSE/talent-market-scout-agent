"""Tests for FastAPI endpoints, HITL resume, live quota guards, and Postgres checkpointer."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import types
from typing import Any

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
import pytest

from app.config.settings import Settings
from app.graph.checkpointer import CheckpointerConfigError, CheckpointerManager
from app.schemas.job import JobPosting
from app.schemas.output import TalentMarketBrief
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult
from app.web.app import create_app


def _make_offline_test_app(
    tmp_path: Path,
    *,
    allow_live: bool = False,
    public_live_max_results: int = 5,
    rate_limit_max: int = 10,
    provider: JobProvider | None = None,
    checkpointer: Any | None = None,
) -> TestClient:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    settings = Settings(
        _env_file=env_file,
        APP_ALLOW_LIVE=allow_live,
        PUBLIC_LIVE_MAX_RESULTS=public_live_max_results,
        LIVE_RATE_LIMIT_MAX_REQUESTS=rate_limit_max,
        LIVE_RATE_LIMIT_WINDOW_SECONDS=60,
        ADZUNA_APP_ID="secret-adzuna-id" if allow_live else None,
        ADZUNA_APP_KEY="secret-adzuna-key" if allow_live else None,
    )
    app = create_app(
        settings=settings,
        injected_provider=provider,
        injected_checkpointer=checkpointer,
    )
    return TestClient(app)


def test_health_home_and_invalid_request(tmp_path: Path) -> None:
    """Health endpoints, HTML UI, and 422 validation errors work cleanly without secrets."""
    with _make_offline_test_app(tmp_path) as client:
        assert client.get("/health").json() == {"status": "ok"}

        readiness = client.get("/api/health").json()
        assert readiness["status"] == "ready"
        assert readiness["checkpointer_backend"] == "memory"
        assert readiness["app_allow_live"] is False
        assert readiness["durable_persistence_configured"] is False

        home = client.get("/")
        assert home.status_code == 200
        assert "Talent Market Scout Agent" in home.text

        bad = client.post("/api/runs", json={"job_role": "   ", "days_back": 30})
        assert bad.status_code == 422


def test_web_offline_clear_hitl_resume_and_report_downloads(tmp_path: Path) -> None:
    """Offline clear run and ambiguous HITL pause/resume + JSON/MD downloads succeed."""
    shared_saver = MemorySaver()
    # 1. Clear run
    with _make_offline_test_app(tmp_path, checkpointer=shared_saver) as client:
        clear_res = client.post(
            "/api/runs",
            json={
                "job_role": "Data Analyst",
                "location": "Bengaluru, India",
                "country": "in",
                "work_mode": "hybrid",
                "mode": "offline",
            },
        )
        assert clear_res.status_code == 200
        body = clear_res.json()
        assert body["status"] == "completed"
        assert body["interrupted"] is False
        assert "Mock offline provider" in body["data_source_label"]
        assert body["talent_market_brief"]["hiring_outlook"]["rating"] in {
            "Favourable",
            "Competitive",
            "Hard to fill",
        }

        tid = body["thread_id"]
        dl_json = client.get(f"/api/runs/{tid}/report.json")
        dl_md = client.get(f"/api/runs/{tid}/report.md")
        assert dl_json.status_code == 200
        assert dl_md.status_code == 200
        parsed = TalentMarketBrief.model_validate_json(dl_json.text)
        assert parsed.metadata.is_synthetic_data is True
        assert "## Hiring Outlook" in dl_md.text

        # 2. Ambiguous run pauses at LangGraph interrupt()
        paused_res = client.post(
            "/api/runs",
            json={"job_role": "Engineer", "location": "Texas", "country": "us", "mode": "offline"},
        )
        assert paused_res.status_code == 200
        paused = paused_res.json()
        assert paused["status"] == "requires_clarification"
        assert paused["interrupted"] is True
        assert len(paused["clarification_questions"]) >= 1
        paused_tid = paused["thread_id"]

    # 3. Simulate server restart with same persistent checkpointer and resume SAME thread_id
    with _make_offline_test_app(tmp_path, checkpointer=shared_saver) as restarted_client:
        inspected = restarted_client.get(f"/api/runs/{paused_tid}")
        assert inspected.status_code == 200
        assert inspected.json()["status"] == "requires_clarification"

        resumed = restarted_client.post(
            f"/api/runs/{paused_tid}/resume",
            json={"answers": {"job_role": "Backend Software Engineer", "preferences": "senior, hybrid"}},
        )
        assert resumed.status_code == 200
        resumed_data = resumed.json()
        assert resumed_data["status"] == "completed"
        assert "Texas" in resumed_data["normalized_request"]["location"]
        assert resumed_data["has_json_report"] is True
        assert resumed_data["has_markdown_report"] is True

        # Resuming an already completed thread yields 409
        conflict = restarted_client.post(
            f"/api/runs/{paused_tid}/resume",
            json={"answers": {"job_role": "QA Engineer"}},
        )
        assert conflict.status_code == 409

        assert restarted_client.get("/api/runs/missing-thread").status_code == 404


def test_live_mode_blocked_by_default_and_rate_limited_and_capped(tmp_path: Path) -> None:
    """APP_ALLOW_LIVE defaults to False; live mode caps max_results and enforces rate limit."""
    with _make_offline_test_app(tmp_path, allow_live=False) as blocked_client:
        denied = blocked_client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru", "mode": "live"},
        )
        assert denied.status_code == 403
        assert "APP_ALLOW_LIVE=false" in denied.json()["detail"]

    seen_limits: list[int] = []

    class _SpyLiveProvider(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            seen_limits.append(query.results_per_page)
            now = datetime.now(timezone.utc)
            postings = [
                JobPosting(
                    source="adzuna",
                    source_job_id=f"live-{i}",
                    title="Data Analyst",
                    company=f"Live Firm {i}",
                    location=query.location or "Bengaluru",
                    description=f"Unique live ad #{i} Python SQL.",
                    posted_at=now - timedelta(days=1),
                    job_url=f"https://example.invalid/live/{i}",
                )
                for i in range(3)
            ]
            return JobSearchResult(
                provider="adzuna",
                query=query,
                total_results=3,
                pages_fetched=1,
                postings=postings,
            )

    with _make_offline_test_app(
        tmp_path,
        allow_live=True,
        public_live_max_results=4,
        rate_limit_max=1,
        provider=_SpyLiveProvider(),
    ) as live_client:
        ok = live_client.post(
            "/api/runs",
            json={
                "job_role": "Data Analyst",
                "location": "Bengaluru, India",
                "max_results": 40,
                "mode": "live",
            },
        )
        assert ok.status_code == 200
        assert seen_limits and seen_limits[0] <= 4
        # Secrets must never leak into API responses
        raw_text = ok.text
        assert "secret-adzuna-id" not in raw_text
        assert "secret-adzuna-key" not in raw_text

        # Second request exceeds sliding-window quota (max=1)
        limited = live_client.post(
            "/api/runs",
            json={"job_role": "Data Analyst", "location": "Bengaluru, India", "mode": "live"},
        )
        assert limited.status_code == 429


def test_postgres_checkpointer_selection_and_require_durable_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CheckpointerManager selects PostgresSaver when DATABASE_URL is set and refuses silent fallback."""
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")

    # 1. Missing DATABASE_URL when durable persistence required must raise CheckpointerConfigError
    strict_settings = Settings(
        _env_file=env_file,
        DATABASE_URL=None,
        REQUIRE_DURABLE_CHECKPOINTER=True,
    )
    with pytest.raises(CheckpointerConfigError):
        CheckpointerManager(strict_settings).startup()

    # 2. Fake psycopg_pool & langgraph.checkpoint.postgres verify DSN normalization, setup(), and close()
    events: list[tuple[str, Any]] = []

    class _FakePool:
        def __init__(self, conninfo: str, **_kwargs: Any) -> None:
            events.append(("pool_init", conninfo))

        def close(self) -> None:
            events.append(("pool_close", True))

    class _FakePostgresSaver:
        def __init__(self, conn: Any) -> None:
            self.conn = conn
            events.append(("saver_init", True))

        def setup(self) -> None:
            events.append(("saver_setup", True))

    fake_pool_mod = types.ModuleType("psycopg_pool")
    fake_pool_mod.ConnectionPool = _FakePool  # type: ignore[attr-defined]
    fake_pg_mod = types.ModuleType("langgraph.checkpoint.postgres")
    fake_pg_mod.PostgresSaver = _FakePostgresSaver  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "psycopg_pool", fake_pool_mod)
    monkeypatch.setitem(sys.modules, "langgraph.checkpoint.postgres", fake_pg_mod)

    pg_settings = Settings(
        _env_file=env_file,
        DATABASE_URL="postgres://user:pass@localhost:5432/scoutdb",
        REQUIRE_DURABLE_CHECKPOINTER=True,
    )
    manager = CheckpointerManager(pg_settings)
    saver = manager.startup()
    assert saver is not None
    assert manager.backend == "postgres"
    assert ("pool_init", "postgresql://user:pass@localhost:5432/scoutdb") in events
    assert ("saver_setup", True) in events
    manager.shutdown()
    assert ("pool_close", True) in events
