"""Mocked unit tests for Gemini & OpenAI LLM configuration and model.bind_tools()."""

from typing import Any

from langchain_core.messages import AIMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
import pytest

from app.config.settings import Settings
from app.services.llm.client import (
    LLMConfigError,
    bind_jobs_tools,
    build_chat_model,
    create_scout_tools,
)


class _RecordingMockModel:
    """Minimal chat model verifying bind_tools() invocation and returned bound object."""

    def __init__(self) -> None:
        self.bound_tools_received: list[Any] = []
        self.tool_choice_received: Any = None
        self.invoke_calls: int = 0

    def bind_tools(self, tools: list[Any], **kwargs: Any) -> "_RecordingBoundModel":
        self.bound_tools_received = list(tools)
        self.tool_choice_received = kwargs.get("tool_choice")
        return _RecordingBoundModel(self)


class _RecordingBoundModel:
    def __init__(self, parent: _RecordingMockModel) -> None:
        self._parent = parent

    def invoke(self, _messages: list[Any]) -> AIMessage:
        self._parent.invoke_calls += 1
        return AIMessage(content="ok")


def test_bind_jobs_tools_calls_model_bind_tools() -> None:
    """[MOCKED] bind_jobs_tools() invokes model.bind_tools(tools) and returns usable bound model."""
    mock_model = _RecordingMockModel()
    tools = create_scout_tools()

    bound = bind_jobs_tools(mock_model, tools, tool_choice="search_jobs")
    assert len(mock_model.bound_tools_received) == 1
    assert mock_model.bound_tools_received[0].name == "search_jobs"
    assert mock_model.tool_choice_received == "search_jobs"

    reply = bound.invoke([])
    assert isinstance(reply, AIMessage)
    assert mock_model.invoke_calls == 1


def test_groq_is_default_provider_and_constructs_with_groq_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[MOCKED] Groq defaults cleanly with base URL, openai/gpt-oss-120b, and SecretStr."""
    for var in ("LLM_PROVIDER", "GROQ_API_KEY", "GROQ_MODEL", "GROQ_BASE_URL"):
        monkeypatch.delenv(var, raising=False)

    settings_groq = Settings(
        _env_file=None,
        GROQ_API_KEY="gsk_fake_groq_secret_123",
    )
    assert settings_groq.llm_provider == "groq"
    assert settings_groq.groq_model == "openai/gpt-oss-120b"
    assert settings_groq.groq_base_url == "https://api.groq.com/openai/v1"
    assert settings_groq.has_groq_credentials() is True
    assert settings_groq.has_llm_credentials() is True
    assert "gsk_fake_groq_secret_123" not in repr(settings_groq)

    groq_model = build_chat_model(settings_groq)
    assert isinstance(groq_model, ChatOpenAI)
    assert groq_model.model_name == "openai/gpt-oss-120b"
    assert groq_model.openai_api_base == "https://api.groq.com/openai/v1"

    bound = bind_jobs_tools(groq_model, create_scout_tools(), tool_choice="search_jobs")
    assert bound is not None


def test_missing_groq_credentials_raises_clear_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing GROQ_API_KEY raises LLMConfigError safely when LLM_PROVIDER=groq."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    settings = Settings(_env_file=None, LLM_PROVIDER="groq", GROQ_API_KEY=None)
    assert settings.has_groq_credentials() is False
    assert settings.has_llm_credentials() is False

    with pytest.raises(LLMConfigError) as exc_info:
        build_chat_model(settings)
    assert "GROQ_API_KEY" in str(exc_info.value)


def test_optional_gemini_provider_constructs_with_google_or_gemini_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[MOCKED] Gemini remains supported and supports GOOGLE_API_KEY and GEMINI_API_KEY alias."""
    for var in ("LLM_PROVIDER", "GOOGLE_API_KEY", "GEMINI_API_KEY", "GOOGLE_MODEL"):
        monkeypatch.delenv(var, raising=False)

    settings_google = Settings(
        _env_file=None,
        LLM_PROVIDER="google",
        GOOGLE_API_KEY="fake-google-secret-123",
        GOOGLE_MODEL="gemini-2.5-flash",
    )
    assert settings_google.llm_provider == "google"
    assert settings_google.has_google_credentials() is True
    assert settings_google.has_llm_credentials() is True
    assert "fake-google-secret-123" not in repr(settings_google)

    gemini_model = build_chat_model(settings_google)
    assert isinstance(gemini_model, ChatGoogleGenerativeAI)
    assert gemini_model.model == "gemini-2.5-flash"

    # Alias GEMINI_API_KEY works when GOOGLE_API_KEY is absent
    settings_alias = Settings(
        _env_file=None,
        LLM_PROVIDER="gemini",
        GEMINI_API_KEY="fake-gemini-alias-456",
    )
    assert settings_alias.has_google_credentials() is True
    assert "fake-gemini-alias-456" not in repr(settings_alias)
    alias_model = build_chat_model(settings_alias)
    assert isinstance(alias_model, ChatGoogleGenerativeAI)

    # Verify real ChatGoogleGenerativeAI exposes bind_tools() and binds search_jobs offline
    bound = bind_jobs_tools(gemini_model, create_scout_tools(), tool_choice="search_jobs")
    assert bound is not None


def test_missing_gemini_credentials_raises_clear_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing GOOGLE_API_KEY and GEMINI_API_KEY raises LLMConfigError safely."""
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    settings = Settings(_env_file=None, LLM_PROVIDER="google")
    assert settings.has_google_credentials() is False
    assert settings.has_llm_credentials() is False

    with pytest.raises(LLMConfigError) as exc_info:
        build_chat_model(settings)
    assert "GOOGLE_API_KEY" in str(exc_info.value)


def test_missing_openai_credentials_raises_clear_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing OPENAI_API_KEY raises LLMConfigError when LLM_PROVIDER=openai."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = Settings(_env_file=None, LLM_PROVIDER="openai", OPENAI_API_KEY=None)
    assert settings.has_openai_credentials() is False
    assert settings.has_llm_credentials() is False

    with pytest.raises(LLMConfigError) as exc_info:
        build_chat_model(settings)
    assert "OPENAI_API_KEY" in str(exc_info.value)


def test_optional_openai_provider_still_constructs_when_selected() -> None:
    """[MOCKED] OpenAI remains supported as an optional provider without network calls."""
    settings = Settings(
        _env_file=None,
        LLM_PROVIDER="openai",
        OPENAI_API_KEY="sk-local-test-only",
        LLM_MODEL="gpt-4o-mini",
    )
    model = build_chat_model(settings)
    assert isinstance(model, ChatOpenAI)
    assert "sk-local-test-only" not in repr(settings)
