# Joveo Talent Market Scout Agent

A human-in-the-loop **LangGraph + LangChain** AI agent that transforms a hiring request into an evidence-backed talent market brief using real job postings.

> **Project & Deployment Status:**
> - **GitHub (`main`):** Updated with 25-posting retrieval capacity, shared HTTP budget, cross-page/variant deduplication, `ANALYSIS_BATCH_SIZE=200` chunked analytics, and UI/JSON/Markdown diagnostics.
> - **Render Deployment ([talent-market-scout-agent-8hcy.onrender.com](https://talent-market-scout-agent-8hcy.onrender.com/)):** Last known deployed release is commit `1d95202` (prior 5-posting guarded build). **Redeployment of the latest `main` changes to Render is pending.**
> - Includes the **FastAPI Web Interface** (`app/web/app.py`), **LangGraph HITL Workflow** (`interrupt()` / `Command(resume=...)`), **Groq Tool Calling** (`@tool("search_jobs")` -> `AdzunaJobProvider`), **HTTP Request Budget & Optional Single-Request Guard** (`MAX_HTTP_REQUESTS` / `LIVE_ENFORCE_SINGLE_HTTP_REQUEST`), **Post-Fetch Role & Location Relevance Filtering** (`app/quality/relevance_checks.py`), **Retrieval Coverage & Calibrated Confidence** (`app/briefing/`), **Country/Currency Handling & Responsive Mobile UI**, and reproducible **`samples/`** deliverables.

## Implemented Capabilities

1. **Typed Configuration & Secret Safety (`app/config/settings.py`)** — `pydantic-settings` configuration supporting `ADZUNA_*`, `LLM_PROVIDER=groq` (`GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_BASE_URL`), `DATABASE_URL` (`SecretStr`), `APP_ALLOW_LIVE` (`false` by default in code/.env.example), `TARGET_POSTING_COUNT` (`25`), `MAX_RAW_POSTINGS` (`50`), `MAX_SEARCH_ATTEMPTS` (`3`), `MAX_SEARCH_RETRIES` (`2`), `MAX_HTTP_REQUESTS` (`5`), `PUBLIC_LIVE_MAX_RESULTS` (`25`), `ANALYSIS_BATCH_SIZE` (`200`), `LIVE_ENFORCE_SINGLE_HTTP_REQUEST`, and optional Gemini/OpenAI keys.
2. **Normalized Job Schema (`app/schemas/job.py`)** — Pydantic `JobPosting` preserving `source`, `source_job_id`, raw audit fields, and separating `salary_is_predicted` from `salary_is_disclosed`.
3. **Multi-Provider Interface & Adzuna Client (`app/services/job_providers/`)** — `JobProvider` ABC and async `AdzunaJobProvider` with pagination, timeouts, fail-fast auth errors, bounded backoff, HTTP-client single-request enforcement, and secret redaction.
4. **Job Quality, Relevance, Duplicate & Trust Engine (`app/quality/`)** — Provenance, offline URL checks, content/salary/freshness validation, conservative post-fetch role and location relevance filtering (`relevance_checks.py`), cross-provider duplicate clustering, transparent risk scoring, and separate per-metric `AnalysisEligibility` (demand, salary, skills).
5. **LangGraph Orchestration & Checkpointing (`app/graph/`, `app/nodes/`, `app/runner.py`)** — `StateGraph` with `CheckpointerManager` (`PostgresSaver` when `DATABASE_URL` is configured, `MemorySaver` in-memory fallback locally/on free-tier Render), `thread_id`-scoped `interrupt()` / `Command(resume=...)`, constraint-preserving `SearchPlan`, bounded retries (`<= 2`), `analyse_market`, and `generate_brief`.
6. **LangChain `@tool` & Multi-Provider Model Binding (`app/tools/jobs_search.py`, `app/services/llm/`)** — `@tool("search_jobs")` with `SearchJobsInput`, `bind_jobs_tools()` calling `model.bind_tools(tools)` for Groq (default), Gemini, or OpenAI, bounded `JobSearchToolExecutor`, and `fetch_execution_mode` (`direct_provider` | `llm_tool_calling`).
7. **Deterministic Market Analytics Engine (`app/analytics/`)** — LLM-independent Python calculations for demand, currency/period-isolated salary statistics, word-boundary skill extraction (`DEFAULT_SKILL_CATALOG`), conservative employer concentration, timezone-aware recency buckets, and chunked 200+ posting aggregation producing `MarketAnalyticsResult`.
8. **Talent Market Brief, Retrieval Coverage & Rendering (`app/briefing/`, `app/schemas/output.py`, `app/services/report_renderer.py`)** — Pydantic `TalentMarketBrief`, calibrated `LOW`/`MODERATE`/`HIGH` confidence rubric (small-sample caps, missing salary, API coverage), `HiringOutlookSection` (`Favourable` / `Competitive` / `Hard to fill`), explicit retrieval-coverage tracking (provider total matches vs. retrieved vs. relevant retained), evidence traceability IDs, optional validated Groq narrative prose with deterministic fallback, and consistent JSON + Markdown renderers.
9. **Unified CLI, Offline/Live Modes & Safe Report Export (`app/__main__.py`, `app/cli/`)** — `python -m app` (`check`, `run`, `sample`, `samples`), interactive HITL terminal pause/resume, strict offline mock vs. explicit live opt-in, collision-safe UTF-8 export into `outputs/reports/`, and structured exit codes.
10. **FastAPI Web Interface & Render Deployment (`app/web/`, `render.yaml`)** — Responsive browser UI (`/`), `/health` & `/api/health` readiness probes, `/api/runs`, `/api/runs/{thread_id}/resume`, explicit country & currency selection, JSON/Markdown downloads, live API safety guards, and Render web service Blueprint.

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

### Offline vs. Live Web Execution & Operational Safeguards
- **Offline mode (safe default everywhere):** `APP_ALLOW_LIVE` defaults to `false`. The CLI (`python -m app run ...`) and Web UI (`Offline Mode`) use `OfflineMockJobProvider` with zero network calls and clearly label reports `Mock offline provider data` (`is_synthetic_data: true`).
- **Live mode & quota safeguards:** When `APP_ALLOW_LIVE=true` and `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `LLM_PROVIDER=groq`, `GROQ_API_KEY`, and `GROQ_MODEL` are configured in `.env` (locally) or Render secret environment variables, selecting **Live Mode** invokes Groq tool calling (`@tool search_jobs` -> `AdzunaJobProvider`), targeting **25 unique eligible postings** within a **50 raw posting cap**, up to **3 search attempts** (`1` initial + `2` broadening retries), a sliding-window rate limiter, and an HTTP request budget (`MAX_HTTP_REQUESTS=5` by default, or hard-capped at `1` if `LIVE_ENFORCE_SINGLE_HTTP_REQUEST=true`). Reports are marked `Real Adzuna API data` (`is_synthetic_data: false`).
- **Checkpointing & Render free-tier note:** When `DATABASE_URL` is unset, `CheckpointerManager` uses `MemorySaver` in-memory checkpoints. On Render free-tier deployments without external PostgreSQL, service restarts or cold sleep clear in-memory `thread_id` state, so paused HITL runs should be resumed in the same live instance session.

## Retrieval Strategy and Evidence Limits

The Talent Market Scout Agent balances **evidence depth** (aiming for at least **25 unique, relevant, eligible postings**) against **API quota protection** and **honest reporting**:

1. **Target Eligible Unique Postings (`TARGET_POSTING_COUNT=25`):** Each market research run targets **25 unique postings** that survive duplicate removal, role/location relevance filtering, and quality checks. Once 25 eligible postings are collected, retrieval stops early rather than making extra calls.
2. **Maximum Raw Postings Cap (`MAX_RAW_POSTINGS=50`):** Retrieval pulls at most **50 raw postings** across all pages and retries so duplicate removal and conservative filtering have headroom without uncontrolled API usage.
3. **Search Attempts & Broadening Retries (`MAX_SEARCH_ATTEMPTS=3`, `MAX_SEARCH_RETRIES=2`):** Every run begins with `1` initial search using the primary role and location. Only if eligible postings remain below `25` (and raw/HTTP budgets remain) does the graph execute up to `2` additional broadening retries using constrained title variants or subsequent pages.
4. **Pagination (`ADZUNA_RESULTS_PER_PAGE=50`, `ADZUNA_MAX_PAGES=5`, `PUBLIC_LIVE_MAX_RESULTS=25`):** Single pages respect the configured per-page limit (`25` per page in public live web runs by default), and pagination advances only while raw postings are below `MAX_RAW_POSTINGS`, pages are within `ADZUNA_MAX_PAGES`, and HTTP budget remains.
5. **HTTP Request Budget (`MAX_HTTP_REQUESTS=5`, `LIVE_ENFORCE_SINGLE_HTTP_REQUEST=false`):** One shared `OutboundHttpRequestBudget` applies across initial search, pagination, query variants, broadening retries, and LLM tool calls (`search_jobs`). Every outbound Adzuna HTTP `GET` attempt—including retries, HTTP 429s, and timeouts—consumes one budget unit before network I/O. When `LIVE_ENFORCE_SINGLE_HTTP_REQUEST=true`, the budget overrides to `1` outbound GET per run.
6. **Cross-Page & Cross-Retry Deduplication:** Postings are deduplicated in `deduplicate_and_quality` across pages, variants, retries, and tool calls—preferring stable `(source, source_job_id)` pairs, canonical URLs, and `(title, company, location)` + description similarity. Items lacking a provider `id` receive a safe deterministic `missing-id-<hash>` fallback identity so unrelated missing-ID postings never merge while exact URL/content duplicates still collapse.
7. **Post-Fetch Role & Location Relevance Filtering (`app/quality/relevance_checks.py`):** Postings with unrelated titles or mismatched geography are excluded from eligible cohorts before checking whether the 25-posting target was reached.
8. **Analysis Batching (`ANALYSIS_BATCH_SIZE=200`):** `MarketAnalyticsEngine` defaults `chunk_size` to `200`, processing larger datasets (e.g., 201, 225, 450 postings) across multiple associative batches without truncating above 200 and counting each catalogued skill at most once per posting.
9. **Partial Retrieval & Stop Reasons:** When fewer than 25 eligible postings are retained (e.g., due to relevance/duplicate exclusions, raw cap 50, retry limit, HTTP budget exhaustion, `LIVE_ENFORCE_SINGLE_HTTP_REQUEST=true`, 0 results, or provider errors), the agent never fabricates postings. API responses (`RunStateResponse`), JSON (`ReportMetadata`, `RunNotesSection`), Markdown reports, and the Web UI consistently report `target_eligible_postings`, raw/deduplicated/eligible counts, exclusion counts, `is_partial_retrieval`, `target_reached`, and the exact `retrieval_stop_reason`.
10. **Salary & Confidence Limitations:** Salary benchmarks include only valid employer-disclosed compensation grouped separately by currency and pay period (excluding provider-predicted/zero/invalid salaries without silent FX conversion); missing salary never excludes a posting from demand or skills. Confidence (`LOW`/`MODERATE`/`HIGH`) caps small samples (`<= 5` or `< 10` with zero disclosed salaries) at `LOW` and prevents `< 25` eligible samples or partial coverage from reaching `HIGH`.
11. **Rate Limits & Provider Errors (HTTP 429 / Auth / Network):** Auth failures (`401`/`403`) fail fast without retrying; `429` rate limits and timeouts use bounded backoff only while within the HTTP budget; if a later page fails or hits budget after page 1 succeeded, already-retrieved postings are preserved with a warning rather than silently falling back to synthetic mock data.

### Configuration Reference

| Variable | Default | Purpose |
|---|---:|---|
| `TARGET_POSTING_COUNT` | `25` | Target unique, relevant, eligible postings per run |
| `MIN_SUFFICIENT_POSTINGS` | `25` | Legacy alias aligned with `TARGET_POSTING_COUNT` |
| `MAX_RAW_POSTINGS` | `50` | Maximum raw postings fetched across pages and retries |
| `MAX_SEARCH_ATTEMPTS` | `3` | Total search iterations (`1` initial + up to `2` retries) |
| `MAX_SEARCH_RETRIES` | `2` | Maximum broadening retries after the initial search |
| `MAX_HTTP_REQUESTS` | `5` | Maximum outbound Adzuna HTTP GET requests per run |
| `PUBLIC_LIVE_MAX_RESULTS` | `25` | Per-request result cap exposed in public live web UI |
| `ADZUNA_RESULTS_PER_PAGE` | `50` | Maximum provider page size supported by client config |
| `ADZUNA_MAX_PAGES` | `5` | Maximum provider pages allowed per query |
| `ANALYSIS_BATCH_SIZE` | `200` | Chunk size for deterministic market analytics |
| `LIVE_ENFORCE_SINGLE_HTTP_REQUEST` | `false` | When `true`, strictly overrides `MAX_HTTP_REQUESTS` to `1` |

**Example — Distinguishing the Four Retrieval Limits:**
Suppose `TARGET_POSTING_COUNT=25`, `MAX_RAW_POSTINGS=50`, `MAX_HTTP_REQUESTS=5`, and `MAX_SEARCH_RETRIES=2`:
- Page 1 returns `25` raw postings (`1` HTTP GET). After deduplication and relevance filtering, `19` eligible postings remain (`< 25` target).
- Retry 1 (`search_attempt=2`) fetches up to `25` more raw postings (`2` total HTTP GETs, `50` cumulative raw postings). If `26` unique eligible postings now pass checks, **target `25` is reached** and retrieval stops even though `1` retry and `3` HTTP GETs remain unused.
- Conversely, if after `2` broadening retries or `5` HTTP GETs (or `1` GET when `LIVE_ENFORCE_SINGLE_HTTP_REQUEST=true`) only `18` eligible postings remain, retrieval stops immediately and reports `target_reached: false` with the exact `retrieval_stop_reason`.

```powershell
# In local .env (never commit .env):
# ADZUNA_APP_ID=<your Adzuna app id>
# ADZUNA_APP_KEY=<your Adzuna app key>
# LLM_PROVIDER=groq
# GROQ_API_KEY=<your Groq API key>
# GROQ_MODEL=openai/gpt-oss-120b
# APP_ALLOW_LIVE=false                 # set true locally only when running controlled live tests
# TARGET_POSTING_COUNT=25
# MAX_RAW_POSTINGS=50
# MAX_SEARCH_ATTEMPTS=3
# MAX_SEARCH_RETRIES=2
# MAX_HTTP_REQUESTS=5
# PUBLIC_LIVE_MAX_RESULTS=25
# ANALYSIS_BATCH_SIZE=200
# LIVE_ENFORCE_SINGLE_HTTP_REQUEST=false

python -m compileall -q app tests scripts
python -m pytest -q
python -m app --help
python -m app check
python -m app run --role "Data Analyst" --location "Bengaluru" --country "in" --output-dir outputs/reports
python -m app samples
uvicorn app.web.app:app --reload --port 8000
python scripts/check_env.py
python scripts/run_agent.py
python scripts/demo_analytics.py
python scripts/demo_market_brief.py
```

## Security & Integrity Rules

- Never commit `.env`, API credentials, or confidential assessment PDFs.
- Never scrape arbitrary websites against their terms; use authorized public APIs only.
- Never fabricate job postings, test results, or market statistics.
