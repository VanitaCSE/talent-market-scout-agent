"""Bounded LangChain tool-call execution loop for job-search tool invocation."""

import json
from typing import Any, Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field, ValidationError

from app.config.settings import Settings, get_settings
from app.services.job_providers.adzuna import redact_sensitive_text
from app.services.job_providers.base import JobProvider
from app.services.llm.client import (
    LLMConfigError,
    bind_jobs_tools,
    build_chat_model,
    create_scout_tools,
)

SYSTEM_INSTRUCTION = (
    "You are a talent-market research assistant. When searching for job postings, "
    "call the `search_jobs` tool using the exact role, location, country, seniority, "
    "work_mode, employment_type, and days_back constraints supplied in the request. "
    "Never invent job postings, salaries, URLs, or relax explicit city/seniority constraints."
)


class ToolCallExecutionResult(BaseModel):
    """Structured output returned by JobSearchToolExecutor."""

    status: Literal["completed", "max_rounds_reached", "model_error", "config_error"]
    final_text: str = ""
    rounds_executed: int = 0
    tool_calls_executed: list[dict[str, Any]] = Field(default_factory=list)
    postings: list[dict[str, Any]] = Field(default_factory=list)
    total_results_reported: int | None = None
    pages_fetched: int = 0
    retrieval_outcome: Literal["ok", "provider_zero_results", "provider_error", "no_tool_call"] = "ok"
    empty_result_notes: list[str] = Field(default_factory=list)
    last_query: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    messages_count: int = 0


class JobSearchToolExecutor:
    """Executes model -> bind_tools -> ToolMessage -> model loop with strict bounds."""

    def __init__(
        self,
        model: Any | None = None,
        provider: JobProvider | None = None,
        tools: list[BaseTool] | None = None,
        settings: Settings | None = None,
        max_rounds: int | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._model = model
        self._provider = provider
        self._tools = tools if tools is not None else create_scout_tools(provider=provider)
        self._tool_map: dict[str, BaseTool] = {t.name: t for t in self._tools}
        self._max_rounds = (
            max_rounds if max_rounds is not None else self._settings.llm_max_tool_rounds
        )

    def run(
        self,
        user_prompt: str,
        search_context: dict[str, Any] | None = None,
        force_first_tool_call: bool = False,
        max_postings: int | None = None,
        max_results_per_page: int | None = None,
        max_pages_limit: int | None = None,
    ) -> ToolCallExecutionResult:
        """Execute a bounded tool-calling conversation for a hiring-market search."""
        try:
            active_model = self._model if self._model is not None else build_chat_model(self._settings)
        except LLMConfigError as exc:
            return ToolCallExecutionResult(
                status="config_error",
                errors=[str(exc)],
            )

        bound_model = bind_jobs_tools(active_model, self._tools)
        first_round_bound_model = (
            bind_jobs_tools(
                active_model,
                self._tools,
                tool_choice=self._tools[0].name if len(self._tools) == 1 else "required",
            )
            if force_first_tool_call and self._tools
            else bound_model
        )

        prompt_parts = [user_prompt.strip()]
        if search_context:
            prompt_parts.append(
                "Structured search constraints (do not broaden or override):\n"
                + json.dumps(search_context, default=str)
            )

        messages: list[BaseMessage] = [
            SystemMessage(content=SYSTEM_INSTRUCTION),
            HumanMessage(content="\n\n".join(prompt_parts)),
        ]

        collected_postings: list[dict[str, Any]] = []
        total_reported: int | None = None
        pages_fetched_total = 0
        empty_result_notes: list[str] = []
        last_query: dict[str, Any] | None = None
        executed_calls: list[dict[str, Any]] = []
        warnings: list[str] = []
        errors: list[str] = []

        for round_idx in range(1, self._max_rounds + 1):
            round_model = first_round_bound_model if round_idx == 1 else bound_model
            try:
                ai_response = round_model.invoke(messages)
            except Exception as exc:
                safe_err = redact_sensitive_text(str(exc))
                errors.append(f"LLM invocation failed in round {round_idx}: {safe_err}")
                return ToolCallExecutionResult(
                    status="model_error",
                    rounds_executed=round_idx,
                    tool_calls_executed=executed_calls,
                    postings=collected_postings,
                    total_results_reported=total_reported,
                    pages_fetched=pages_fetched_total,
                    retrieval_outcome="provider_error",
                    empty_result_notes=empty_result_notes,
                    last_query=last_query,
                    warnings=warnings,
                    errors=errors,
                    messages_count=len(messages),
                )

            if not isinstance(ai_response, AIMessage):
                ai_response = AIMessage(content=str(getattr(ai_response, "content", ai_response)))
            messages.append(ai_response)

            tool_calls = list(getattr(ai_response, "tool_calls", None) or [])
            if not tool_calls:
                if not executed_calls:
                    errors.append(
                        "LLM completed without invoking the search_jobs tool; no provider query was executed."
                    )
                    outcome: Literal["ok", "provider_zero_results", "provider_error", "no_tool_call"] = "no_tool_call"
                elif collected_postings:
                    outcome = "ok"
                elif errors:
                    outcome = "provider_error"
                else:
                    outcome = "provider_zero_results"
                return ToolCallExecutionResult(
                    status="completed",
                    final_text=str(ai_response.content or ""),
                    rounds_executed=round_idx,
                    tool_calls_executed=executed_calls,
                    postings=collected_postings,
                    total_results_reported=total_reported,
                    pages_fetched=pages_fetched_total,
                    retrieval_outcome=outcome,
                    empty_result_notes=empty_result_notes,
                    last_query=last_query,
                    warnings=warnings,
                    errors=errors,
                    messages_count=len(messages),
                )

            for call_idx, raw_call in enumerate(tool_calls):
                call_name = str(raw_call.get("name") or "")
                call_id = str(raw_call.get("id") or f"call_{round_idx}_{call_idx}")
                raw_args = raw_call.get("args")

                if call_name not in self._tool_map:
                    err_msg = f"Unknown tool requested: '{call_name}'."
                    errors.append(err_msg)
                    executed_calls.append(
                        {"name": call_name, "args": raw_args, "status": "unknown_tool"}
                    )
                    messages.append(
                        ToolMessage(
                            content=json.dumps({"status": "error", "message": err_msg}),
                            tool_call_id=call_id,
                            name=call_name or "unknown",
                        )
                    )
                    continue

                if not isinstance(raw_args, dict):
                    err_msg = f"Malformed tool arguments for '{call_name}': expected JSON object."
                    errors.append(err_msg)
                    executed_calls.append(
                        {"name": call_name, "args": raw_args, "status": "invalid_args"}
                    )
                    messages.append(
                        ToolMessage(
                            content=json.dumps({"status": "error", "message": err_msg}),
                            tool_call_id=call_id,
                            name=call_name,
                        )
                    )
                    continue

                selected_tool = self._tool_map[call_name]
                effective_args = dict(raw_args)
                if call_name == "search_jobs":
                    if max_results_per_page is not None:
                        requested_rpp = effective_args.get("results_per_page")
                        if isinstance(requested_rpp, int) and not isinstance(requested_rpp, bool):
                            effective_args["results_per_page"] = max(1, min(requested_rpp, max_results_per_page))
                        else:
                            effective_args["results_per_page"] = max(1, max_results_per_page)
                    if max_pages_limit is not None:
                        requested_pages = effective_args.get("max_pages")
                        if isinstance(requested_pages, int) and not isinstance(requested_pages, bool):
                            effective_args["max_pages"] = max(1, min(requested_pages, max_pages_limit))
                        else:
                            effective_args["max_pages"] = max(1, max_pages_limit)
                    if max_postings is not None:
                        remaining_here = max(1, max_postings - len(collected_postings))
                        cur_rpp = effective_args.get("results_per_page")
                        if isinstance(cur_rpp, int) and cur_rpp > remaining_here:
                            effective_args["results_per_page"] = remaining_here
                try:
                    tool_output = selected_tool.invoke(effective_args)
                except (ValidationError, ValueError, TypeError) as exc:
                    safe_err = redact_sensitive_text(str(exc))
                    err_msg = f"Tool argument validation failed for '{call_name}': {safe_err}"
                    errors.append(err_msg)
                    executed_calls.append(
                        {"name": call_name, "args": raw_args, "status": "validation_error"}
                    )
                    messages.append(
                        ToolMessage(
                            content=json.dumps({"status": "error", "message": err_msg}),
                            tool_call_id=call_id,
                            name=call_name,
                        )
                    )
                    continue

                if isinstance(tool_output, str):
                    try:
                        parsed_str = json.loads(tool_output)
                        if isinstance(parsed_str, dict):
                            tool_output = parsed_str
                    except json.JSONDecodeError:
                        pass

                if isinstance(tool_output, dict):
                    tool_status = str(tool_output.get("status") or "ok")
                    query_obj = tool_output.get("query")
                    if isinstance(query_obj, dict):
                        last_query = query_obj
                    raw_pages = tool_output.get("pages_fetched")
                    if isinstance(raw_pages, int) and not isinstance(raw_pages, bool) and raw_pages >= 0:
                        pages_fetched_total += raw_pages
                    elif tool_status in {"ok", "empty"}:
                        pages_fetched_total += 1
                    postings = tool_output.get("postings")
                    if isinstance(postings, list):
                        for p in postings:
                            if max_postings is not None and len(collected_postings) >= max_postings:
                                break
                            collected_postings.append(p)
                    raw_total = tool_output.get("total_results")
                    if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total >= 0:
                        total_reported = (
                            max(total_reported, raw_total)
                            if total_reported is not None
                            else raw_total
                        )
                    for warn in tool_output.get("warnings") or []:
                        warnings.append(str(warn))
                    if tool_status == "error":
                        errors.append(str(tool_output.get("message") or "Tool returned error."))
                    elif tool_status == "empty":
                        msg = str(
                            tool_output.get("message")
                            or "Provider returned HTTP 200 with 0 matching postings."
                        )
                        empty_result_notes.append(msg)
                    serialized = json.dumps(tool_output, default=str)
                else:
                    tool_status = "error"
                    err_msg = f"Unexpected non-object output from '{call_name}' tool."
                    errors.append(err_msg)
                    serialized = json.dumps({"status": "error", "message": err_msg})

                executed_calls.append(
                    {"name": call_name, "args": raw_args, "status": tool_status}
                )
                messages.append(
                    ToolMessage(
                        content=serialized,
                        tool_call_id=call_id,
                        name=call_name,
                    )
                )

        warnings.append(
            f"Stopped after reaching maximum tool-call rounds ({self._max_rounds})."
        )
        return ToolCallExecutionResult(
            status="max_rounds_reached",
            final_text="",
            rounds_executed=self._max_rounds,
            tool_calls_executed=executed_calls,
            postings=collected_postings,
            total_results_reported=total_reported,
            pages_fetched=pages_fetched_total,
            retrieval_outcome=(
                "ok"
                if collected_postings
                else ("provider_error" if errors else "provider_zero_results")
            ),
            empty_result_notes=empty_result_notes,
            last_query=last_query,
            warnings=warnings,
            errors=errors,
            messages_count=len(messages),
        )
