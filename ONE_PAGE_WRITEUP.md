# Joveo Talent Market Scout Agent — Technical Write-Up

**GitHub:** [github.com/VanitaCSE/talent-market-scout-agent](https://github.com/VanitaCSE/talent-market-scout-agent) · **Live App:** [talent-market-scout-agent-8hcy.onrender.com](https://talent-market-scout-agent-8hcy.onrender.com/)

---

## 1. Architecture

Talent Market Scout Agent transforms hiring requests into validated, evidence-backed `TalentMarketBrief` reports via both a CLI (`python -m app`) and FastAPI web UI (`app/web/app.py`):

```text
Hiring Request -> intake_request -> assess_clarity
  ├─ ambiguous -> clarify_request [interrupt()] -> assess_clarity
  └─ clear -> plan_search -> fetch_postings -> deduplicate_and_quality -> assess_sufficiency
                 ├─ broaden (<= 2 retries) -> broaden_search -> fetch_postings
                 └─ sufficient | retry_limit -> analyse_market (batch=200) -> generate_brief -> END
```

- **LangGraph State & Orchestration:** `build_scout_graph()` compiles a `StateGraph(ScoutState)` (`TypedDict`) separating user constraints, clarification history, `SearchPlan`, normalized `JobPosting` records, eligibility cohorts, and analytics/brief outputs. API keys remain isolated in `pydantic-settings` (`SecretStr`).
- **Groq Tool Calling & Adzuna Retrieval:** In live web runs (`llm_tool_calling`), Groq (`openai/gpt-oss-120b` via OpenAI-compatible `ChatOpenAI`) binds `@tool("search_jobs")` (`SearchJobsInput`) via `model.bind_tools()` and executes bounded `ToolMessage` rounds (`JobSearchToolExecutor`) against `AdzunaJobProvider`. Offline runs use `OfflineMockJobProvider` in `direct_provider` mode with zero network calls.
- **Budgets, Quality, Batching & Reporting:** One shared `OutboundHttpRequestBudget` (`MAX_HTTP_REQUESTS=5`, or `1` when `LIVE_ENFORCE_SINGLE_HTTP_REQUEST=true`) bounds pages, variants, retries, and tool calls alongside `MAX_RAW_POSTINGS=50` and `TARGET_POSTING_COUNT=25`. `JobTrustAssessor` runs URL/content checks, deduplication, and relevance filtering into separate `demand`, `salary`, and `skills` cohorts. `MarketAnalyticsEngine` computes demand, currency/period-isolated salaries, word-boundary skills (once per posting), employer concentration, and recency deterministically in Python (`ANALYSIS_BATCH_SIZE=200` via `ChunkAccumulator`). Outputs render consistently to JSON, Markdown, UI diagnostics, and `source:source_job_id` evidence references.

---

## 2. Human-in-the-Loop

`evaluate_clarity()` (`app/nodes/clarification.py`) inspects role specificity (`is_role_specific`), geography, and country consistency. Ambiguous requests (e.g., `Role: Engineer, Location: Texas`) pause at `clarify_request` via native LangGraph `interrupt()`, returning 1–3 targeted questions and a `thread_id`. User answers submitted to `POST /api/runs/{thread_id}/resume` resume the **same thread** via `Command(resume=answers)`. `_merge_answers_into_request()` updates specific fields while preserving prior constraints (`location="Texas"`, `currency="USD"`), loops back through `assess_clarity` (max `3` rounds), and improves search precision before spending API budget.

**Persistence boundary:** The deployed Render service currently runs with `DATABASE_URL` unset and `REQUIRE_DURABLE_CHECKPOINTER=false`, so runtime state uses **`MemorySaver`** (`checkpointer_backend="memory"`). Checkpoints reside in process memory and **do not survive container cold starts, idle sleep, or restarts** (optional `PostgresSaver` support exists in `app/graph/checkpointer.py` when a PostgreSQL database is attached).

---

## 3. Failure Modes and Handling

- **Ambiguous/incomplete requests:** Pauses via `interrupt()`, stops cleanly at `3` clarification attempts (`clarification_limit_reached`), and logs all Q&A in `run_notes`.
- **Zero or sparse relevant postings:** Allows at most `2` constraint-preserving broadening retries (`broaden_search`), flags `is_partial_retrieval` with an explicit `retrieval_stop_reason`, and never fabricates postings or switches to mock data in live mode.
- **Duplicate postings:** Deduplicates across pages, variants, retries, and tool calls using `source_job_id` (with `missing-id-<hash>` fallback), canonical URLs, and title+company+location+description similarity; raw, deduplicated, and eligible counts stay separate.
- **Missing/inconsistent salaries:** Excludes predicted (`salary_is_predicted`) and non-positive values without cross-currency/period conversion; missing salary never excludes postings from demand or skills.
- **API errors, timeouts, 429s & budgets:** Fails fast on `401`/`403`/`400`; consumes budget before every GET on timeouts/`429` with bounded backoff; later-page errors preserve page-1 postings; `OutboundHttpRequestBudget`, `MAX_RAW_POSTINGS`, and `PUBLIC_LIVE_MAX_RESULTS` enforce hard caps cleanly.
- **Large analytics workloads:** `ANALYSIS_BATCH_SIZE=200` splits 200+ datasets across `ChunkAccumulator` batches (verified up to `450` postings offline) and raises contextual errors on batch failure.
- **Low-confidence small samples (Production Evidence):** Under the active single-request production limit (`PUBLIC_LIVE_MAX_RESULTS=5`, `1` HTTP GET), a live `AI Engineer` / `Bengaluru, Karnataka` Adzuna run retrieved `5` of `73` provider-reported matches (`1` duplicate excluded -> `4` unique eligible, `0/4` disclosed salaries), reporting **`LOW (25/100)`** confidence without inventing salary figures. *Limitation:* source-level extraction accuracy is not fully validated because briefs do not retain original full job descriptions for every extracted field or skill.
- **Restart checkpoint loss:** Interrupted `MemorySaver` threads cannot resume after Render sleep or restarts.

---

## 4. What's Next

All items below are **future roadmap work** (not active production features):

1. **Durable Checkpointing & Rate Store:** Attach Render PostgreSQL (`DATABASE_URL`, `REQUIRE_DURABLE_CHECKPOINTER=true`, `PostgresSaver`) plus Redis-backed rate limiting for restart-safe multi-worker scaling.
2. **Broader Budgeted Retrieval:** Enable `TARGET_POSTING_COUNT=25`, `MAX_RAW_POSTINGS=50`, and multi-page `MAX_HTTP_REQUESTS=5` in production within verified quota limits.
3. **Source-Level Field & Skill Verification:** Persist description evidence spans alongside extracted skills and attributes, add explicit FX/salary normalization tables, and expand beyond regex skill rules.
4. **Evaluation, Calibration & Observability:** Build labeled extraction-quality evaluation datasets, calibrate confidence across larger empirical samples, and add structured tracing and quota alerting.
