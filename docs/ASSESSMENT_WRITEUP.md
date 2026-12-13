# Joveo Talent Market Scout Agent — Technical Write-Up

## 1. Architecture and Graph / State Design

The Talent Market Scout Agent transforms a raw hiring request into a validated, evidence-backed `TalentMarketBrief` across **both a unified CLI (`python -m app`) and a FastAPI web interface (`app/web/app.py`)** backed by one shared LangGraph workflow (`app/graph/builder.py`):

```text
START -> intake_request -> assess_clarity
  ├─ ambiguous -> clarify_request [interrupt()] -> assess_clarity
  ├─ clarification_limit -> END
  └─ clear -> plan_search -> fetch_postings (direct_provider OR Groq bind_tools @tool)
                -> deduplicate_and_quality -> assess_sufficiency
                     ├─ broaden (<= 2 retries) -> broaden_search -> fetch_postings
                     └─ sufficient | retry_limit_reached -> analyse_market -> generate_brief -> END
```

All nodes exchange a strictly typed `ScoutState` (`TypedDict`) separating raw inputs, clarification tracking, constraint-preserving `SearchPlan`, normalized `JobPosting` records (`source`, `source_job_id`, separated disclosed vs. predicted salaries), per-metric quality eligibility (`demand`, `salary`, `skills`), serialized `MarketAnalyticsResult`, and final brief outputs (`talent_market_brief`, `report_json`, `report_markdown`). Credentials are isolated in `pydantic-settings` (`SecretStr`) and never stored in `ScoutState`. All quantitative calculations run deterministically in pure Python (`app/analytics/`), including chunked `200+` posting aggregation (`ChunkAccumulator`) verified identical to single-pass computation. Compensation metrics keep currencies and pay periods isolated, skills enforce word boundaries and max 1 count per posting, and every brief includes confidence-tagged `MarketInsight` items (`High`/`Medium`/`Low`), structured `RunNotesSection` (original request, questions, answers, assumptions, counts, retries, limitations), a deterministic `HiringOutlookSection` (`Favourable`, `Competitive`, or `Hard to fill` explicitly noting candidate supply is unmeasured), and subset-filtered `source:source_job_id` evidence references.

---

## 2. Human-in-the-Loop and Checkpoint Resume

When `assess_clarity` flags an ambiguous request (for example `Role: Engineer, Location: Texas`), `clarify_request` suspends graph execution cleanly using LangGraph's native **`interrupt()`** primitive—never simulating HITL via prompt loops outside the graph. Checkpoint persistence runs through `CheckpointerManager` (`app/graph/checkpointer.py`):

- **Local / Tests:** `MemorySaver` persists thread snapshots keyed by `thread_id`.
- **Deployment (`DATABASE_URL` configured):** `PostgresSaver` (`langgraph-checkpoint-postgres` over `psycopg_pool.ConnectionPool`) stores serialized checkpoints in PostgreSQL so an interrupted web run can resume with **`Command(resume=answers)`** using the **exact same `thread_id`** even after a server restart. When `REQUIRE_DURABLE_CHECKPOINTER=true`, missing `DATABASE_URL` fails startup safely instead of silently reverting to `MemorySaver`.

On resume, `_merge_answers_into_request()` preserves hard user constraints such as `location: "Texas"`, loops back through `assess_clarity` to verify specificity, and caps retry broadening at at most `2` retries.

---

## 3. Failure Modes and Honest Limitations

- **External API & Quota Risk:** Public deployments keep `APP_ALLOW_LIVE=false` by default, cap `PUBLIC_LIVE_MAX_RESULTS=10`, and apply a sliding-window rate limiter on live runs. Live Adzuna auth/timeout failures surface clean errors without fabricating jobs.
- **LLM Independence & Anti-Hallucination:** Core analytics, quality gates, confidence scoring, and hiring outlook never depend on an LLM. Optional Groq narrative assistance validates every extracted number and claim against `MarketAnalyticsResult`, automatically falling back to deterministic templates if Groq fails or hallucinates.
- **Analytical Scope Limits:** Single-aggregator queries see active API postings only (not confidential requisitions); `DEFAULT_SKILL_CATALOG` captures curated regex terms/synonyms only; and multi-currency/multi-period pay stays unmerged without a verified FX rate table.

---

## 4. What Would Be Built Next

1. **Multi-Provider Parallel Adapters & Deduplication Enrichment:** Add additional authorized providers behind `JobProvider` ABC and cross-source salary normalization with explicit timestamped FX conversion tables (`S-02`).
2. **Async Postgres Checkpointing & Redis Quota Store:** Adopt `AsyncPostgresSaver` and distributed Redis rate limiting for multi-worker horizontal web scaling.
3. **Interactive Run History & Regression Evaluation Harness:** Surface persisted thread history in the UI and automate golden-dataset hallucination evaluation across live/historical snapshots (`S-03`).
