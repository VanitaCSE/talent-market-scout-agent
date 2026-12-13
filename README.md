# Joveo Talent Market Scout Agent

A human-in-the-loop **LangGraph + LangChain** AI agent that transforms a hiring request into an evidence-backed talent market brief using real job postings.

> **Project Phase:** Prompt 9 Ready (Deployment Files Created — Not Yet Deployed to Render). Adds the **FastAPI Web Interface** (`app/web/app.py`), **Deployment-Safe Checkpointing** (`PostgresSaver` when `DATABASE_URL` is set, `MemorySaver` fallback locally), **Public Live-Quota Guards** (`APP_ALLOW_LIVE=false` default, `PUBLIC_LIVE_MAX_RESULTS=10`, sliding-window rate limiter), **Assessment Hiring Outlook** (`Favourable` / `Competitive` / `Hard to fill`), reproducible **`samples/clear_data_analyst/`** and **`samples/ambiguous_engineer_texas/`** deliverables, and **`render.yaml`**. Builds on Prompt 8 CLI and Prompt 5D's live-verified Groq + Adzuna + LangGraph tool calling.

## Implemented Capabilities (Prompts 1–9)

1. **Typed Configuration & Secret Safety (`app/config/settings.py`)** — `pydantic-settings` configuration supporting `ADZUNA_*`, `LLM_PROVIDER=groq` (`GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_BASE_URL`), `DATABASE_URL` (`SecretStr`), `APP_ALLOW_LIVE=false`, `PUBLIC_LIVE_MAX_RESULTS=10`, and optional Gemini/OpenAI keys.
2. **Normalized Job Schema (`app/schemas/job.py`)** — Pydantic `JobPosting` preserving `source`, `source_job_id`, raw audit fields, and separating `salary_is_predicted` from `salary_is_disclosed`.
3. **Multi-Provider Interface & Adzuna Client (`app/services/job_providers/`)** — `JobProvider` ABC and async `AdzunaJobProvider` with pagination, timeouts, fail-fast auth errors, bounded backoff, and secret redaction.
4. **Job Quality, Duplicate & Trust Engine (`app/quality/`)** — Provenance, offline URL checks, content/salary/freshness validation, cross-provider duplicate clustering, transparent risk scoring, and per-metric `AnalysisEligibility`.
5. **LangGraph Orchestration & Checkpointing (`app/graph/`, `app/nodes/`, `app/runner.py`)** — `StateGraph` with `CheckpointerManager` (`PostgresSaver` / `MemorySaver`), `thread_id`-scoped `interrupt()` / `Command(resume=...)`, constraint-preserving `SearchPlan`, bounded retries (`<= 2`), `analyse_market`, and `generate_brief`.
6. **LangChain `@tool` & Multi-Provider Model Binding (`app/tools/jobs_search.py`, `app/services/llm/`)** — `@tool("search_jobs")` with `SearchJobsInput`, `bind_jobs_tools()` calling `model.bind_tools(tools)` for Groq (default), Gemini, or OpenAI, bounded `JobSearchToolExecutor`, and `fetch_execution_mode` (`direct_provider` | `llm_tool_calling`).
7. **Deterministic Market Analytics Engine (`app/analytics/`)** — LLM-independent Python calculations for demand, currency/period-isolated salary statistics, word-boundary skill extraction (`DEFAULT_SKILL_CATALOG`), conservative employer concentration, timezone-aware recency buckets, and chunked 200+ posting aggregation producing `MarketAnalyticsResult`.
8. **Talent Market Brief, Hiring Outlook & Rendering (`app/briefing/`, `app/schemas/output.py`, `app/services/report_renderer.py`)** — Pydantic `TalentMarketBrief`, `HiringOutlookSection` (`Favourable` / `Competitive` / `Hard to fill`), rule-based `LOW`/`MODERATE`/`HIGH` confidence rubric, evidence traceability IDs, optional validated Groq narrative prose with deterministic fallback, and JSON + Markdown renderers.
9. **Unified CLI, Offline/Live Modes & Safe Report Export (`app/__main__.py`, `app/cli/`)** — `python -m app` (`check`, `run`, `sample`, `samples`), interactive HITL terminal pause/resume, strict offline mock vs. explicit live opt-in, collision-safe UTF-8 export into `outputs/reports/`, and structured exit codes.
10. **FastAPI Web Interface & Render Config (`app/web/`, `render.yaml`)** — Responsive browser UI (`/`), `/health` & `/api/health` readiness probes, `/api/runs`, `/api/runs/{thread_id}/resume`, JSON/Markdown downloads, live API guards, and Render service Blueprint.

## Repository Structure

```text
app/
  __main__.py     # Enables `python -m app <command>` execution
  runner.py       # Public start/pause/resume/reload coordinator (TalentMarketScoutRunner)
  analytics/      # Deterministic demand, salary, skills, employer, recency & 200+ chunk engine
  analysis/       # Compatibility package re-exporting app.analytics symbols
  briefing/       # Confidence rubric, evidence traceability, outlook, brief generator & renderers
  cli/            # Unified CLI commands, HITL prompt loop, offline mock provider & safe exporter
  config/         # Pydantic BaseSettings & .env configuration
  graph/          # ScoutState, CheckpointerManager (PostgresSaver / MemorySaver) & StateGraph
  nodes/          # intake, clarification, search_planning, fetch_postings, quality, search_control, analytics, brief
  quality/        # Quality models, URL/content/duplicate checks & trust assessor
  schemas/        # Normalized JobPosting & TalentMarketBrief Pydantic schemas
  services/       # Job provider abstraction, Adzuna client, Groq/Gemini/OpenAI LLM layer & report_renderer
  tools/          # LangChain @tool("search_jobs") wrapper
  utils/          # Shared helpers (location/country normalization)
  web/            # FastAPI app, Pydantic API schemas, rate limiter & responsive UI template
samples/          # sample_requests.json + clear_data_analyst/ & ambiguous_engineer_texas/ deliverables
tests/            # Foundation, provider, quality, graph, tool, analytics, brief, CLI & web tests
docs/             # Architecture, Analytics, Brief Generation, CLI Usage, Deployment, Write-up & Tracker
scripts/          # check_env.py, run_agent.py, demos, generate_sample_deliverables.py & live smoke tests
render.yaml       # Render Python web service Blueprint (`uvicorn app.web.app:app --host 0.0.0.0 --port $PORT`)
```

## Documentation

- [Render Deployment Guide](docs/DEPLOYMENT_RENDER.md)
- [Assessment Technical Write-Up](docs/ASSESSMENT_WRITEUP.md)
- [Demo Walkthrough Script](docs/DEMO_WALKTHROUGH_SCRIPT.md)
- [CLI Usage Guide](docs/CLI_USAGE.md)
- [Architecture Specification](docs/ARCHITECTURE.md)
- [Analytics Engine Specification](docs/ANALYTICS.md)
- [Brief Generation & Rendering Guide](docs/BRIEF_GENERATION.md)
- [LangGraph Workflow Guide](docs/LANGGRAPH_WORKFLOW.md)
- [LangChain Tool Integration Guide](docs/LANGCHAIN_TOOL_INTEGRATION.md)
- [API Verification Log](docs/API_VERIFICATION.md)
- [Job Quality & Trust Policy](docs/JOB_QUALITY_AND_TRUST.md)
- [Implementation Tracker](docs/IMPLEMENTATION_TRACKER.md)
- [Interview Learning Notes](docs/LEARNING_NOTES.md)

## Setup & Testing

### Offline vs. Live Web Execution
- **Offline mode (safe default everywhere, including Render):** `APP_ALLOW_LIVE` defaults to `false`. The CLI (`python -m app run ...`) and Web UI (`http://127.0.0.1:8000`) use `OfflineMockJobProvider` with zero network calls and clearly label reports `Mock offline provider data` (`is_synthetic_data: true`).
- **Live web mode (local opt-in):** Add `APP_ALLOW_LIVE=true` in local `.env` together with `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `LLM_PROVIDER=groq`, `GROQ_API_KEY`, and `GROQ_MODEL=openai/gpt-oss-120b`. Selecting **Live Mode** in the browser invokes Groq tool calling (`@tool search_jobs` -> `AdzunaJobProvider`), bounded by `PUBLIC_LIVE_MAX_RESULTS=10` and a sliding-window rate limiter, and marks reports `Real Adzuna API data` (`is_synthetic_data: false`). Render keeps `APP_ALLOW_LIVE=false` by default in `render.yaml` to prevent public quota exhaustion.

```powershell
# In local .env (never commit .env):
# ADZUNA_APP_ID=<your Adzuna app id>
# ADZUNA_APP_KEY=<your Adzuna app key>
# LLM_PROVIDER=groq
# GROQ_API_KEY=<your Groq API key>
# GROQ_MODEL=openai/gpt-oss-120b
# APP_ALLOW_LIVE=true   # local opt-in only; leave false on public Render deploys

python -m app --help
python -m app check
python -m app run --role "Data Analyst" --location "Bengaluru" --country "in" --output-dir outputs/reports
python -m app samples
uvicorn app.web.app:app --reload --port 8000
python -m pytest -v
python scripts/check_env.py
python scripts/run_agent.py
python scripts/demo_analytics.py
python scripts/demo_market_brief.py
```

## Security & Integrity Rules

- Never commit `.env`, API credentials, or confidential assessment PDFs.
- Never scrape arbitrary websites against their terms; use authorized public APIs only.
- Never fabricate job postings, test results, or market statistics.
