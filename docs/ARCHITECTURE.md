# Architecture Specification — Joveo Talent Market Scout Agent

## 1. Business Objective

The **Talent Market Scout Agent** transforms an unstructured or semi-structured hiring request (role, location, seniority, remote/on-site preference, target currency, notes) into an **evidence-backed talent market brief** grounded in real job postings.

Rather than relying on generic LLM knowledge or invented market averages, the system:

1. Clarifies ambiguous hiring inputs with a human-in-the-loop pause/resume flow.
2. Fetches real job postings through a public Jobs API wrapped as a LangChain `@tool`.
3. Deduplicates postings and deterministically calculates demand, compensation, and skill metrics.
4. Synthesizes an auditable, Pydantic-validated brief rendered as both JSON and Markdown, explicitly stating confidence levels, sample sizes, and limitations when evidence is sparse.

---

## 2. Technology Stack

| Layer | Technology | Role |
| :--- | :--- | :--- |
| **Language** | Python 3.11+ | Runtime, type annotations, standard library math/statistics |
| **Agent Orchestration** | LangGraph (`StateGraph`, `MemorySaver`, `interrupt`, `Command`) | Stateful workflow, conditional routing, human-in-the-loop pause/resume |
| **LLM & Tool Integration** | LangChain (`@tool`, `bind_tools`, `with_structured_output`) | Tool calling for job search and schema-constrained brief synthesis |
| **Data & Output Validation** | Pydantic v2 & `pydantic-settings` | Strict input/output schemas and runtime environment config |
| **HTTP Client** | `httpx` | Timeout-safe, testable public Jobs API client |
| **Testing** | `unittest` / `pytest` | Unit, state-transition, normalization, and mock-API integration tests |

---

## 3. Repository & Module Structure

### Current Codebase (Prompts 1–9)

```text
talent-market-scout-agent/
├── app/
│   ├── __init__.py
│   ├── __main__.py                    # Enables `python -m app <command>`
│   ├── runner.py                      # TalentMarketScoutRunner (start, resume & checkpoint reload)
│   ├── web/                           # FastAPI Render-ready web interface & REST API (Prompt 9)
│   │   ├── __init__.py
│   │   ├── app.py                     # FastAPI app, CheckpointerManager lifespan & API routes
│   │   ├── rate_limit.py              # SlidingWindowRateLimiter guarding public live API calls
│   │   ├── schemas.py                 # Pydantic web request/response/health models
│   │   └── templates/index.html       # Responsive HTML/JS UI for HITL & report downloads
│   ├── cli/                           # Unified CLI (Prompt 8)
│   │   ├── __init__.py
│   │   ├── main.py                    # check, run, sample, samples commands + HITL loop & exit codes
│   │   ├── offline_provider.py        # Explicit OfflineMockJobProvider (zero network/API calls)
│   │   ├── exporter.py                # Collision-safe UTF-8 JSON/Markdown exporter under outputs/
│   │   └── samples.py                 # SampleScenario loader & outcome verification checks
│   ├── analytics/                     # Deterministic market analytics engine (Prompt 6)
│   │   ├── __init__.py
│   │   ├── models.py                  # MarketAnalyticsResult & section Pydantic schemas
│   │   ├── demand.py                  # Role, location, work-mode & employment-type normalization
│   │   ├── salary.py                  # Currency/period-isolated stats & percentiles
│   │   ├── skills.py                  # Extensible regex skill catalog & 1-per-posting extraction
│   │   ├── employers.py               # Conservative employer-name cleanup
│   │   ├── recency.py                 # Timezone-aware recency bucket classification
│   │   ├── chunking.py                # Mergeable ChunkAccumulator for 200+ postings
│   │   └── engine.py                  # MarketAnalyticsEngine orchestrator
│   ├── analysis/__init__.py           # Compatibility re-exports from app.analytics
│   ├── briefing/                      # Talent Market Brief generation & rendering (Prompt 7)
│   │   ├── __init__.py
│   │   ├── confidence.py              # Transparent LOW / MODERATE / HIGH confidence rubric
│   │   ├── evidence.py                # Metric-to-posting ID evidence traceability
│   │   ├── generator.py               # Deterministic templates + validated optional Groq narrative
│   │   └── renderer.py                # Machine-readable JSON & recruiter Markdown renderers
│   ├── config/
│   │   ├── __init__.py
│   │   └── settings.py                # Pydantic BaseSettings & SecretStr config (Adzuna + LLM)
│   ├── quality/
│   │   ├── __init__.py
│   │   ├── models.py                  # JobQualityAssessment, ProvenanceRecord, AnalysisEligibility
│   │   ├── url_checks.py              # Offline URL syntax, pattern & domain mismatch checks
│   │   ├── duplicate_checks.py        # Canonical URL & cross-provider duplicate clustering
│   │   ├── content_checks.py          # Provenance, content, salary & freshness rules
│   │   └── trust_assessor.py          # Transparent scoring & per-metric eligibility engine
│   ├── graph/
│   │   ├── __init__.py
│   │   ├── state.py                   # Typed ScoutState schema (analytics_report, brief, reports)
│   │   ├── checkpointer.py            # MemorySaver checkpointer factory
│   │   └── builder.py                 # Compiled LangGraph StateGraph & conditional edges
│   ├── nodes/
│   │   ├── __init__.py
│   │   ├── intake.py                  # intake_request & free-text/dict normalizer
│   │   ├── clarification.py           # assess_clarity, route_clarity, clarify_request (interrupt)
│   │   ├── search_planning.py         # SearchPlan schema & plan_search node
│   │   ├── fetch_postings.py          # fetch_postings node (direct_provider or llm_tool_calling)
│   │   ├── quality.py                 # deduplicate_and_quality node
│   │   ├── search_control.py          # assess_sufficiency, route_sufficiency, broaden_search
│   │   ├── analytics.py               # analyse_market node (deterministic analytics integration)
│   │   └── brief.py                   # generate_brief node (brief + JSON/Markdown output)
│   ├── tools/
│   │   ├── __init__.py
│   │   └── jobs_search.py             # LangChain @tool search_jobs & SearchJobsInput schema
│   ├── schemas/
│   │   ├── __init__.py
│   │   ├── job.py                     # Normalized JobPosting Pydantic schema
│   │   └── output.py                  # TalentMarketBrief, ConfidenceAssessment & EvidenceReference
│   ├── services/
│   │   ├── __init__.py
│   │   ├── report_renderer.py         # Compatibility re-export of JSON & Markdown renderers
│   │   ├── job_providers/
│   │   │   ├── __init__.py
│   │   │   ├── base.py                # JobProvider ABC, JobSearchQuery, JobSearchResult
│   │   │   └── adzuna.py              # Async Adzuna Job Search API client
│   │   └── llm/
│   │       ├── __init__.py
│   │       ├── client.py              # build_chat_model & model.bind_tools(tools)
│   │       └── tool_executor.py       # Bounded JobSearchToolExecutor loop
│   └── utils/
│       ├── __init__.py
│       └── location.py                # Shared country-code & location inference helper
├── samples/
│   └── sample_requests.json
├── tests/                             # Foundation, provider, quality, graph, tool, analytics & brief tests
├── docs/
│   ├── ANALYTICS.md
│   ├── API_VERIFICATION.md
│   ├── ARCHITECTURE.md
│   ├── BRIEF_GENERATION.md
│   ├── IMPLEMENTATION_TRACKER.md
│   ├── JOB_QUALITY_AND_TRUST.md
│   ├── LANGCHAIN_TOOL_INTEGRATION.md
│   ├── LANGGRAPH_WORKFLOW.md
│   └── LEARNING_NOTES.md
├── scripts/
│   ├── check_env.py
│   ├── demo_analytics.py              # 260-posting deterministic fixture analytics demo
│   ├── demo_market_brief.py           # Synthetic fixture TalentMarketBrief JSON/Markdown demo
│   ├── run_agent.py                   # CLI HITL + clear-flow demonstration
│   ├── test_adzuna_live.py            # Live Adzuna smoke script (uses .env)
│   ├── test_groq_live.py              # Live Groq + Adzuna + LangGraph smoke script
│   ├── test_gemini_live.py            # Optional Gemini live smoke script
│   └── test_openai_live.py            # Optional OpenAI live smoke script
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

### Planned Application Modules (Prompts 7–10)

| Package | Planned Modules | Responsibility |
| :--- | :--- | :--- |
| `app/schemas/` | `output.py` | `TalentMarketBrief` Pydantic output models |
| `app/services/` | `report_renderer.py` | JSON + Markdown export from validated brief |
| `app/nodes/` | `brief.py`, `validate.py` | Validated brief synthesis and output validation nodes |

---

## 4. Planned LangGraph Workflow & Nodes

```mermaid
flowchart TD
    START([START]) --> intake_request["intake_request"]
    intake_request --> assess_request_clarity["assess_request_clarity"]

    assess_request_clarity -->|"Ambiguous"| clarify_request["clarify_request (interrupt)"]
    clarify_request -->|"Command(resume=...)"| assess_request_clarity

    assess_request_clarity -->|"Clear"| plan_search["plan_search"]
    plan_search --> fetch_postings["fetch_postings (@tool calling)"]
    fetch_postings --> deduplicate_postings["deduplicate_postings"]
    deduplicate_postings --> assess_posting_sufficiency["assess_posting_sufficiency"]

    assess_posting_sufficiency -->|"Too few & retries < 2"| broaden_search["broaden_search"]
    broaden_search --> fetch_postings

    assess_posting_sufficiency -->|"Enough postings OR retries >= 2"| analyse_market["analyse_market"]
    analyse_market --> generate_brief["generate_brief"]
    generate_brief --> validate_output["validate_output"]
    validate_output --> END([END])
```

### Node Responsibilities

1. **`intake_request`**: Normalizes the raw hiring request into structured fields (`job_role`, `location`, `seniority`, `work_mode`, `currency`, `notes`), initializes counters (`retry_count=0`), and records the `original_request` for run notes.
2. **`assess_request_clarity`**: Inspects the current request + any prior clarification answers. Checks if mandatory search anchors (specific role and location/remote scope, plus ambiguous seniority/work mode when needed) are present. Sets `is_request_clear` and populates `clarifying_questions` (1–3 targeted questions) if ambiguous.
3. **`clarify_request`**: Calls LangGraph `interrupt(payload)` with the `clarifying_questions`, suspending execution cleanly. When resumed with `Command(resume=...)`, appends the user's answers to `user_answers` and merges resolved values into the working request before routing back to `assess_request_clarity`.
4. **`plan_search`**: Produces a structured search plan containing primary/variant job titles, normalized location, target date window, target posting count, and ordered broadening rules.
5. **`fetch_postings`**: Invokes the LLM with the Jobs API `@tool` bound (`bind_tools`) to execute planned queries, capturing raw normalized postings and recording query metadata/errors.
6. **`deduplicate_postings`**: Removes duplicate postings across title variants and pagination using deterministic keys (canonical URL, `(company, normalized_title, location)`, and description hash) so counts and skills are never inflated.
7. **`assess_posting_sufficiency`**: Compares `len(deduplicated_postings)` against the configured sufficiency threshold (e.g., `MIN_SUFFICIENT_POSTINGS`) and checks `retry_count < MAX_SEARCH_RETRIES` (2).
8. **`broaden_search`**: Increments `retry_count`, logs the broadening assumption (e.g., expanding title variants, widening geography/remote scope, or extending date window), and updates `search_plan` for another fetch pass.
9. **`analyse_market`**: Executes the deterministic `MarketAnalyticsEngine` (demand, currency/period-isolated compensation, skills, employers, recency, and chunked 200+ aggregation) and stores JSON-serializable `analytics_report` in `ScoutState`.
10. **`generate_brief`**: Transforms `analytics_report`, quality-eligible posting IDs, and request metadata into a validated `TalentMarketBrief` (`app/briefing/generator.py`) using deterministic Python templates (or validated optional Groq prose with automatic fallback) and renders `report_json` and `report_markdown` without altering numeric facts.
11. **`validate_output`**: Validates the brief against the Pydantic `TalentMarketBrief` schema, enforces evidence-consistency checks (e.g., low-sample caveats, exact outlook enum), and renders JSON + Markdown outputs.

---

## 5. Typed State Design (`ScoutState`)

The graph uses a `TypedDict` state schema so every node reads and returns explicit, inspectable keys:

| Field | Type | Purpose |
| :--- | :--- | :--- |
| `thread_id` | `str` | Identifier for checkpointed pause/resume lifecycle |
| `raw_request` | `dict[str, Any]` | Original hiring input payload |
| `normalized_request` | `dict[str, Any]` | Working request updated after intake and user clarifications |
| `is_request_clear` | `bool` | Decision flag set by `assess_request_clarity` |
| `clarifying_questions` | `list[str]` | 1–3 targeted questions generated when ambiguous |
| `user_answers` | `list[dict[str, str]]` | Question/answer pairs collected across resume turns |
| `search_plan` | `dict[str, Any]` | Title variants, location, date range, target count, expansion strategy |
| `raw_postings` | `list[dict[str, Any]]` | Cumulative postings returned by the Jobs API `@tool` |
| `deduplicated_postings` | `list[dict[str, Any]]` | Unique postings after deduplication |
| `raw_posting_count` | `int` | Total postings fetched before deduplication |
| `deduplicated_count` | `int` | Total unique postings after deduplication |
| `retry_count` | `int` | Number of search broadening retries executed (max `2`) |
| `search_assumptions` | `list[str]` | Explicit assumptions and broadening steps taken |
| `limitations` | `list[str]` | Caveats (API failures, low disclosure rate, sparse postings) |
| `sufficiency_status` | `Literal["sufficient", "broaden", "max_retries_reached"]` | Routing outcome from `assess_posting_sufficiency` |
| `analytics_report` | `dict[str, Any] \| None` | Programmatically computed `MarketAnalyticsResult` serialized by `analyse_market` |
| `talent_market_brief` | `dict[str, Any] \| None` | Validated `TalentMarketBrief` serialized dictionary |
| `report_markdown` | `str \| None` | Human-readable Markdown rendering of the validated brief |
| `report_json` | `str \| None` | Pretty-printed JSON rendering of the validated brief |
| `errors` | `list[str]` | Non-fatal warnings or API/validation diagnostics |

---

## 6. Conditional Routing

1. **Clarification Decision** (after `assess_request_clarity`):
   - `is_request_clear == True` → `plan_search`
   - `is_request_clear == False` → `clarify_request` (which pauses via `interrupt()`, then loops back to `assess_request_clarity` upon `Command(resume=...)` so clarity is re-evaluated).
2. **Posting Sufficiency Decision** (after `assess_posting_sufficiency`):
   - `sufficiency_status == "sufficient"` → `analyse_market`
   - `sufficiency_status == "broaden"` (only when `retry_count < 2`) → `broaden_search` → `fetch_postings`
   - `sufficiency_status == "max_retries_reached"` (when `retry_count >= 2`) → `analyse_market` (with explicit low-evidence caveats appended to `limitations`).

---

## 7. Human-in-the-Loop Lifecycle

1. Caller invokes the compiled graph with `config={"configurable": {"thread_id": "<uuid>"}}`.
2. If the request is ambiguous, `clarify_request` calls `interrupt({"questions": state["clarifying_questions"]})`.
3. `MemorySaver` persists the exact state snapshot keyed by `thread_id` and returns an `__interrupt__` payload to the caller without losing intermediate state.
4. Caller displays the 1–3 questions, collects user responses, and resumes the **same** thread via `graph.invoke(Command(resume=answers), config={"configurable": {"thread_id": "<uuid>"}})`.
5. `clarify_request` receives `answers` as the return value of `interrupt()`, updates `user_answers` and `normalized_request`, and returns control to `assess_request_clarity` to verify clarity before proceeding.

---

## 8. Public Jobs API, Multi-Provider Architecture & MCP Design

### 8.1 Adzuna API Connection & Authentication (`app/services/job_providers/adzuna.py`)

- **Official Endpoint:** `GET https://api.adzuna.com/v1/api/jobs/{country}/search/{page}` (1-indexed page numbers).
- **Authentication:** `app_id` and `app_key` query parameters loaded via `pydantic-settings` (`SecretStr`) from local `.env`. Both values are masked in `repr()`/`str()` and scrubbed by `redact_sensitive_text()` from all log records and error messages.
- **Query Parameters:** `what` (keywords/title), `where` (city/region), `results_per_page` (1–50), `max_days_old` (optional age filter), `full_time=1`, `permanent=1`, and `content-type=application/json`.
- **Pagination:** Iterates `page` from `1` up to `min(query.max_pages, settings.adzuna_max_pages)`, stopping early if `results` is empty, fewer than `results_per_page` items return, or cumulative items reach the API's reported `count`.
- **Rate Limits, Timeouts & Bounded Retries:**
  - Uses explicit `httpx.Timeout` (connect + read/request timeouts).
  - `401`/`403` (`JobProviderAuthError`) and `400`/`404`/`422` (`JobProviderBadRequestError`) fail immediately without retrying.
  - `429` (`JobProviderRateLimitError`), `5xx`, and network/timeout errors (`JobProviderTransientError`) retry up to `ADZUNA_MAX_RETRIES` (default `2`) with bounded exponential backoff (`base * 2^attempt`, or `Retry-After` capped at 10s).

### 8.2 Normalized `JobPosting` Schema (`app/schemas/job.py`)

Every provider adapter maps raw vendor JSON into `JobPosting`:
- Retains `source` (e.g., `"adzuna"`), `source_job_id`, and `job_url` (`redirect_url`).
- Never invents salary data or converts missing/zero values to `0` (`<= 0` becomes `None`).
- Distinguishes `salary_is_predicted` (Adzuna ML estimate) from `salary_is_disclosed`: if `salary_is_predicted` is true, `salary_is_disclosed` stays `False`.
- Separates raw audit fields (`raw_salary_min`, `raw_salary_max`, `raw_salary_currency`, `raw_salary_period`) from future normalized slots (`normalized_salary_*`).

### 8.3 Why Authorized APIs Instead of Scraping

We exclusively use documented, authorized public job APIs (starting with Adzuna) and never scrape arbitrary job boards:
1. Scraping violates most job board Terms of Service and triggers anti-bot defenses.
2. HTML layouts break frequently; official JSON endpoints provide stable IDs, timestamps, and structured salary flags (`salary_is_predicted`).
3. API authentication and rate-limit headers make system behavior predictable and auditable.

### 8.4 Multi-Provider Abstraction (`app/services/job_providers/base.py`)

- `JobProvider` (ABC) defines `provider_name` and `async def search(query: JobSearchQuery) -> JobSearchResult`.
- Upstream callers (and the future LangChain `@tool`) depend **only** on `JobProvider`, `JobSearchQuery`, and `JobSearchResult`—never on Adzuna-specific response keys.
- **Adding a Second Provider (e.g., Jooble in the future):** After verifying official documentation, authentication requirements, regional coverage, and terms of service, a developer creates `app/services/job_providers/jooble.py` implementing `JobProvider` and maps its fields to `JobPosting(source="jooble", ...)`. Neither the analysis engine nor the future LangGraph nodes need structural changes.

### 8.5 MCP Design Review vs. Required LangChain `@tool`

| Component | What It Is | Role in This Project |
| :--- | :--- | :--- |
| **HTTP API** | Remote vendor endpoint (`api.adzuna.com`) | Raw data source accessed by `AdzunaJobProvider` |
| **Provider Service** | `JobProvider.search()` in pure Python | Framework-independent business & normalization layer |
| **LangChain `@tool`** | Python function decorated with `@tool` & bound via `model.bind_tools(...)` | **Required (Prompt 3+):** Exposes `JobProvider.search()` directly to our LangGraph model |
| **MCP Server / Tool** | Model Context Protocol server exposing tools over stdio/SSE to any MCP client | **Optional future wrapper:** Could wrap `JobProvider.search()` later without changing provider or analysis logic |

Keeping `app/services/job_providers/` completely free of LangChain and MCP dependencies ensures clean separation of concerns and avoids premature MCP dependencies.

### 8.6 Mocked vs. Live API Testing

- **Mocked unit tests (`tests/test_adzuna_provider.py`):** Use `httpx.MockTransport` to simulate deterministic HTTP 200, 401, 400, 429, 5xx, and timeout scenarios with zero network calls.
- **Live API smoke test (`scripts/test_adzuna_live.py`):** Loads real credentials from local `.env`, executes a small authenticated query against `api.adzuna.com`, and explicitly reports `BLOCKED` if credentials are absent.

---

## 9. Deterministic Market Analysis Engine

All quantitative calculations run in pure Python under `app/analytics/` (re-exported via `app/analysis/` for compatibility; full details in [ANALYTICS.md](ANALYTICS.md)) — **never** delegated to LLM estimation.

1. **Demand, Employers & Recency (`demand.py`, `employers.py`, `recency.py`)**:
   - Evaluates unique, non-duplicate, non-`HIGH`/`REVIEW_REQUIRED`, active (`stale_days=45`) postings in `eligible_for_demand` (missing salary does **not** exclude a posting).
   - Computes counts by role, location, inferred work mode (`remote`/`hybrid`/`onsite`/`unspecified`), employment type, `(role, location)` breakdown, conservative employer counts (keeping `Unknown` separate), and timezone-aware UTC recency buckets (`within_7_days`, `days_8_to_30`, `older_than_30_days`, `missing_date`, `future_dated`).
2. **Compensation (`salary.py`)**:
   - Strictly uses valid, positive, non-inverted **employer-disclosed** salaries (`salary_is_disclosed=True`, `salary_is_predicted=False`) in `eligible_for_salary`.
   - Keeps currencies and pay periods strictly isolated in separate `(currency, period)` `SalaryGroupStats` objects (`INR/annual`, `USD/annual`, `USD/hourly`, etc.) without unverified FX or hourly/monthly/annual conversions.
   - Computes `min_salary`, `max_salary`, `mean_salary`, `median_salary`, `percentile_25`, `percentile_75`, `salary_range`, and `missing_salary_pct`, retaining all valid outliers with explicit disclosure.
3. **Skills (`skills.py`)**:
   - Evaluates `eligible_for_skills` using `DEFAULT_SKILL_CATALOG` (23 boundary-safe regex rules) so variants merge cleanly (e.g., `postgres`, `postgresql` → `PostgreSQL`; `k8s`, `kubernetes` → `Kubernetes`; `Java` never matches `JavaScript`) and each skill counts **at most once per posting**.
4. **200+ Posting Chunking (`chunking.py`, `engine.py`)**:
   - Runs global duplicate clustering once, slices pairs into configurable `chunk_size` batches (`process_chunk`), and merges associative `ChunkAccumulator` objects (`merge_accumulators` with unique `seen_posting_ids` checks), verified over 260 synthetic fixture postings to match unchunked results identically.

---

## 10. Structured Output & Report Rendering

`TalentMarketBrief` (Pydantic `BaseModel` in `app/schemas/output.py`) enforces:

1. **`summary`**: 2–3 sentences grounded strictly in verified metrics.
2. **`insights`**: List of `MarketInsight` objects (`finding`, `confidence: Literal["High", "Medium", "Low"]`, `supporting_postings: int`, `evidence: str`).
3. **`recommendations`**: `HiringRecommendations` (`suggested_job_title`, `salary_band`, `top_skills`).
4. **`hiring_outlook`**: `OutlookAssessment` (`rating: Literal["Favourable", "Competitive", "Hard to fill"]`, `explanation: str` constrained to one line).
5. **`run_notes`**: `RunNotes` (`original_request`, `clarifying_questions`, `user_answers`, `search_assumptions`, `raw_posting_count`, `deduplicated_count`, `retries`, `limitations`).

`app/services/report_renderer.py` converts the validated `TalentMarketBrief` instance directly into:
- Pretty-printed **JSON** (`model_dump_json(indent=2)`).
- Clean **Markdown** report for recruiter/hiring-manager review.

---

## 11. Failure Handling & Safeguards

- **Bounded Loops**: `retry_count` is capped at `MAX_SEARCH_RETRIES = 2`; `clarify_request` tracks clarification rounds to prevent infinite human loops.
- **API Resilience**: Explicit request timeouts, HTTP status handling, and graceful fallback to caveats if an external API fails or returns zero results.
- **Evidence Guardrails**: If `deduplicated_count == 0` or salary disclosure count is too small (`< 3`), insights are automatically tagged `Low` confidence and missing metrics are reported as `"Insufficient disclosed data"` rather than fabricated.
- **Schema Validation**: Pydantic validation catches malformed LLM responses; invalid outputs trigger an explicit error/repair path rather than silently passing broken data.

---

## 12. Security & Confidentiality

- `.gitignore` excludes `.env`, `.env.*`, and `*.pdf` so neither API credentials nor the confidential Joveo assessment PDF can be committed.
- `.env.example` holds only empty credential templates.
- Logs and `run_notes` never record API keys, headers, or secret tokens.
