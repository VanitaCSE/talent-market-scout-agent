"""Live verification script for Groq (OpenAI-compatible) + search_jobs + Adzuna + LangGraph.

Reads credentials exclusively from the local `.env` file via `load_settings()`.
Never prints, logs, or exposes API keys.
"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config.settings import load_settings
from app.runner import TalentMarketScoutRunner
from app.services.job_providers.adzuna import AdzunaJobProvider, redact_sensitive_text
from app.services.llm.client import LLMConfigError, build_chat_model
from app.services.llm.tool_executor import JobSearchToolExecutor


def _classify_groq_error(error_text: str) -> str:
    lowered = error_text.lower()
    if any(tok in lowered for tok in ("401", "403", "invalid_api_key", "authentication", "unauthorized")):
        return "invalid_or_revoked_key"
    if any(tok in lowered for tok in ("429", "rate_limit", "quota", "insufficient_quota")):
        return "insufficient_quota_or_rate_limit"
    if any(tok in lowered for tok in ("404", "model_not_found", "does not exist", "decommissioned")):
        return "model_unavailable"
    if any(tok in lowered for tok in ("tool_choice", "tool use", "function", "tool_call")):
        return "tool_calling_incompatibility"
    if "adzuna" in lowered:
        return "adzuna_failure"
    if any(tok in lowered for tok in ("timeout", "connect", "dns")):
        return "network_error"
    return "network_or_api_error"


def main() -> int:
    """Run one minimal live Groq tool-calling test and one LangGraph integration test."""
    settings = load_settings(ROOT / ".env")
    print(f".env LLM_PROVIDER:             {settings.llm_provider}")
    print(f"GROQ_BASE_URL:                 {settings.groq_base_url}")
    print(f"GROQ_MODEL:                    {settings.groq_model}")
    print(f"GROQ_API_KEY configured:       {'YES' if settings.has_groq_credentials() else 'NO'}")
    print(f"ADZUNA credentials configured: {'YES' if settings.has_adzuna_credentials() else 'NO'}")

    if not settings.has_groq_credentials():
        print("LIVE GROQ TEST: BLOCKED — GROQ_API_KEY is missing in local .env.")
        print("\nTo enable live Groq verification locally:")
        print("  1. Open your local `.env` file (never commit `.env`).")
        print("  2. Set: LLM_PROVIDER=groq")
        print("  3. Set: GROQ_API_KEY=<your Groq API key>")
        print(f"  4. Set: GROQ_MODEL={settings.groq_model}")
        print("  5. Re-run: python scripts/test_groq_live.py")
        return 2

    if not settings.has_adzuna_credentials():
        print("LIVE GROQ TEST: BLOCKED — Adzuna credentials are missing in local .env.")
        return 2

    smoke_settings = settings.model_copy(
        update={
            "llm_provider": "groq",
            "adzuna_results_per_page": 3,
            "adzuna_max_pages": 1,
        }
    )

    try:
        groq_model = build_chat_model(smoke_settings)
    except LLMConfigError as exc:
        print(f"LIVE GROQ TEST: FAIL (config) — {exc}")
        return 1

    provider = AdzunaJobProvider(settings=smoke_settings)

    print("\n=== PART 1: LIVE GROQ TOOL-CALLING EXECUTOR ===")
    executor = JobSearchToolExecutor(
        model=groq_model,
        provider=provider,
        settings=smoke_settings,
        max_rounds=3,
    )
    prompt = (
        "Search for real Data Analyst job postings in Bengaluru, India using search_jobs. "
        "Set job_role='Data Analyst', location='Bengaluru', country='in', "
        "results_per_page=3, page=1, days_back=30. Then summarize the retrieved postings."
    )
    exec_res = executor.run(prompt, force_first_tool_call=True)

    groq_secret = (
        smoke_settings.groq_api_key.get_secret_value()
        if smoke_settings.groq_api_key
        else ""
    )
    safe_errors = [redact_sensitive_text(e, (groq_secret,)) for e in exec_res.errors]

    print(f"Executor status:     {exec_res.status}")
    print(f"Rounds executed:     {exec_res.rounds_executed}")
    print(f"Tool calls executed: {exec_res.tool_calls_executed}")
    print(f"Real postings count: {len(exec_res.postings)}")

    if safe_errors:
        categories = [_classify_groq_error(e) for e in safe_errors]
        print(f"Error categories:    {categories}")
        print(f"Error details:       {safe_errors}")

    if exec_res.status != "completed" or not exec_res.tool_calls_executed or not exec_res.postings:
        print("LIVE GROQ EXECUTOR: FAIL — Groq did not complete a live tool-calling roundtrip.")
        return 1

    print("Sample real postings returned via Groq -> @tool search_jobs:")
    for idx, p in enumerate(exec_res.postings[:3], start=1):
        print(
            f"  {idx}. [{p.get('source')}:{p.get('source_job_id')}] "
            f"{p.get('title')} | {p.get('company') or 'Unknown'} | "
            f"{p.get('location') or 'Unknown'} | {p.get('job_url') or 'N/A'}"
        )

    print(f"\nGroq final response preview:\n{exec_res.final_text[:500]}")

    print("\n=== PART 2: LIVE LANGGRAPH WORKFLOW (Groq + llm_tool_calling) ===")
    runner = TalentMarketScoutRunner(
        provider=provider,
        chat_model=groq_model,
        fetch_mode="llm_tool_calling",
    )
    graph_res = runner.start_request(
        "Find Data Analyst jobs in Bengaluru, India.",
        thread_id="live-groq-graph-smoke",
        min_postings_target=3,
        max_retries=2,
    )

    print(f"Thread ID:          {graph_res.thread_id}")
    print(f"Runner status:      {graph_res.status}")
    print(f"Workflow status:    {graph_res.workflow_status}")
    print(f"Search attempts:    {graph_res.search_attempt}")
    print(f"Preserved location: {graph_res.normalized_request.get('location')}")
    print(f"Retrieved postings: {graph_res.retrieved_count}")
    print(f"Eligible counts:    {graph_res.eligible_counts}")
    if graph_res.search_errors:
        print(f"Search errors:      {graph_res.search_errors}")
    print("Run notes:")
    for note in graph_res.run_notes:
        print(f"  - {note}")

    if graph_res.retrieved_count == 0 or graph_res.eligible_counts.get("demand", 0) == 0:
        print("LIVE LANGGRAPH + GROQ: FAIL — No eligible postings retrieved.")
        return 1

    print("\nLIVE GROQ + ADZUNA + LANGGRAPH TEST: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
