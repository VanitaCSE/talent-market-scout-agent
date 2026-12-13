"""Configurable LLM provider adapter and LangChain tool-binding helpers."""

from collections.abc import Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import BaseTool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from app.config.settings import Settings, get_settings
from app.services.job_providers.base import JobProvider
from app.tools.jobs_search import build_search_jobs_tool


class LLMConfigError(Exception):
    """Raised when required LLM provider credentials or settings are unavailable."""


def build_chat_model(settings: Settings | None = None) -> BaseChatModel:
    """Construct a configured LangChain chat model without exposing API keys."""
    active_settings = settings or get_settings()

    if active_settings.llm_provider == "groq":
        if not active_settings.has_groq_credentials():
            raise LLMConfigError(
                "Groq API credentials are missing. Set GROQ_API_KEY in local .env "
                "or inject a mock chat model for offline testing."
            )
        assert active_settings.groq_api_key is not None
        return ChatOpenAI(
            model=active_settings.groq_model,
            api_key=active_settings.groq_api_key,
            base_url=active_settings.groq_base_url,
            temperature=active_settings.llm_temperature,
            timeout=active_settings.llm_timeout_seconds,
        )

    if active_settings.llm_provider in {"google", "gemini"}:
        google_key = active_settings.get_google_api_key()
        if google_key is None:
            raise LLMConfigError(
                "Gemini API credentials are missing. Set GOOGLE_API_KEY (or GEMINI_API_KEY) "
                "in local .env or inject a mock chat model for offline testing."
            )
        return ChatGoogleGenerativeAI(
            model=active_settings.google_model,
            google_api_key=google_key,
            temperature=active_settings.llm_temperature,
            timeout=active_settings.llm_timeout_seconds,
        )

    if active_settings.llm_provider == "openai":
        if not active_settings.has_openai_credentials():
            raise LLMConfigError(
                "OpenAI credentials are missing. Set OPENAI_API_KEY in local .env "
                "or inject a mock chat model for offline testing."
            )
        assert active_settings.openai_api_key is not None
        return ChatOpenAI(
            model=active_settings.llm_model,
            api_key=active_settings.openai_api_key,
            temperature=active_settings.llm_temperature,
            timeout=active_settings.llm_timeout_seconds,
        )

    raise LLMConfigError(f"Unsupported LLM provider: {active_settings.llm_provider}")


def create_scout_tools(provider: JobProvider | None = None) -> list[BaseTool]:
    """Create the list of LangChain tools available to the Talent Market Scout LLM."""
    return [build_search_jobs_tool(provider=provider)]


def bind_jobs_tools(
    model: Any,
    tools: Sequence[BaseTool],
    tool_choice: str | None = None,
) -> Any:
    """Bind LangChain job-search tools to a chat model via model.bind_tools(tools)."""
    tool_list = list(tools)
    if tool_choice is None:
        bound_model = model.bind_tools(tool_list)
        return bound_model

    try:
        bound_model = model.bind_tools(tool_list, tool_choice=tool_choice)
    except TypeError:
        bound_model = model.bind_tools(tool_list)
    return bound_model
