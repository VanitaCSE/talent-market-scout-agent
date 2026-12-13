"""Live end-to-end verification of OpenAI tool calling + Adzuna + LangGraph integration.

Reads credentials exclusively from the local `.env` file via `load_settings()`.
Never prints, logs, or exposes API keys or authorization headers.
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


def main() -> int:
    """Execute one minimal live OpenAI tool-calling run and one live LangGraph run."""
    settings = load_settings(ROOT / ".env")
    print(f"OPENAI_API_KEY configured: {'YES' if settings.has_llm_credentials() else 'NO'}")
    print(
        f"ADZUNA_APP_ID/KEY configured: {'YES' if settings.has_adzuna_credentials() else 'NO'}"
    )
    print(f"Configured LLM provider/model: {settings.llm_provider} / {settings.llm_model}")

    if not settings.has_llm_credentials() or not settings.has_adzuna_credentials():
        print("LIVE OPENAI TEST: BLOCKED — Required credentials missing in local .env.")
        return 2

    # Keep live API usage minimal: 1 page, 3 results per page
    smoke_settings = settings.model_copy(
        update={"adzuna_results_per_page": 3, "adzuna_max_pages": 1}
    )

    try:
        chat_model = build_chat_model(smoke_settings)
    except LLMConfigError as exc:
        print(f"LIVE OPENAI TEST: FAIL (config) — {exc}")
        return 1

    provider = AdzunaJobProvider(settings=smoke_settings)

    # ------------------------------------------------------------------
    # PART 1: Direct JobSearchToolExecutor (OpenAI -> search_jobs -> Adzuna -> ToolMessage -> OpenAI)
    # ------------------------------------------------------------------
    print("\n=== PART 1: LIVE OPENAI TOOL-CALLING EXECUTOR ===")
    executor = JobSearchToolExecutor(
        model=chat_model,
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

    print(f"Executor status:     {exec_res.status}")
    print(f"Rounds executed:     {exec_res.rounds_executed}")
    print(f"Tool calls executed: {exec_res.tool_calls_executed}")
    print(f"Real postings count: {len(exec_res.postings)}")
    if exec_res.errors:
        print(f"Errors:              {exec_res.errors}")

    if exec_res.status != "completed" or not exec_res.tool_calls_executed:
        print("LIVE OPENAI EXECUTOR: FAIL — Model did not complete a valid tool-calling cycle.")
        return 1

    if not exec_res.postings:
        print("LIVE OPENAI EXECUTOR: FAIL — No real Adzuna postings were returned through the tool.")
        return 1

    print("Sample real postings returned via @tool search_jobs:")
    for idx, p in enumerate(exec_res.postings[:3], start=1):
        print(
            f"  {idx}. [{p.get('source')}:{p.get('source_job_id')}] "
            f"{p.get('title')} | {p.get('company') or 'Unknown'} | "
            f"{p.get('location') or 'Unknown'} | {p.get('job_url') or 'N/A'}"
        )

    print(f"\nOpenAI final response preview:\n{exec_res.final_text[:500]}")

    # ------------------------------------------------------------------
    # PART 2: Real LangGraph Workflow in llm_tool_calling mode
    # ------------------------------------------------------------------
    print("\n=== PART 2: LIVE LANGGRAPH WORKFLOW (llm_tool_calling) ===")
    runner = TalentMarketScoutRunner(
        provider=provider,
        chat_model=chat_model,
        fetch_mode="llm_tool_calling",
    )
    graph_res = runner.start_request(
        "Find Data Analyst jobs in Bengaluru, India.",
        thread_id="live-openai-graph-smoke",
        min_postings_target=3,
        max_retries=2,
    )

    print(f"Thread ID:            {graph_res.thread_id}")
    print(f"Runner status:        {graph_res.status}")
    print(f"Workflow status:      {graph_res.workflow_status}")
    print(f"Search attempts:      {graph_res.search_attempt}")
    print(f"Preserved location:   {graph_res.normalized_request.get('location')}")
    print(f"Retrieved postings:   {graph_res.retrieved_count}")
    print(f"Eligible counts:      {graph_res.eligible_counts}")
    print(f"Quality summary:      {graph_res.quality_report_summary}")
    if graph_res.search_errors:
        print(f"Graph search errors:  {graph_res.search_errors}")

    if graph_res.retrieved_count == 0 or graph_res.eligible_counts.get("demand", 0) == 0:
        print("LIVE LANGGRAPH INTEGRATION: FAIL — No eligible postings retrieved.")
        return 1

    print("\nLIVE OPENAI + ADZUNA + LANGGRAPH TEST: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
