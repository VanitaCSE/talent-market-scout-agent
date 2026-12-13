"""Tests for clear/ambiguous CLI samples, terminal HITL resume, location lock, and error exits."""

from pathlib import Path
from typing import Any

import pytest

from app.cli.main import (
    EXIT_HITL_INTERRUPTED,
    EXIT_INVALID_INPUT_OR_CONFIG,
    EXIT_LIVE_API_ERROR,
    EXIT_OK,
    main,
)
from app.services.job_providers.base import (
    JobProvider,
    JobProviderAuthError,
    JobSearchQuery,
    JobSearchResult,
)


def test_clear_data_analyst_sample_skips_hitl_and_exports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Scenario 1 (clear_data_analyst) completes offline with zero clarification prompts."""
    out_dir = tmp_path / "clear_sample"
    code = main(
        [
            "sample",
            "--name",
            "clear_data_analyst",
            "--output-dir",
            str(out_dir),
            "--export-format",
            "both",
        ]
    )
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "Clarification Required: False" in out
    assert len(list(out_dir.glob("*.json"))) == 1
    assert len(list(out_dir.glob("*.md"))) == 1


def test_ambiguous_engineer_texas_sample_prompts_resumes_and_preserves_texas(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Scenario 2 pauses via interrupt(), collects terminal input, and preserves Texas."""
    prompts_seen: list[str] = []
    responses = iter(["Backend Software Engineer", "senior, hybrid"])

    def _fake_input(prompt: str) -> str:
        prompts_seen.append(prompt)
        return next(responses)

    out_dir = tmp_path / "hitl_sample"
    code = main(
        [
            "sample",
            "--name",
            "ambiguous_engineer_texas",
            "--output-dir",
            str(out_dir),
        ],
        input_fn=_fake_input,
    )
    assert code == EXIT_OK
    assert len(prompts_seen) >= 1
    out = capsys.readouterr().out
    assert "Human-in-the-Loop Clarification Required" in out
    assert "Preserved Location: Texas" in out
    assert "Clarification Required: True" in out
    assert "Requested Location:     Texas" in out
    md_text = next(out_dir.glob("*.md")).read_text(encoding="utf-8")
    assert "Texas" in md_text


def test_cli_hitl_eof_exits_cleanly_with_exit_4(tmp_path: Path) -> None:
    """EOF during terminal HITL clarification exits cleanly with EXIT_HITL_INTERRUPTED."""
    def _eof_input(_prompt: str) -> str:
        raise EOFError()

    code = main(
        [
            "sample",
            "--name",
            "ambiguous_engineer_texas",
            "--output-dir",
            str(tmp_path / "eof_out"),
        ],
        input_fn=_eof_input,
    )
    assert code == EXIT_HITL_INTERRUPTED


def test_cli_samples_suite_runs_both_offline_scenarios(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`samples` executes both clear_data_analyst and ambiguous_engineer_texas offline."""
    out_dir = tmp_path / "suite"
    code = main(["samples", "--output-dir", str(out_dir)])
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "VERIFY [clear_data_analyst]: PASS" in out
    assert "VERIFY [ambiguous_engineer_texas]: PASS" in out
    assert len(list(out_dir.glob("*.json"))) == 2
    assert len(list(out_dir.glob("*.md"))) == 2


def test_live_provider_auth_error_returns_exit_3(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Adzuna authentication/quota failures in live mode return EXIT_LIVE_API_ERROR without secrets."""
    class _FailingLiveProvider(JobProvider):
        @property
        def provider_name(self) -> str:
            return "adzuna"

        async def search(self, query: JobSearchQuery) -> JobSearchResult:
            raise JobProviderAuthError("HTTP 401 unauthorized (redacted credentials)")

    env_file = tmp_path / ".env"
    env_file.write_text("ADZUNA_APP_ID=x\nADZUNA_APP_KEY=y\n", encoding="utf-8")

    code = main(
        [
            "run",
            "--role",
            "Data Analyst",
            "--location",
            "Bengaluru",
            "--mode",
            "live",
            "--output-dir",
            str(tmp_path / "fail_live"),
        ],
        provider=_FailingLiveProvider(),
        env_path=env_file,
    )
    assert code == EXIT_LIVE_API_ERROR
    err = capsys.readouterr().err
    assert "Live job retrieval failed" in err


def test_live_llm_tool_calling_missing_groq_key_exits_2(tmp_path: Path) -> None:
    """Live llm_tool_calling with missing GROQ_API_KEY fails configuration validation (exit 2)."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "ADZUNA_APP_ID=x\nADZUNA_APP_KEY=y\nLLM_PROVIDER=groq\n",
        encoding="utf-8",
    )
    code = main(
        [
            "run",
            "--role",
            "Data Analyst",
            "--location",
            "Bengaluru",
            "--mode",
            "live",
            "--provider-mode",
            "llm_tool_calling",
            "--output-dir",
            str(tmp_path / "no_groq"),
        ],
        env_path=env_file,
    )
    assert code == EXIT_INVALID_INPUT_OR_CONFIG
