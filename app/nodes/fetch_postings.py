"""Job-fetching LangGraph node powered by the provider-agnostic JobProvider contract."""

import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Literal, TypeVar

from app.config.settings import get_settings
from app.graph.state import ScoutState
from app.schemas.job import JobPosting
from app.services.job_providers.adzuna import AdzunaJobProvider, OutboundHttpRequestBudget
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
    thread_budgets: dict[str, OutboundHttpRequestBudget] = {}

    def fetch_postings(state: ScoutState) -> dict[str, Any]:
        settings = get_settings()
        meta = dict(state.get("checkpoint_metadata") or {})
        single_http_guard = bool(meta.get("single_http_request_guard", False))
        max_http_requests = int(
            meta.get("max_http_requests") or (1 if single_http_guard else settings.max_http_requests)
        )
        effective_http_cap = 1 if single_http_guard else max_http_requests
        thread_key = str(meta.get("thread_id") or "__default__")
        if provider is not None:
            active_provider = provider
        else:
            shared_budget = thread_budgets.get(thread_key)
            if shared_budget is None:
                shared_budget = OutboundHttpRequestBudget(max_requests=effective_http_cap)
                thread_budgets[thread_key] = shared_budget
            active_provider = AdzunaJobProvider(
                settings=settings,
                max_outbound_http_requests=effective_http_cap,
                request_budget=shared_budget,
            )

        active_mode = (
            fetch_mode
            or state.get("fetch_execution_mode")
            or settings.fetch_execution_mode
        )
        plan = dict(state.get("search_plan") or {})
        attempt = int(state.get("search_attempt") or 0) + 1

        title_variants = list(plan.get("title_variants") or [])
        if not title_variants and plan.get("primary_role"):
            title_variants = [str(plan["primary_role"])]
        if single_http_guard and len(title_variants) > 1:
            title_variants = title_variants[:1]

        location = plan.get("location")
        country = plan.get("country_code")
        days_back = int(plan.get("days_back") or 30)
        max_results = min(50, int(plan.get("max_results") or 25))
        max_pages = 1 if single_http_guard else min(5, int(plan.get("max_pages") or 2))
        employment_type = str(plan.get("employment_type") or "").lower()
        work_mode = str(plan.get("work_mode") or "").lower()

        existing_postings = list(state.get("retrieved_postings") or [])
        existing_errors = list(state.get("search_errors") or [])
        existing_notes = list(state.get("run_notes") or [])

        max_raw_postings = int(meta.get("max_raw_postings") or settings.max_raw_postings)
        remaining_raw = max(0, max_raw_postings - len(existing_postings))
        has_http_budget = (
            (isinstance(AdzunaJobProvider, type) and isinstance(active_provider, AdzunaJobProvider))
            or hasattr(active_provider, "outbound_http_requests_count")
        )
        http_used_before = int(
            getattr(active_provider, "outbound_http_requests_count", meta.get("adzuna_http_requests_count", 0))
            or 0
        )
        remaining_budget = (
            max(0, effective_http_cap - http_used_before)
            if (has_http_budget or single_http_guard)
            else None
        )
        pages_already = int(meta.get("pages_retrieved") or 0)
        queried_variants = list(meta.get("queried_variants") or [])
        variant_next_page: dict[str, int] = {
            str(k): int(v) for k, v in dict(meta.get("variant_next_page") or {}).items()
        }
        attempt_pages_fetched = 0

        new_serialized: list[dict[str, Any]] = []
        new_errors: list[str] = []
        diagnostic_notes: list[str] = []
        total_reported: int | None = None
        executed_query_info: dict[str, Any] | None = None
        retrieval_outcome = "ok"

        if remaining_raw <= 0:
            retrieval_outcome = "raw_posting_cap_reached"
            diagnostic_notes.append(
                f"Maximum raw posting cap ({max_raw_postings}) already reached before attempt {attempt}."
            )
        elif remaining_budget is not None and remaining_budget <= 0:
            retrieval_outcome = "http_request_budget_exhausted"
            diagnostic_notes.append(
                f"HTTP request budget ({effective_http_cap}) exhausted before attempt {attempt}."
            )
        elif active_mode == "llm_tool_calling":
            unseen_variants = [v for v in title_variants if v not in queried_variants]
            active_variant = (
                unseen_variants[0]
                if (attempt > 1 and unseen_variants)
                else (title_variants[0] if title_variants else str(plan.get("primary_role") or ""))
            )
            if active_variant and active_variant not in queried_variants:
                queried_variants.append(active_variant)
            per_page = min(max_results, remaining_raw)
            next_page = min(5, max(1, variant_next_page.get(active_variant, 1)))
            allowed_pages = (
                1
                if single_http_guard
                else min(
                    max_pages,
                    max(1, remaining_budget if remaining_budget is not None else max_pages),
                )
            )
            executor = JobSearchToolExecutor(
                model=chat_model,
                provider=active_provider,
                max_rounds=2 if single_http_guard else None,
            )
            tool_context = {
                "job_role": active_variant or plan.get("primary_role"),
                "location": location,
                "country": country,
                "work_mode": plan.get("work_mode") or "unspecified",
                "employment_type": plan.get("employment_type") or "any",
                "seniority": plan.get("seniority"),
                "days_back": days_back,
                "results_per_page": per_page,
                "page": next_page,
                "max_pages": allowed_pages,
            }
            prompt = (
                f"Fetch job postings for '{active_variant or plan.get('primary_role')}' "
                f"(attempt {attempt}, page={next_page}, results_per_page={per_page}, max_pages={allowed_pages}). "
                "Use the `search_jobs` tool strictly with the provided search constraints."
            )
            exec_result = executor.run(
                prompt,
                search_context=tool_context,
                force_first_tool_call=True,
                max_postings=remaining_raw,
                max_results_per_page=per_page,
                max_pages_limit=allowed_pages,
            )
            new_serialized.extend(exec_result.postings[:remaining_raw])
            attempt_pages_fetched += exec_result.pages_fetched
            if active_variant:
                variant_next_page[active_variant] = next_page + max(1, exec_result.pages_fetched)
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
            unseen_variants = [v for v in title_variants if v not in queried_variants]
            variants_to_run = unseen_variants if (attempt > 1 and unseen_variants) else title_variants
            for variant in variants_to_run:
                remaining_for_call = remaining_raw - len(new_serialized)
                if remaining_for_call <= 0:
                    break
                cur_http = int(getattr(active_provider, "outbound_http_requests_count", 0) or 0)
                rem_http = max(0, effective_http_cap - cur_http) if (has_http_budget or single_http_guard) else None
                if rem_http is not None and rem_http <= 0:
                    diagnostic_notes.append(
                        f"HTTP request budget ({effective_http_cap}) reached during attempt {attempt}."
                    )
                    break

                start_page_for_variant = variant_next_page.get(variant, 1)
                if start_page_for_variant > 5:
                    continue

                if variant not in queried_variants:
                    queried_variants.append(variant)
                query_text = (
                    f"{variant} remote"
                    if work_mode == "remote" and "remote" not in variant.lower()
                    else variant
                )
                eff_pages = (
                    1
                    if single_http_guard
                    else min(max_pages, max(1, rem_http if rem_http is not None else max_pages))
                )
                search_query = JobSearchQuery(
                    query=query_text,
                    location=location,
                    country=country,
                    days_back=days_back,
                    page=start_page_for_variant,
                    results_per_page=min(max_results, remaining_for_call),
                    max_pages=eff_pages,
                    max_raw_postings=remaining_for_call,
                    full_time_only=("full_time" in employment_type),
                    permanent_only=("permanent" in employment_type),
                )
                executed_query_info = {
                    "query": query_text,
                    "location": location,
                    "country": country,
                    "days_back": days_back,
                    "results_per_page": min(max_results, remaining_for_call),
                }
                try:
                    result = _run_coro_sync(lambda q=search_query: active_provider.search(q))
                    attempt_pages_fetched += result.pages_fetched
                    variant_next_page[variant] = start_page_for_variant + max(1, result.pages_fetched)
                    if result.total_results is not None:
                        total_reported = (
                            max(total_reported, result.total_results)
                            if total_reported is not None
                            else result.total_results
                        )
                    for posting in result.postings[:remaining_for_call]:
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
        if hasattr(active_provider, "outbound_http_requests_count"):
            meta["adzuna_http_requests_count"] = int(
                getattr(active_provider, "outbound_http_requests_count", 0)
            )
        else:
            meta.setdefault("adzuna_http_requests_count", 0)
        meta["pages_retrieved"] = pages_already + attempt_pages_fetched
        meta["max_raw_postings"] = max_raw_postings
        meta["max_http_requests"] = effective_http_cap
        meta["queried_variants"] = queried_variants
        meta["variant_next_page"] = variant_next_page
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
