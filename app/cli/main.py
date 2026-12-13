"""Unified CLI entrypoint for running, testing samples, and exporting talent briefs."""

import argparse
from collections.abc import Callable
from pathlib import Path
import sys
from typing import Any, Literal
from uuid import uuid4

from app.cli.exporter import ExportFormat, ExportResult, ReportExportError, export_brief_reports
from app.cli.offline_provider import OfflineMockJobProvider
from app.cli.samples import (
    SampleScenario,
    load_sample_scenarios,
    verify_scenario_outcome,
)
from app.config.settings import Settings, load_settings
from app.runner import ScoutRunResult, TalentMarketScoutRunner
from app.schemas.output import TalentMarketBrief
from app.services.job_providers.adzuna import AdzunaJobProvider
from app.services.job_providers.base import JobProvider

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_INVALID_INPUT_OR_CONFIG = 2
EXIT_LIVE_API_ERROR = 3
EXIT_HITL_INTERRUPTED = 4
EXIT_EXPORT_ERROR = 5

DEFAULT_BATCH_SAMPLES = ("clear_data_analyst", "ambiguous_engineer_texas")


def _classify_data_source(brief: TalentMarketBrief | None, mode: Literal["offline", "live"]) -> str:
    if brief is None:
        return "Mock offline provider data" if mode == "offline" else "Real Adzuna API data (unavailable)"
    src = brief.metadata.data_source.lower()
    if "mock_offline_provider" in src or src.startswith("mock"):
        return "Mock offline provider data (deterministic, zero network calls)"
    if brief.metadata.is_synthetic_data or "synthetic" in src:
        return "Synthetic fixture data (NOT real market findings)"
    if "adzuna" in src:
        return "Real Adzuna API data"
    return brief.metadata.data_source


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app",
        description=(
            "Joveo Talent Market Scout Agent CLI.\n"
            "Runs hiring requests through LangGraph (with HITL clarification), "
            "quality checks, deterministic analytics, and TalentMarketBrief JSON/Markdown export."
        ),
        epilog=(
            "Examples (Windows PowerShell):\n"
            '  python -m app check\n'
            '  python -m app run --role "Data Analyst" --location "Bengaluru" --country "in"\n'
            '  python -m app sample --name clear_data_analyst\n'
            '  python -m app samples\n'
            '  python -m app run --role "Data Analyst" --location "Bengaluru" --country "in" --mode live\n'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # check
    sub.add_parser(
        "check",
        help="Inspect Python environment and boolean credential configuration without exposing secrets.",
    )

    # common execution options helper
    def _add_exec_flags(target: argparse.ArgumentParser) -> None:
        target.add_argument(
            "--mode",
            choices=["offline", "live"],
            default="offline",
            help="Execution mode: 'offline' mock provider (default, zero network calls) or 'live' Adzuna/Groq.",
        )
        target.add_argument(
            "--provider-mode",
            choices=["direct_provider", "llm_tool_calling"],
            default="direct_provider",
            help="Graph fetch mechanism (default: direct_provider; llm_tool_calling uses Groq tool binding).",
        )
        target.add_argument(
            "--use-llm-narrative",
            action="store_true",
            help="Allow Groq narrative drafting in live mode (falls back cleanly to deterministic templates).",
        )
        target.add_argument(
            "--output-dir",
            default="outputs/reports",
            help="Directory for exported JSON/Markdown reports (default: outputs/reports).",
        )
        target.add_argument(
            "--export-format",
            choices=["both", "json", "markdown", "none"],
            default="both",
            help="Report file export format (default: both).",
        )
        target.add_argument(
            "--min-postings",
            type=int,
            default=5,
            help="Minimum target eligible postings before triggering broadening (default: 5).",
        )

    # run
    run_cmd = sub.add_parser("run", help="Execute a custom hiring-market scouting request.")
    run_cmd.add_argument("--role", required=True, help="Target job role title (e.g., 'Data Analyst').")
    run_cmd.add_argument("--location", default="", help="City, state, or region (e.g., 'Bengaluru').")
    run_cmd.add_argument("--country", default="", help="2-letter Adzuna country code (e.g., 'in', 'us', 'gb').")
    run_cmd.add_argument("--work-mode", choices=["onsite", "hybrid", "remote"], default=None)
    run_cmd.add_argument(
        "--employment-type",
        choices=["full_time", "part_time", "contract", "permanent"],
        default=None,
    )
    run_cmd.add_argument("--seniority", default=None, help="Optional seniority level (e.g., Senior).")
    run_cmd.add_argument("--currency", default=None, help="Preferred currency code (e.g., INR, USD).")
    run_cmd.add_argument("--days-back", type=int, default=30, help="Posting age window in days (1-365).")
    run_cmd.add_argument("--max-results", type=int, default=30, help="Results per search page (1-50).")
    _add_exec_flags(run_cmd)

    # sample
    sample_cmd = sub.add_parser("sample", help="Run a single named sample scenario.")
    sample_cmd.add_argument("--name", required=True, help="Scenario ID from samples/sample_requests.json.")
    _add_exec_flags(sample_cmd)

    # samples
    samples_cmd = sub.add_parser(
        "samples",
        help="Run the reproducible offline sample scenario suite (clear + ambiguous HITL).",
    )
    samples_cmd.add_argument(
        "--all",
        action="store_true",
        help="Run all scenarios in samples/sample_requests.json instead of the 2 primary scenarios.",
    )
    samples_cmd.add_argument(
        "--interactive",
        action="store_true",
        help="Prompt terminal input during ambiguous scenarios instead of scripted scenario resume answers.",
    )
    _add_exec_flags(samples_cmd)

    return parser


def _validate_run_args(args: argparse.Namespace) -> str | None:
    if not str(args.role or "").strip():
        return "--role must be a non-empty string."
    if args.days_back < 1 or args.days_back > 365:
        return "--days-back must be between 1 and 365."
    if args.max_results < 1 or args.max_results > 50:
        return "--max-results must be between 1 and 50."
    if args.min_postings < 1 or args.min_postings > 50:
        return "--min-postings must be between 1 and 50."
    if args.country:
        c = args.country.strip().lower()
        if len(c) != 2 or not c.isalpha():
            return "--country must be a 2-letter ISO country code (e.g., 'in', 'us', 'gb')."
    return None


def _cmd_check(settings: Settings, env_path: Path) -> int:
    print("=== Talent Market Scout Configuration Check ===")
    print(f"Python version:             {sys.version.split()[0]}")
    print(f"Local .env exists:          {env_path.exists()}")
    print(f"Configured LLM provider:    {settings.llm_provider}")
    print(f"Configured Groq model:      {settings.groq_model}")
    print(f"Adzuna credentials set:     {settings.has_adzuna_credentials()}")
    print(f"Groq credentials set:       {settings.has_groq_credentials()}")
    print(f"Gemini credentials set:     {settings.has_google_credentials()}")
    print(f"OpenAI credentials set:     {settings.has_openai_credentials()}")
    print("Note: Secret values are never printed or logged.")
    return EXIT_OK


def _resolve_provider_and_mode(
    mode: Literal["offline", "live"],
    provider_mode: Literal["direct_provider", "llm_tool_calling"],
    use_llm_narrative: bool,
    settings: Settings,
    injected_provider: JobProvider | None = None,
    injected_chat_model: Any | None = None,
) -> tuple[JobProvider | None, Any | None, int | None, str | None]:
    if mode == "offline":
        if provider_mode == "llm_tool_calling" and injected_chat_model is None:
            return (
                None,
                None,
                EXIT_INVALID_INPUT_OR_CONFIG,
                "Offline mode requires --provider-mode direct_provider (unless a mock chat_model is injected) to guarantee zero external LLM calls.",
            )
        active_provider = injected_provider or OfflineMockJobProvider()
        print("Execution mode: OFFLINE (deterministic mock provider; zero network/API calls)")
        return active_provider, injected_chat_model, None, None

    # Live mode requires explicit opt-in and valid Adzuna credentials (unless injected for test)
    print("Execution mode: LIVE (real external API requests may consume Adzuna/Groq quota)")
    if injected_provider is None and not settings.has_adzuna_credentials():
        return (
            None,
            None,
            EXIT_INVALID_INPUT_OR_CONFIG,
            "Live mode requires ADZUNA_APP_ID and ADZUNA_APP_KEY in local .env.",
        )
    if (provider_mode == "llm_tool_calling" or use_llm_narrative) and injected_chat_model is None:
        if settings.llm_provider == "groq" and not settings.has_groq_credentials():
            if provider_mode == "llm_tool_calling":
                return (
                    None,
                    None,
                    EXIT_INVALID_INPUT_OR_CONFIG,
                    "Live llm_tool_calling mode with LLM_PROVIDER=groq requires GROQ_API_KEY in local .env.",
                )
    active_provider = injected_provider or AdzunaJobProvider(settings=settings)
    return active_provider, injected_chat_model, None, None


def _collect_terminal_answers(
    result: ScoutRunResult,
    input_fn: Callable[[str], str],
) -> dict[str, Any]:
    print("\n--- Human-in-the-Loop Clarification Required ---")
    print(f"Paused Thread ID: {result.thread_id}")
    if result.normalized_request.get("location"):
        print(f"Preserved Location: {result.normalized_request['location']}")

    answers: dict[str, Any] = {}
    keys = result.clarification_question_keys or []
    for idx, question in enumerate(result.clarification_questions):
        key = keys[idx] if idx < len(keys) else f"answer_{idx + 1}"
        print(f"  {idx + 1}. {question}")
        response = input_fn(f"Answer for [{key}]: ").strip()
        if response:
            answers[key] = response
    return answers


def _print_execution_summary(
    run_id: str,
    result: ScoutRunResult,
    mode: Literal["offline", "live"],
    clarification_required: bool,
    export_res: ExportResult,
) -> None:
    brief = (
        TalentMarketBrief.model_validate(result.talent_market_brief)
        if result.talent_market_brief
        else None
    )
    req = result.normalized_request or {}
    conf_level = brief.data_quality_and_confidence.confidence.level if brief else "UNAVAILABLE"
    narrative_mode = brief.metadata.narrative_mode if brief else "unavailable"
    source_label = _classify_data_source(brief, mode)
    retrieved = result.retrieved_count
    demand_cnt = result.eligible_counts.get("demand", 0)
    salary_cnt = result.eligible_counts.get("salary", 0)
    skills_cnt = result.eligible_counts.get("skills", 0)

    print("\n=== Execution Summary ===")
    print(f"Run ID:                 {run_id}")
    print(f"Requested Role:         {req.get('job_role') or 'Unspecified'}")
    print(f"Requested Location:     {req.get('location') or 'Remote / Unspecified'}")
    print(f"Data Source Category:   {source_label}")
    print(f"Runner Status:          {result.status}")
    print(f"Workflow Status:        {result.workflow_status}")
    print(f"Clarification Required: {clarification_required}")
    print(f"Search Attempts:        {result.search_attempt}")
    print(f"Retrieved Postings:     {retrieved}")
    print(f"Eligible Demand Count:  {demand_cnt}")
    print(f"Eligible Salary Count:  {salary_cnt}")
    print(f"Eligible Skills Count:  {skills_cnt}")
    print(f"Confidence Level:       {conf_level}")
    print(f"Narrative Mode:         {narrative_mode}")
    exported_paths = export_res.as_str_list()
    print(f"Exported Reports:       {exported_paths if exported_paths else ['none']}")
    if result.search_errors:
        print(f"Warnings/Errors:        {result.search_errors}")


def execute_scout_workflow(
    request: dict[str, Any] | str,
    *,
    mode: Literal["offline", "live"],
    provider_mode: Literal["direct_provider", "llm_tool_calling"],
    use_llm_narrative: bool,
    output_dir: str | Path,
    export_format: ExportFormat,
    min_postings: int,
    settings: Settings,
    input_fn: Callable[[str], str] = input,
    scripted_answers: dict[str, Any] | None = None,
    injected_provider: JobProvider | None = None,
    injected_chat_model: Any | None = None,
    injected_narrative_model: Any | None = None,
) -> tuple[int, ScoutRunResult | None, ExportResult]:
    """Execute full LangGraph workflow + HITL resume + optional file export."""
    active_provider, active_chat_model, err_code, err_msg = _resolve_provider_and_mode(
        mode=mode,
        provider_mode=provider_mode,
        use_llm_narrative=use_llm_narrative,
        settings=settings,
        injected_provider=injected_provider,
        injected_chat_model=injected_chat_model,
    )
    if err_code is not None:
        print(f"ERROR: {err_msg}", file=sys.stderr)
        return err_code, None, ExportResult()

    run_id = uuid4().hex[:10]
    thread_id = f"cli-{run_id}"
    runner = TalentMarketScoutRunner(
        provider=active_provider,
        chat_model=active_chat_model,
        fetch_mode=provider_mode,
        narrative_model=injected_narrative_model,
        enable_llm_narrative=bool(use_llm_narrative and (mode == "live" or injected_narrative_model is not None)),
    )

    clarification_required = False
    try:
        result = runner.start_request(
            request,
            thread_id=thread_id,
            min_postings_target=min_postings,
        )
    except Exception as exc:
        print(f"ERROR: Failed starting workflow ({type(exc).__name__}): {exc}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR, None, ExportResult()

    used_scripted = False
    while result.interrupted:
        clarification_required = True
        if scripted_answers is not None and not used_scripted:
            print(f"\n--- Human-in-the-Loop Clarification Triggered (thread_id={result.thread_id}) ---")
            for idx, q in enumerate(result.clarification_questions, start=1):
                print(f"  {idx}. {q}")
            print(f"Resuming same thread with sample answers: {list(scripted_answers.keys())}")
            answers = scripted_answers
            used_scripted = True
        else:
            try:
                answers = _collect_terminal_answers(result, input_fn=input_fn)
            except (EOFError, KeyboardInterrupt):
                print("\nERROR: Clarification cancelled before workflow completion.", file=sys.stderr)
                return EXIT_HITL_INTERRUPTED, result, ExportResult()
            if not answers:
                print("\nERROR: No clarification answers provided.", file=sys.stderr)
                return EXIT_HITL_INTERRUPTED, result, ExportResult()

        result = runner.resume_request(thread_id=thread_id, answers=answers)

    if result.workflow_status == "clarification_limit_reached":
        print("ERROR: Maximum clarification rounds reached; request remains ambiguous.", file=sys.stderr)
        return EXIT_HITL_INTERRUPTED, result, ExportResult()

    if mode == "live" and result.retrieved_count == 0 and result.search_errors:
        print(f"ERROR: Live job retrieval failed: {result.search_errors[0]}", file=sys.stderr)
        _print_execution_summary(run_id, result, mode, clarification_required, ExportResult())
        return EXIT_LIVE_API_ERROR, result, ExportResult()

    export_res = ExportResult()
    export_failed = False
    if result.talent_market_brief and export_format != "none":
        try:
            brief = TalentMarketBrief.model_validate(result.talent_market_brief)
            export_res = export_brief_reports(
                brief=brief,
                output_dir=output_dir,
                run_id=run_id,
                export_format=export_format,
            )
        except ReportExportError as exc:
            export_failed = True
            print(f"ERROR: Report export failed ({exc}). In-memory brief was preserved.", file=sys.stderr)

    _print_execution_summary(run_id, result, mode, clarification_required, export_res)
    if export_failed:
        return EXIT_EXPORT_ERROR, result, export_res
    return EXIT_OK, result, export_res


def main(
    argv: list[str] | None = None,
    *,
    input_fn: Callable[[str], str] = input,
    provider: JobProvider | None = None,
    chat_model: Any | None = None,
    narrative_model: Any | None = None,
    env_path: Path | None = None,
) -> int:
    """CLI main entry point returning structured process exit codes."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    root_dir = Path(__file__).resolve().parents[2]
    resolved_env = env_path if env_path is not None else (root_dir / ".env")
    settings = load_settings(resolved_env)

    if args.command == "check":
        return _cmd_check(settings, resolved_env)

    if args.command == "run":
        validation_err = _validate_run_args(args)
        if validation_err:
            print(f"ERROR: {validation_err}", file=sys.stderr)
            return EXIT_INVALID_INPUT_OR_CONFIG

        request_payload = {
            "job_role": args.role.strip(),
            "location": args.location.strip() or None,
            "country": args.country.strip().lower() if args.country else None,
            "work_mode": args.work_mode,
            "employment_type": args.employment_type,
            "seniority": args.seniority,
            "currency": args.currency,
            "days_back": args.days_back,
            "max_results": args.max_results,
        }
        code, _res, _exp = execute_scout_workflow(
            request_payload,
            mode=args.mode,
            provider_mode=args.provider_mode,
            use_llm_narrative=args.use_llm_narrative,
            output_dir=args.output_dir,
            export_format=args.export_format,
            min_postings=args.min_postings,
            settings=settings,
            input_fn=input_fn,
            injected_provider=provider,
            injected_chat_model=chat_model,
            injected_narrative_model=narrative_model,
        )
        return code

    scenarios = load_sample_scenarios()
    if args.command == "sample":
        scenario = scenarios.get(args.name)
        if scenario is None:
            available = ", ".join(sorted(scenarios.keys()))
            print(f"ERROR: Unknown sample '{args.name}'. Available: {available}", file=sys.stderr)
            return EXIT_INVALID_INPUT_OR_CONFIG

        print(f"Running sample scenario '{scenario.name}': {scenario.description}")
        code, result, _exp = execute_scout_workflow(
            scenario.request,
            mode=args.mode,
            provider_mode=args.provider_mode,
            use_llm_narrative=args.use_llm_narrative,
            output_dir=args.output_dir,
            export_format=args.export_format,
            min_postings=args.min_postings,
            settings=settings,
            input_fn=input_fn,
            injected_provider=provider,
            injected_chat_model=chat_model,
            injected_narrative_model=narrative_model,
        )
        if code != EXIT_OK or result is None:
            return code
        failures = verify_scenario_outcome(scenario, result)
        if failures:
            print(f"ERROR: Scenario checks failed: {failures}", file=sys.stderr)
            return EXIT_RUNTIME_ERROR
        return EXIT_OK

    if args.command == "samples":
        target_names = list(scenarios.keys()) if args.all else [n for n in DEFAULT_BATCH_SAMPLES if n in scenarios]
        overall_ok = True
        for name in target_names:
            sc: SampleScenario = scenarios[name]
            print(f"\n================ SAMPLE: {sc.name} ================")
            print(sc.description)
            scripted = None if args.interactive else (sc.default_clarification_answers or None)
            code, result, _exp = execute_scout_workflow(
                sc.request,
                mode=args.mode,
                provider_mode=args.provider_mode,
                use_llm_narrative=args.use_llm_narrative,
                output_dir=args.output_dir,
                export_format=args.export_format,
                min_postings=args.min_postings,
                settings=settings,
                input_fn=input_fn,
                scripted_answers=scripted,
                injected_provider=provider,
                injected_chat_model=chat_model,
                injected_narrative_model=narrative_model,
            )
            if code != EXIT_OK or result is None:
                overall_ok = False
                continue
            failures = verify_scenario_outcome(sc, result)
            if failures:
                overall_ok = False
                print(f"FAIL [{sc.name}]: {failures}", file=sys.stderr)
            else:
                print(f"VERIFY [{sc.name}]: PASS")
        return EXIT_OK if overall_ok else EXIT_RUNTIME_ERROR

    return EXIT_INVALID_INPUT_OR_CONFIG
