"""Job-fetching LangGraph node powered by the provider-agnostic JobProvider contract."""

import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Literal, TypeVar

from app.config.settings import get_settings
from app.graph.state import ScoutState
from app.schemas.job import JobPosting
from app.services.job_providers.adzuna import AdzunaJobProvider
from app.services.job_providers.base import JobProvider, JobProviderError, JobSearchQuery
from app.services.llm.tool_executor import JobSearchToolExecutor

_T = TypeVar("_T")


def _run_coro_sync(coro_fn: Callable[[], Coroutine[Any, Any, _T]]) -> _T:
    """Execute an async coroutine safely from synchronous LangGraph nodes."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_fn())

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro_fn())).result()


def make_fetch_postings_node(
    provider: JobProvider | None = None,
    chat_model: Any | None = None,
    fetch_mode: Literal["direct_provider", "llm_tool_calling"] | None = None,
) -> Callable[[ScoutState], dict[str, Any]]:
    """Build a fetch_postings node supporting direct provider or LLM tool calling."""

    def fetch_postings(state: ScoutState) -> dict[str, Any]:
        active_provider = provider or AdzunaJobProvider()
        active_mode = (
            fetch_mode
            or state.get("fetch_execution_mode")
            or get_settings().fetch_execution_mode
        )
        plan = dict(state.get("search_plan") or {})
        attempt = int(state.get("search_attempt") or 0) + 1
        meta = dict(state.get("checkpoint_metadata") or {})
        single_http_guard = bool(meta.get("single_http_request_guard", False))

        title_variants = list(plan.get("title_variants") or [])
        if not title_variants and plan.get("primary_role"):
            title_variants = [str(plan["primary_role"])]
        if single_http_guard and len(title_variants) > 1:
            title_variants = title_variants[:1]

        location = plan.get("location")
        country = plan.get("country_code")
        days_back = int(plan.get("days_back") or 30)
        max_results = min(50, int(plan.get("max_results") or 50))
        max_pages = 1 if single_http_guard else min(5, int(plan.get("max_pages") or 2))
        employment_type = str(plan.get("employment_type") or "").lower()
        work_mode = str(plan.get("work_mode") or "").lower()

        existing_postings = list(state.get("retrieved_postings") or [])
        existing_errors = list(state.get("search_errors") or [])
        existing_notes = list(state.get("run_notes") or [])

        new_serialized: list[dict[str, Any]] = []
        new_errors: list[str] = []
        diagnostic_notes: list[str] = []
        total_reported: int | None = None
        executed_query_info: dict[str, Any] | None = None
        retrieval_outcome = "ok"

        if active_mode == "llm_tool_calling":
            executor = JobSearchToolExecutor(
                model=chat_model,
                provider=active_provider,
                max_rounds=2 if single_http_guard else None,
            )
            tool_context = {
                "job_role": plan.get("primary_role"),
                "location": location,
                "country": country,
                "work_mode": plan.get("work_mode") or "unspecified",
                "employment_type": plan.get("employment_type") or "any",
                "seniority": plan.get("seniority"),
                "days_back": days_back,
                "results_per_page": max_results,
                "page": 1,
            }
            prompt = (
                f"Fetch job postings for '{plan.get('primary_role')}' "
                f"(attempt {attempt}). Use the `search_jobs` tool strictly with the "
                "provided search constraints."
            )
            exec_result = executor.run(
                prompt,
                search_context=tool_context,
                force_first_tool_call=True,
            )
            new_serialized.extend(exec_result.postings)
            executed_query_info = exec_result.last_query
            if exec_result.total_results_reported is not None:
                total_reported = (
                    max(total_reported, exec_result.total_results_reported)
                    if total_reported is not None
                    else exec_result.total_results_reported
                )
            for err in exec_result.errors:
                new_errors.append(f"[attempt {attempt}][llm_tool_calling] {err}")
            for warn in exec_result.warnings:
                new_errors.append(f"[attempt {attempt}][llm_tool_calling] {warn}")
            diagnostic_notes.extend(exec_result.empty_result_notes)
            if not new_serialized:
                retrieval_outcome = exec_result.retrieval_outcome
        else:
            for variant in title_variants:
                query_text = (
                    f"{variant} remote"
                    if work_mode == "remote" and "remote" not in variant.lower()
                    else variant
                )
                search_query = JobSearchQuery(
                    query=query_text,
                    location=location,
                    country=country,
                    days_back=days_back,
                    results_per_page=max_results,
                    max_pages=max_pages,
                    full_time_only=("full_time" in employment_type),
                    permanent_only=("permanent" in employment_type),
                )
                executed_query_info = {
                    "query": query_text,
                    "location": location,
                    "country": country,
                    "days_back": days_back,
                    "results_per_page": max_results,
                }
                try:
                    result = _run_coro_sync(lambda q=search_query: active_provider.search(q))
                    if result.total_results is not None:
                        total_reported = (
                            max(total_reported, result.total_results)
                            if total_reported is not None
                            else result.total_results
                        )
                    for posting in result.postings:
                        assert isinstance(posting, JobPosting)
                        new_serialized.append(posting.model_dump(mode="json"))
                    for warn in result.warnings:
                        new_errors.append(f"[attempt {attempt}] {warn}")
                except JobProviderError as exc:
                    new_errors.append(
                        f"[attempt {attempt}] Provider '{active_provider.provider_name}' failed for query '{variant}': {exc}"
                    )
            if not new_serialized:
                retrieval_outcome = "provider_error" if new_errors else "provider_zero_results"

        now_iso = datetime.now(timezone.utc).isoformat()
        meta["updated_at"] = now_iso
        meta["last_node"] = "fetch_postings"
        meta["provider_name"] = active_provider.provider_name
        meta["fetch_execution_mode"] = active_mode
        meta["adzuna_http_requests_count"] = int(
            getattr(active_provider, "outbound_http_requests_count", 0)
        )
        meta["configured_result_cap"] = max_results
        meta["retrieval_outcome"] = retrieval_outcome
        if executed_query_info:
            meta["executed_provider_query"] = {
                k: executed_query_info.get(k)
                for k in ("query", "location", "country", "days_back", "results_per_page")
                if k in executed_query_info
            }
        if diagnostic_notes:
            meta["retrieval_diagnostic"] = diagnostic_notes[-1]
        elif retrieval_outcome == "provider_zero_results":
            meta["retrieval_diagnostic"] = (
                f"Provider '{active_provider.provider_name}' returned 0 matching postings "
                f"for the executed query constraints."
            )
        elif retrieval_outcome in {"provider_error", "no_tool_call"} and new_errors:
            meta["retrieval_diagnostic"] = new_errors[-1]
        if total_reported is not None:
            meta["total_api_results"] = total_reported

        note = (
            f"Fetch attempt {attempt} (mode={active_mode}) via '{active_provider.provider_name}' "
            f"returned {len(new_serialized)} posting(s) across {len(title_variants)} query variant(s) "
            f"(outcome={retrieval_outcome})."
        )
        if diagnostic_notes and not new_serialized:
            note += f" Detail: {diagnostic_notes[-1]}"
        if new_errors:
            note += f" Recorded {len(new_errors)} provider/tool error or warning(s)."

        return {
            "search_attempt": attempt,
            "fetch_execution_mode": active_mode,
            "retrieved_postings": [*existing_postings, *new_serialized],
            "search_errors": [*existing_errors, *new_errors],
            "workflow_status": "fetched",
            "run_notes": [*existing_notes, note],
            "checkpoint_metadata": meta,
        }

    return fetch_postings


fetch_postings = make_fetch_postings_node()
