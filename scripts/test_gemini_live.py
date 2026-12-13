"""Live verification script for Google Gemini + search_jobs + Adzuna + LangGraph.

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
from app.services.job_providers.adzuna import AdzunaJobProvider
from app.services.llm.client import LLMConfigError, build_chat_model
from app.services.llm.tool_executor import JobSearchToolExecutor


def _classify_gemini_error(error_text: str) -> str:
    lowered = error_text.lower()
    if any(tok in lowered for tok in ("401", "403", "api_key_invalid", "invalid api key", "permission_denied")):
        return "invalid_credentials"
    if any(tok in lowered for tok in ("429", "quota", "resource_exhausted", "billing")):
        return "quota_or_billing"
    if any(tok in lowered for tok in ("404", "not found", "unsupported", "model")):
        return "model_availability"
    if any(tok in lowered for tok in ("timeout", "connect", "network", "dns")):
        return "network_error"
    if "tool" in lowered or "function" in lowered:
        return "tool_calling_incompatibility"
    return "api_error"


def main() -> int:
    """Run one controlled live Gemini tool-calling check and one LangGraph check."""
    settings = load_settings(ROOT / ".env")
    print(f".env LLM_PROVIDER:              {settings.llm_provider}")
    print(f"GOOGLE_MODEL:                   {settings.google_model}")
    print(f"GOOGLE_API_KEY/GEMINI_API_KEY:  {'YES' if settings.has_google_credentials() else 'NO'}")
    print(f"ADZUNA credentials configured:  {'YES' if settings.has_adzuna_credentials() else 'NO'}")

    if not settings.has_google_credentials():
        print("LIVE GEMINI TEST: BLOCKED — GOOGLE_API_KEY (or GEMINI_API_KEY) is missing in .env.")
        print("\nTo enable live Gemini verification locally:")
        print("  1. Open your local `.env` file (never commit `.env`).")
        print("  2. Set: LLM_PROVIDER=google")
        print("  3. Set: GOOGLE_API_KEY=<your Gemini API key>")
        print(f"  4. Optional: GOOGLE_MODEL={settings.google_model}")
        print("  5. Re-run: python scripts/test_gemini_live.py")
        return 2

    if not settings.has_adzuna_credentials():
        print("LIVE GEMINI TEST: BLOCKED — Adzuna credentials are missing in .env.")
        return 2

    smoke_settings = settings.model_copy(
        update={
            "llm_provider": "google",
            "adzuna_results_per_page": 3,
            "adzuna_max_pages": 1,
        }
    )

    try:
        gemini_model = build_chat_model(smoke_settings)
    except LLMConfigError as exc:
        print(f"LIVE GEMINI TEST: FAIL (config) — {exc}")
        return 1

    provider = AdzunaJobProvider(settings=smoke_settings)

    print("\n=== PART 1: LIVE GEMINI TOOL-CALLING EXECUTOR ===")
    executor = JobSearchToolExecutor(
        model=gemini_model,
        provider=provider,
        settings=smoke_settings,
        max_rounds=3,
    )
    prompt = (
        "Search for real Data Analyst job postings in Bengaluru, India using search_jobs. "
        "Use job_role='Data Analyst', location='Bengaluru', country='in', "
        "results_per_page=3, page=1, days_back=30. Summarize the postings returned."
    )
    exec_res = executor.run(prompt, force_first_tool_call=True)

    print(f"Executor status:     {exec_res.status}")
    print(f"Rounds executed:     {exec_res.rounds_executed}")
    print(f"Tool calls executed: {exec_res.tool_calls_executed}")
    print(f"Real postings count: {len(exec_res.postings)}")

    if exec_res.errors:
        categories = [_classify_gemini_error(e) for e in exec_res.errors]
        print(f"Error categories:    {categories}")
        print(f"Error details:       {exec_res.errors}")

    if exec_res.status != "completed" or not exec_res.tool_calls_executed or not exec_res.postings:
        print("LIVE GEMINI EXECUTOR: FAIL — Live tool-calling roundtrip did not complete.")
        return 1

    print("Sample real postings returned via Gemini -> @tool search_jobs:")
    for idx, p in enumerate(exec_res.postings[:3], start=1):
        print(
            f"  {idx}. [{p.get('source')}:{p.get('source_job_id')}] "
            f"{p.get('title')} | {p.get('company') or 'Unknown'} | "
            f"{p.get('location') or 'Unknown'} | {p.get('job_url') or 'N/A'}"
        )

    print(f"\nGemini final response preview:\n{exec_res.final_text[:500]}")

    print("\n=== PART 2: LIVE LANGGRAPH WORKFLOW (Gemini + llm_tool_calling) ===")
    runner = TalentMarketScoutRunner(
        provider=provider,
        chat_model=gemini_model,
        fetch_mode="llm_tool_calling",
    )
    graph_res = runner.start_request(
        "Find Data Analyst jobs in Bengaluru, India.",
        thread_id="live-gemini-graph-smoke",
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

    if graph_res.retrieved_count == 0 or graph_res.eligible_counts.get("demand", 0) == 0:
        print("LIVE LANGGRAPH + GEMINI: FAIL — No eligible postings retrieved.")
        return 1

    print("\nLIVE GEMINI + ADZUNA + LANGGRAPH TEST: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
