"""Tests for CLI help, check, argument validation, offline/live opt-in, and safe export."""

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import pytest

from app.analytics.engine import MarketAnalyticsEngine
from app.briefing.generator import TalentMarketBriefGenerator
from app.cli.exporter import ReportExportError, export_brief_reports
from app.cli.main import (
    EXIT_EXPORT_ERROR,
    EXIT_INVALID_INPUT_OR_CONFIG,
    EXIT_OK,
    _classify_data_source,
    main,
)
from app.schemas.job import JobPosting
from app.schemas.output import TalentMarketBrief
from app.services.job_providers.base import JobProvider, JobSearchQuery, JobSearchResult


def test_cli_help_prints_examples_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    """--help displays commands and PowerShell usage examples cleanly."""
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0
    out = capsys.readouterr().out
    assert "check" in out
    assert "run" in out
    assert "sample" in out
    assert "samples" in out


def test_cli_check_reports_booleans_without_leaking_secrets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """check displays boolean credential availability only and never prints secret tokens."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "ADZUNA_APP_ID=secret-app-id\n"
        "ADZUNA_APP_KEY=secret-app-key\n"
        "GROQ_API_KEY=gsk_super_secret_token_value\n",
        encoding="utf-8",
    )
    code = main(["check"], env_path=env_file)
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "Adzuna credentials set:     True" in out
    assert "Groq credentials set:       True" in out
    assert "secret-app-id" not in out
    assert "secret-app-key" not in out
    assert "gsk_super_secret_token_value" not in out


def test_cli_valid_offline_run_exports_both_formats_with_mock_label(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Valid offline run writes JSON & Markdown inside nested output_dir cleanly."""
    out_dir = tmp_path / "nested" / "reports"
    code = main(
        [
            "run",
            "--role",
            "Data Analyst",
            "--location",
            "Bengaluru",
            "--country",
            "in",
            "--work-mode",
            "hybrid",
            "--days-back",
            "30",
            "--max-results",
            "10",
            "--output-dir",
            str(out_dir),
            "--export-format",
            "both",
        ]
    )
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "OFFLINE (deterministic mock provider" in out
    assert "Mock offline provider data" in out

    json_files = list(out_dir.glob("*.json"))
    md_files = list(out_dir.glob("*.md"))
    assert len(json_files) == 1
    assert len(md_files) == 1

    brief = TalentMarketBrief.model_validate(json.loads(json_files[0].read_text(encoding="utf-8")))
    assert brief.metadata.is_synthetic_data is True
    assert brief.metadata.data_source == "mock_offline_provider"
    assert "## 1. Executive Summary" in md_files[0].read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "bad_argv",
    [
        ["run", "--role", "   "],
        ["run", "--role", "Data Analyst", "--days-back", "0"],
        ["run", "--role", "Data Analyst", "--max-results", "99"],
        ["run", "--role", "Data Analyst", "--country", "india"],
        ["run", "--role", "Data Analyst", "--mode", "offline", "--provider-mode", "llm_tool_calling"],
        ["sample", "--name", "nonexistent_scenario"],
    ],
)
def test_cli_invalid_arguments_return_exit_2(bad_argv: list[str]) -> None:
    """Invalid arguments or offline+llm_tool_calling without mock fail fast with exit code 2."""
    code = main(bad_argv)
    assert code == EXIT_INVALID_INPUT_OR_CONFIG


def test_exporter_protects_existing_files_creates_dirs_and_handles_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exporter never overwrites existing files, supports JSON/MD/both, and raises on OSError."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    analytics = MarketAnalyticsEngine().analyze([], reference_now=now)
    brief = TalentMarketBriefGenerator().generate(
        analytics=analytics,
        normalized_request={"job_role": "Data Analyst", "location": "Bengaluru, India"},
        data_source="mock_offline_provider",
        is_synthetic_data=True,
    )

    export_dir = tmp_path / "dir_a" / "sub"
    res1 = export_brief_reports(brief, export_dir, run_id="sameid", export_format="json", timestamp=now)
    res2 = export_brief_reports(brief, export_dir, run_id="sameid", export_format="json", timestamp=now)
    res_md = export_brief_reports(brief, export_dir, run_id="sameid", export_format="markdown", timestamp=now)

    assert res1.json_path is not None and res1.markdown_path is None
    assert res2.json_path is not None and res1.json_path != res2.json_path
    assert "_v2.json" in res2.json_path.name
    assert res_md.markdown_path is not None and res_md.json_path is None

    def _deny_mkdir(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("Simulated read-only directory")

    monkeypatch.setattr(Path, "mkdir", _deny_mkdir)
    with pytest.raises(ReportExportError):
        export_brief_reports(brief, tmp_path / "blocked", run_id="x")


def test_cli_export_permission_error_preserves_summary_and_returns_exit_5(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Permission errors return EXIT_EXPORT_ERROR while still printing execution summary."""
    def _deny_mkdir(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("Simulated write block")

    monkeypatch.setattr(Path, "mkdir", _deny_mkdir)
    code = main(
        [
            "run",
            "--role",
            "Data Analyst",
            "--location",
            "Bengaluru",
            "--output-dir",
            str(tmp_path / "blocked"),
        ]
    )
    assert code == EXIT_EXPORT_ERROR
    captured = capsys.readouterr()
    assert "In-memory brief was preserved" in captured.err
    assert "=== Execution Summary ===" in captured.out


def test_source_labels_distinguish_real_adzuna_and_mock() -> None:
    """Real Adzuna briefs are clearly distinguished from mock offline and synthetic fixtures."""
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    posting = JobPosting(
        source="adzuna",
        source_job_id="a1",
        title="Data Analyst",
        location="Bengaluru, India",
        posted_at=now,
        job_url="https://example.invalid/a1",
    )
    analytics = MarketAnalyticsEngine().analyze([posting], reference_now=now)
    live_brief = TalentMarketBriefGenerator().generate(
        analytics=analytics,
        data_source="adzuna",
        is_synthetic_data=False,
    )
    mock_brief = TalentMarketBriefGenerator().generate(
        analytics=analytics,
        data_source="mock_offline_provider",
        is_synthetic_data=True,
    )
    assert "Real Adzuna API data" in _classify_data_source(live_brief, "live")
    assert "Mock offline provider data" in _classify_data_source(mock_brief, "offline")


class _LiveInjectedProvider(JobProvider):
    @property
    def provider_name(self) -> str:
        return "adzuna"

    async def search(self, query: JobSearchQuery) -> JobSearchResult:
        now = datetime.now(timezone.utc)
        p = JobPosting(
            source="adzuna",
            source_job_id="live-1",
            title=query.query,
            company="Verified Tech",
            location=query.location or "Bengaluru, India",
            description="SQL Python Data Analysis",
            salary_min=1000000,
            salary_max=1500000,
            salary_currency="INR",
            salary_period="annual",
            salary_is_disclosed=True,
            posted_at=now,
            job_url="https://example.invalid/live-1",
        )
        return JobSearchResult(
            provider=self.provider_name,
            query=query,
            total_results=1,
            pages_fetched=1,
            postings=[p],
        )


def test_live_mode_requires_explicit_credentials_unless_injected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Live mode without .env Adzuna creds exits 2 instead of silently faking offline data."""
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    code_missing = main(
        ["run", "--role", "Data Analyst", "--location", "Bengaluru", "--mode", "live"],
        env_path=empty_env,
    )
    assert code_missing == EXIT_INVALID_INPUT_OR_CONFIG

    # With injected live provider and broken narrative model, deterministic fallback succeeds
    class _BrokenGroq:
        def with_structured_output(self, _schema: Any) -> "_BrokenGroq":
            return self

        def invoke(self, _messages: Any) -> Any:
            raise RuntimeError("Groq quota exhausted")

    code_ok = main(
        [
            "run",
            "--role",
            "Data Analyst",
            "--location",
            "Bengaluru",
            "--mode",
            "live",
            "--use-llm-narrative",
            "--min-postings",
            "1",
            "--output-dir",
            str(tmp_path / "live_out"),
        ],
        provider=_LiveInjectedProvider(),
        narrative_model=_BrokenGroq(),
        env_path=empty_env,
    )
    assert code_ok == EXIT_OK
    out = capsys.readouterr().out
    assert "Real Adzuna API data" in out
    assert "Narrative Mode:         deterministic_fallback" in out
