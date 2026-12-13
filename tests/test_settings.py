"""Tests for application configuration loading and secret handling."""

from pathlib import Path

from pydantic import ValidationError
import pytest

from app.config.settings import Settings, load_settings


def test_settings_defaults_without_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing credentials should load safely with has_adzuna_credentials() == False."""
    for var in (
        "ADZUNA_APP_ID",
        "ADZUNA_APP_KEY",
        "ADZUNA_COUNTRY",
        "ADZUNA_RESULTS_PER_PAGE",
        "ADZUNA_MAX_PAGES",
        "ADZUNA_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(var, raising=False)

    missing_env = tmp_path / "nonexistent.env"
    settings = load_settings(env_file=missing_env)

    assert settings.adzuna_country == "in"
    assert settings.adzuna_results_per_page == 50
    assert settings.adzuna_max_pages == 5
    assert settings.adzuna_timeout_seconds == 20.0
    assert settings.has_adzuna_credentials() is False


def test_settings_load_from_env_file_and_mask_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Settings should load from .env and never expose secrets in repr/str."""
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "ADZUNA_APP_ID=my_secret_id_123\n"
        "ADZUNA_APP_KEY=my_secret_key_456\n"
        "ADZUNA_COUNTRY=GB\n"
        "ADZUNA_RESULTS_PER_PAGE=25\n"
        "ADZUNA_MAX_PAGES=3\n"
        "ADZUNA_TIMEOUT_SECONDS=15\n",
        encoding="utf-8",
    )

    settings = load_settings(env_file=env_file)

    assert settings.has_adzuna_credentials() is True
    assert settings.adzuna_country == "gb"
    assert settings.adzuna_results_per_page == 25
    assert settings.adzuna_max_pages == 3
    assert settings.adzuna_timeout_seconds == 15.0
    assert "my_secret_id_123" not in repr(settings)
    assert "my_secret_key_456" not in repr(settings)
    assert "my_secret_id_123" not in str(settings)
    assert "my_secret_key_456" not in str(settings)


def test_blank_credentials_treated_as_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whitespace-only credential env vars must not pass credential checks."""
    monkeypatch.setenv("ADZUNA_APP_ID", "   ")
    monkeypatch.setenv("ADZUNA_APP_KEY", "")

    settings = Settings(_env_file=None)
    assert settings.has_adzuna_credentials() is False


def test_invalid_settings_rejected() -> None:
    """Invalid country code or page limits must fail Pydantic validation."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ADZUNA_COUNTRY="india")

    with pytest.raises(ValidationError):
        Settings(_env_file=None, ADZUNA_RESULTS_PER_PAGE=100)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, ADZUNA_TIMEOUT_SECONDS=0)
