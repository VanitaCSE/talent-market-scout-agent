"""FastAPI web interface and API reusing the LangGraph runner and report renderers."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import HTMLResponse

from app.cli.offline_provider import OfflineMockJobProvider
from app.config.settings import Settings, get_settings
from app.graph.checkpointer import CheckpointerManager
from app.runner import ScoutRunResult, TalentMarketScoutRunner
from app.services.job_providers.adzuna import AdzunaJobProvider, OutboundHttpRequestBudget
from app.services.job_providers.base import JobProvider
from app.services.llm.client import build_chat_model
from app.web.rate_limit import SlidingWindowRateLimiter
from app.web.schemas import (
    BasicHealthResponse,
    CreateRunRequest,
    HealthResponse,
    ResumeRunRequest,
    RunStateResponse,
    WebRunStatus,
)

_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "index.html"


def _map_status(result: ScoutRunResult, mode: Literal["offline", "live"]) -> WebRunStatus:
    if result.interrupted:
        return "requires_clarification"
    if result.status == "clarification_limit_reached":
        return "failed"
    if mode == "live" and result.retrieved_count == 0 and result.search_errors:
        return "failed"
    if result.status == "completed_with_warnings":
        return "completed_with_warnings"
    return "completed"


def _source_label(result: ScoutRunResult, mode: Literal["offline", "live"]) -> tuple[str, bool, str]:
    brief = result.talent_market_brief or {}
    meta = brief.get("metadata") if isinstance(brief, dict) else {}
    raw_src = str(
        result.checkpoint_metadata.get("provider_name")
        or (meta or {}).get("data_source")
        or "none"
    )
    src = raw_src.lower()
    if mode == "offline" or "mock" in src or (meta or {}).get("is_synthetic_data"):
        return ("Mock offline provider data (synthetic, zero network calls)", True, raw_src)
    if "adzuna" in src or mode == "live":
        outcome = str(result.checkpoint_metadata.get("retrieval_outcome") or "")
        if result.retrieved_count == 0:
            if outcome in {"provider_error", "no_tool_call"} or result.search_errors:
                return ("Real Adzuna API error (retrieval failed; no postings returned)", False, raw_src)
            return ("Real Adzuna API data (HTTP 200: 0 matching postings returned)", False, raw_src)
        if result.eligible_counts.get("demand", 0) == 0:
            return (
                f"Real Adzuna API data ({result.retrieved_count} retrieved; 0 retained after quality/relevance filters)",
                False,
                raw_src,
            )
        return ("Real Adzuna API data", False, raw_src)
    return ("Offline", True, raw_src)


def _to_run_response(
    result: ScoutRunResult,
    mode: Literal["offline", "live"],
) -> RunStateResponse:
    status = _map_status(result, mode)
    label, is_synthetic, actual_provider = _source_label(result, mode)
    provider_mode = str(result.checkpoint_metadata.get("fetch_execution_mode") or "direct_provider")
    err_msg: str | None = None
    if result.status == "clarification_limit_reached":
        err_msg = "Maximum clarification rounds reached before request was clear."
    elif status == "failed" and result.search_errors:
        err_msg = result.search_errors[0]

    warnings_list = list(result.search_errors)
    diag = result.checkpoint_metadata.get("retrieval_diagnostic")
    if isinstance(diag, str) and diag and diag not in warnings_list:
        if result.retrieved_count == 0 or result.eligible_counts.get("demand", 0) == 0:
            warnings_list.append(diag)

    brief_dict = result.talent_market_brief if isinstance(result.talent_market_brief, dict) else {}
    brief_meta = brief_dict.get("metadata") if isinstance(brief_dict.get("metadata"), dict) else {}
    q_summary = dict(result.quality_report_summary or {})
    exclusions_summary = {
        "duplicate": int(
            brief_meta.get("duplicate_excluded_count")
            if brief_meta.get("duplicate_excluded_count") is not None
            else q_summary.get("duplicate_count") or 0
        ),
        "irrelevant": int(
            brief_meta.get("irrelevant_excluded_count")
            if brief_meta.get("irrelevant_excluded_count") is not None
            else q_summary.get("irrelevant_count") or 0
        ),
        "stale": int(
            brief_meta.get("stale_excluded_count")
            if brief_meta.get("stale_excluded_count") is not None
            else q_summary.get("stale_count") or 0
        ),
        "high_risk_or_review": int(
            brief_meta.get("high_risk_excluded_count")
            if brief_meta.get("high_risk_excluded_count") is not None
            else q_summary.get("high_risk_or_review_count") or 0
        ),
    }
    target_eligible = brief_meta.get("target_eligible_postings")
    if target_eligible is None:
        target_eligible = result.checkpoint_metadata.get("target_eligible_postings")
    target_reached = brief_meta.get("target_reached")
    if target_reached is None:
        target_reached = result.checkpoint_metadata.get("target_reached")
    is_partial = bool(brief_meta.get("is_partial_retrieval", False))
    if not brief_meta and target_reached is False:
        is_partial = True
    stop_reason = str(
        brief_meta.get("retrieval_stop_reason")
        or result.checkpoint_metadata.get("retrieval_stop_reason")
        or ""
    )

    return RunStateResponse(
        thread_id=result.thread_id,
        status=status,
        workflow_status=result.workflow_status,
        interrupted=result.interrupted,
        mode=mode,
        provider_mode=provider_mode,
        actual_provider=actual_provider,
        is_synthetic_data=is_synthetic,
        data_source_label=label,
        clarification_questions=result.clarification_questions,
        clarification_question_keys=result.clarification_question_keys,
        normalized_request=result.normalized_request,
        search_attempt=result.search_attempt,
        adzuna_http_requests_count=int(
            result.checkpoint_metadata.get("adzuna_http_requests_count") or 0
        ),
        pages_retrieved=int(result.checkpoint_metadata.get("pages_retrieved") or 0),
        retrieved_count=result.retrieved_count,
        deduplicated_count=result.deduplicated_count,
        eligible_counts=result.eligible_counts,
        target_eligible_postings=int(target_eligible) if target_eligible is not None else None,
        target_reached=bool(target_reached) if target_reached is not None else None,
        is_partial_retrieval=is_partial,
        retrieval_stop_reason=stop_reason,
        exclusions_summary=exclusions_summary,
        talent_market_brief=result.talent_market_brief,
        has_json_report=bool(result.report_json),
        has_markdown_report=bool(result.report_markdown),
        warnings=warnings_list,
        error_message=err_msg,
    )


def create_app(
    settings: Settings | None = None,
    *,
    injected_provider: JobProvider | None = None,
    injected_chat_model: Any | None = None,
    injected_narrative_model: Any | None = None,
    injected_checkpointer: Any | None = None,
) -> FastAPI:
    """Construct the FastAPI application with safe checkpointing and live-quota guards."""
    active_settings = settings or get_settings()
    rate_limiter = SlidingWindowRateLimiter(
        max_requests=active_settings.live_rate_limit_max_requests,
        window_seconds=active_settings.live_rate_limit_window_seconds,
    )
    run_budgets: dict[str, OutboundHttpRequestBudget] = {}

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        if injected_checkpointer is not None:
            fastapi_app.state.checkpointer = injected_checkpointer
            fastapi_app.state.checkpointer_backend = "memory"
            yield
            return

        manager = CheckpointerManager(active_settings)
        saver = manager.startup()
        fastapi_app.state.checkpointer = saver
        fastapi_app.state.checkpointer_backend = manager.backend
        try:
            yield
        finally:
            manager.shutdown()

    fastapi_app = FastAPI(
        title="Talent Market Scout Agent",
        version="1.0.0",
        lifespan=lifespan,
    )

    def _build_runner(
        mode: Literal["offline", "live"],
        fetch_mode: Literal["direct_provider", "llm_tool_calling"] = "direct_provider",
        use_llm_narrative: bool = False,
        thread_id: str | None = None,
    ) -> TalentMarketScoutRunner:
        active_provider: JobProvider
        if injected_provider is not None:
            active_provider = injected_provider
        elif mode == "live":
            budget_cap = (
                1
                if active_settings.live_enforce_single_http_request
                else active_settings.max_http_requests
            )
            if thread_id:
                budget = run_budgets.setdefault(
                    thread_id, OutboundHttpRequestBudget(max_requests=budget_cap)
                )
            else:
                budget = OutboundHttpRequestBudget(max_requests=budget_cap)
            active_provider = AdzunaJobProvider(
                settings=active_settings,
                max_outbound_http_requests=budget_cap,
                request_budget=budget,
            )
        else:
            active_provider = OfflineMockJobProvider()

        active_chat_model = injected_chat_model
        if active_chat_model is None and mode == "live" and fetch_mode == "llm_tool_calling":
            active_chat_model = build_chat_model(active_settings)

        return TalentMarketScoutRunner(
            provider=active_provider,
            chat_model=active_chat_model,
            fetch_mode=fetch_mode if (mode == "live" or active_chat_model is not None) else "direct_provider",
            narrative_model=injected_narrative_model,
            enable_llm_narrative=bool(use_llm_narrative and (mode == "live" or injected_narrative_model is not None)),
            checkpointer=getattr(fastapi_app.state, "checkpointer", None),
        )

    @fastapi_app.get("/", response_class=HTMLResponse)
    def home() -> HTMLResponse:
        return HTMLResponse(content=_TEMPLATE_PATH.read_text(encoding="utf-8"))

    @fastapi_app.get("/health", response_model=BasicHealthResponse)
    def liveness_health() -> BasicHealthResponse:
        return BasicHealthResponse(status="ok")

    @fastapi_app.get("/api/health", response_model=HealthResponse)
    def readiness_health() -> HealthResponse:
        backend = getattr(fastapi_app.state, "checkpointer_backend", "memory")
        return HealthResponse(
            status="ready",
            checkpointer_backend=backend,
            durable_persistence_configured=active_settings.has_database_url(),
            app_allow_live=active_settings.app_allow_live,
            live_adzuna_ready=active_settings.has_adzuna_credentials(),
            live_groq_ready=active_settings.has_groq_credentials(),
            public_live_max_results=active_settings.public_live_max_results,
        )

    @fastapi_app.post("/api/runs", response_model=RunStateResponse)
    def start_run(payload: CreateRunRequest) -> RunStateResponse:
        mode = payload.mode
        resolved_fetch_mode: Literal["direct_provider", "llm_tool_calling"]
        if mode == "offline":
            if payload.provider_mode == "llm_tool_calling" and injected_chat_model is None:
                raise HTTPException(
                    status_code=400,
                    detail="Offline mode runs deterministic direct_provider without calling external LLMs.",
                )
            resolved_fetch_mode = (
                "llm_tool_calling"
                if (payload.provider_mode == "llm_tool_calling" and injected_chat_model is not None)
                else "direct_provider"
            )
        else:
            if not active_settings.app_allow_live:
                raise HTTPException(
                    status_code=403,
                    detail="Live API mode is disabled on this deployment (APP_ALLOW_LIVE=false). Use offline mode.",
                )
            if injected_provider is None and not active_settings.has_adzuna_credentials():
                raise HTTPException(
                    status_code=503,
                    detail="Live Adzuna credentials are not configured on the server.",
                )
            if payload.provider_mode == "auto":
                if "fetch_execution_mode" in active_settings.model_fields_set:
                    resolved_fetch_mode = active_settings.fetch_execution_mode
                else:
                    resolved_fetch_mode = (
                        "direct_provider"
                        if (injected_provider is not None and injected_chat_model is None)
                        else "llm_tool_calling"
                    )
            else:
                resolved_fetch_mode = payload.provider_mode

            if (
                resolved_fetch_mode == "llm_tool_calling"
                and injected_chat_model is None
                and not active_settings.has_llm_credentials()
            ):
                raise HTTPException(
                    status_code=503,
                    detail="Live LLM (Groq) credentials are missing for llm_tool_calling mode.",
                )
            if not rate_limiter.allow("live_global"):
                raise HTTPException(
                    status_code=429,
                    detail="Live API request rate limit exceeded. Try again shortly or use offline mode.",
                )

        capped_results = (
            min(
                payload.max_results,
                active_settings.public_live_max_results,
                active_settings.max_raw_postings,
            )
            if mode == "live"
            else min(payload.max_results, active_settings.max_raw_postings)
        )
        single_http_guard = mode == "live" and active_settings.live_enforce_single_http_request
        server_target = min(active_settings.target_posting_count, active_settings.max_raw_postings)
        target_adjusted_for_client = False
        if mode == "offline":
            min_target = min(5, capped_results)
        elif active_settings.public_live_max_results <= 5:
            min_target = min(3, capped_results)
        elif payload.max_results < server_target:
            # Explicit lower client cap lowers this run's target cleanly so cap & target agree.
            min_target = capped_results
            target_adjusted_for_client = True
        else:
            min_target = server_target
        request_dict: dict[str, Any] = {
            "job_role": payload.job_role,
            "location": payload.location,
            "country": payload.country,
            "seniority": payload.seniority,
            "work_mode": payload.work_mode,
            "currency": payload.currency,
            "days_back": payload.days_back,
            "max_results": capped_results,
            "notes": payload.notes,
        }
        thread_id = f"web-{uuid4().hex[:12]}"
        effective_budget = (
            1
            if single_http_guard
            else active_settings.max_http_requests
        )
        effective_max_retries = (
            0
            if single_http_guard
            else min(
                active_settings.max_search_retries,
                max(0, active_settings.max_search_attempts - 1),
            )
        )
        try:
            runner = _build_runner(
                mode=mode,
                fetch_mode=resolved_fetch_mode,
                use_llm_narrative=payload.use_llm_narrative,
                thread_id=thread_id,
            )
            result = runner.start_request(
                request_dict,
                thread_id=thread_id,
                min_postings_target=min_target,
                max_retries=effective_max_retries,
                initial_metadata={
                    "requested_mode": mode,
                    "fetch_mode": resolved_fetch_mode,
                    "use_llm_narrative": payload.use_llm_narrative,
                    "single_http_request_guard": single_http_guard,
                    "max_raw_postings": active_settings.max_raw_postings,
                    "max_http_requests": effective_budget,
                    "max_search_attempts": active_settings.max_search_attempts,
                    "target_eligible_postings": min_target,
                    "client_requested_max_results": payload.max_results,
                    **(
                        {
                            "target_scope_note": (
                                f"Target adjusted from {server_target} to {min_target} to match "
                                f"explicit client cap (max_results={payload.max_results})."
                            )
                        }
                        if target_adjusted_for_client
                        else {}
                    ),
                },
            )
            return _to_run_response(result, mode=mode)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Workflow execution failed safely ({type(exc).__name__}).",
            ) from exc

    @fastapi_app.get("/api/runs/{thread_id}", response_model=RunStateResponse)
    def get_run(thread_id: str) -> RunStateResponse:
        runner = _build_runner(mode="offline")
        result = runner.get_run_result(thread_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Execution thread not found.")
        mode: Literal["offline", "live"] = (
            "live" if result.checkpoint_metadata.get("requested_mode") == "live" else "offline"
        )
        return _to_run_response(result, mode=mode)

    @fastapi_app.post("/api/runs/{thread_id}/resume", response_model=RunStateResponse)
    def resume_run(thread_id: str, payload: ResumeRunRequest) -> RunStateResponse:
        probe_runner = _build_runner(mode="offline")
        existing = probe_runner.get_run_result(thread_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Execution thread not found.")
        if not existing.interrupted:
            raise HTTPException(
                status_code=409,
                detail="Execution thread is not currently awaiting clarification.",
            )

        mode: Literal["offline", "live"] = (
            "live" if existing.checkpoint_metadata.get("requested_mode") == "live" else "offline"
        )
        fetch_mode: Literal["direct_provider", "llm_tool_calling"] = (
            "llm_tool_calling"
            if existing.checkpoint_metadata.get("fetch_mode") == "llm_tool_calling"
            else "direct_provider"
        )
        use_llm = bool(existing.checkpoint_metadata.get("use_llm_narrative", False))

        if mode == "live" and not active_settings.app_allow_live:
            raise HTTPException(
                status_code=403,
                detail="Live API mode is disabled on this deployment (APP_ALLOW_LIVE=false).",
            )

        try:
            runner = _build_runner(
                mode=mode,
                fetch_mode=fetch_mode,
                use_llm_narrative=use_llm,
                thread_id=thread_id,
            )
            resumed = runner.resume_request(thread_id=thread_id, answers=payload.answers)
            return _to_run_response(resumed, mode=mode)
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Failed resuming workflow ({type(exc).__name__}).",
            ) from exc

    @fastapi_app.get("/api/runs/{thread_id}/report.json")
    def download_json(thread_id: str) -> Response:
        runner = _build_runner(mode="offline")
        result = runner.get_run_result(thread_id)
        if result is None or not result.report_json:
            raise HTTPException(status_code=404, detail="JSON report not available for this thread.")
        return Response(
            content=result.report_json,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="brief_{thread_id}.json"'},
        )

    @fastapi_app.get("/api/runs/{thread_id}/report.md")
    def download_markdown(thread_id: str) -> Response:
        runner = _build_runner(mode="offline")
        result = runner.get_run_result(thread_id)
        if result is None or not result.report_markdown:
            raise HTTPException(status_code=404, detail="Markdown report not available for this thread.")
        return Response(
            content=result.report_markdown,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="brief_{thread_id}.md"'},
        )

    return fastapi_app


app = create_app()
