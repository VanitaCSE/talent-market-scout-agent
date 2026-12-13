# Implementation Tracker — Joveo Talent Market Scout Agent

> **Status Legend (Strictly Enforced):**
> - `NOT STARTED` — Not yet implemented (even if package directory or `__init__.py` exists).
> - `IN PROGRESS` — Currently being implemented or audited.
> - `IMPLEMENTED` — Code/documentation written, not yet verified by tests/checks.
> - `TESTED` — Automated tests executed and passing locally.
> - `VERIFIED` — End-to-end verified against acceptance criteria in this environment.

---

## 1. Foundation & Governance (Prompt 1)

| ID | Category | Requirement | Planned Phase | Verification Criteria | Current Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| F-01 | Foundation | Environment, Python, Git, and existing file audit | Prompt 1 | `python --version`, `pip --version`, `git --version`, workspace check | VERIFIED |
| F-02 | Foundation | Modular package directory layout (`app/`, `samples/`, `tests/`, `docs/`, `scripts/`) | Prompt 1 | `tests/test_foundation.py` & `scripts/check_env.py` pass | VERIFIED |
| F-03 | Foundation | Secret & confidentiality hygiene (`.gitignore`, `.env.example`, no `.env` or `*.pdf`) | Prompt 1 | `.gitignore` rules verified; zero `.pdf`/`.env` committed | VERIFIED |
| F-04 | Foundation | `requirements.txt` & `README.md` baseline | Prompt 1 | Files present and aligned with `ARCHITECTURE.md` | VERIFIED |
| F-05 | Documentation | `docs/ARCHITECTURE.md` covering graph, state, HIL, API, analysis, output, security | Prompt 1 | Matches actual structure and workflow requirements | VERIFIED |
| F-06 | Documentation | `docs/IMPLEMENTATION_TRACKER.md` with all mandatory, recommended, and stretch items | Prompt 1 | All requirements mapped with valid status tags | VERIFIED |
| F-07 | Documentation | `docs/LEARNING_NOTES.md` interview-ready explanations for all core concepts | Prompt 1 | Covers all 14 prioritized concepts cleanly | VERIFIED |

---

## 2. Mandatory Requirements (Prompts 2–10)

| ID | Category | Requirement | Planned Phase | Verification Criteria | Current Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| M-01 | Config & Schemas | `BaseSettings` config loader & `.env` validation (`app/config/settings.py`) | Prompt 2 | Unit test loads mock env vars cleanly; rejects invalid types | TESTED |
| M-02 | Config & Schemas | Typed LangGraph state schema `ScoutState` (`app/graph/state.py`) | Prompt 4 | All state fields typed and documented; compiles with `StateGraph` | TESTED |
| M-03 | Intake & Clarity | `intake_request` node parsing role, location, seniority, work mode, currency, notes (`app/nodes/intake.py`) | Prompt 4 | Unit tests verify field extraction and defaults | TESTED |
| M-04 | Intake & Clarity | `assess_clarity` node classifying clear vs. ambiguous requests (`app/nodes/clarification.py`) | Prompt 4 | Tests verify clear skips pause; ambiguous triggers 1–3 questions | TESTED |
| M-05 | Human-in-the-Loop | `clarify_request` using LangGraph `interrupt()` + `MemorySaver` + `thread_id` | Prompt 4 | Graph pauses cleanly and persists state under `thread_id` | TESTED |
| M-06 | Human-in-the-Loop | Resume same graph execution via `Command(resume=...)` and re-evaluate clarity | Prompt 4 | Integration test resumes same thread and completes workflow | TESTED |
| M-07 | Search Planning | `plan_search` node & `SearchPlan` model (`app/nodes/search_planning.py`) | Prompt 4 | Tests verify constraint preservation and plan structure | TESTED |
| M-08 | Jobs API & Tools | Public Jobs API HTTP client (`app/services/job_providers/adzuna.py`) & `JobPosting` schema (`app/schemas/job.py`) | Prompt 2 | Mocked tests (`httpx.MockTransport`) pass; live smoke test passes when `.env` creds exist | VERIFIED |
| M-08b | Jobs API & Tools | Live authenticated Adzuna smoke verification (`scripts/test_adzuna_live.py`) | Prompt 2–5 | Real authenticated request succeeds against `api.adzuna.com` (2026-12-13: 636 total, 5 retrieved, `LIVE_EXIT=0`) | VERIFIED |
| M-08c | Quality & Trust | Job posting quality, URL, duplicate, content, salary & freshness engine (`app/quality/` & `app/nodes/quality.py`) | Prompt 3–4 | Deterministic unit & graph integration tests pass | TESTED |
| M-09 | Jobs API & Tools | LangChain `@tool` (`search_jobs`), `model.bind_tools(tools)`, & `JobSearchToolExecutor` supporting Groq (default), Gemini & OpenAI (`app/tools/jobs_search.py`, `app/services/llm/`) | Prompt 5–5D | Mocked & live Groq `openai/gpt-oss-120b` tool, binding, executor & LangGraph tests pass | VERIFIED |
| M-09a | Jobs API & Tools | Live Groq tool-calling & LangGraph smoke verification (`scripts/test_groq_live.py`) | Prompt 5D | Real Groq `openai/gpt-oss-120b` `search_jobs` call + Adzuna + LangGraph pass (`GROQ_LIVE_EXIT=0`, 3 real postings) | VERIFIED |
| M-09b | Jobs API & Tools | Live Gemini tool-calling & LangGraph smoke verification (`scripts/test_gemini_live.py`) | Prompt 5C | Real Gemini `search_jobs` call + Adzuna + LangGraph pass (`GEMINI_LIVE_EXIT=2` BLOCKED — `GOOGLE_API_KEY` missing in `.env`) | NOT STARTED |
| M-09c | Jobs API & Tools | Live OpenAI tool-calling smoke verification (`scripts/test_openai_live.py`) | Prompt 5B | Blocked by OpenAI HTTP 429 `credit_balance_exhausted` (`OPENAI_LIVE_EXIT=1`) | NOT STARTED |
| M-10 | Deduplication | Duplicate removal integrated in `deduplicate_and_quality` (`app/nodes/quality.py`) | Prompt 3–4 | Integration test confirms duplicates collapse without inflation | TESTED |
| M-11 | Bounded Retry Loop | `assess_sufficiency` + `broaden_search` capped at `<= 2` retries (`app/nodes/search_control.py`) | Prompt 4 | Integration test proves loop stops at 2 retries (3 attempts total) | TESTED |
| M-12 | Analysis — Demand | Programmatic count by role/location/work mode/type & employer breakdown (`app/analytics/demand.py`, `app/analytics/employers.py`, `app/analytics/recency.py`) | Prompt 6 | Unit tests verify exact counts, employer conservation, and UTC recency boundaries | TESTED |
| M-13 | Analysis — Comp | Currency- and period-isolated median, mean, min/max, IQR (25th–75th), missing %, & predicted/invalid exclusions (`app/analytics/salary.py`) | Prompt 6 | Unit tests verify missing/predicted exclusions and strict currency/period separation | TESTED |
| M-14 | Analysis — Skills | Extensible boundary-safe skill catalog, 1-count-per-posting rule, & synonym merging (`app/analytics/skills.py`) | Prompt 6 | Unit tests verify `Postgres`/`PostgreSQL`, `k8s`/`Kubernetes` merge, and `Java` vs `JavaScript` safety | TESTED |
| M-15 | Analysis — Batching | >200 posting chunked processing & lossless associative merge without double-counting (`app/analytics/chunking.py`) | Prompt 6 | 260 synthetic postings match single-pass exact output across chunk sizes 37, 100, and 500 | TESTED |
| M-16 | Structured Output | Pydantic `TalentMarketBrief` with executive summary, demand/salary/skills/employer/recency insights, quality, evidence traceability, & recommendations (`app/schemas/output.py`, `app/briefing/generator.py`) | Prompt 7 | Unit tests verify valid output, zero/multi-currency cases, missing analytics recovery, & LLM anti-hallucination validation | TESTED |
| M-17 | Report Generation | Render validated brief into machine-readable JSON and recruiter-ready Markdown (`app/briefing/renderer.py`, `app/services/report_renderer.py`) | Prompt 7 | Tests verify JSON round-trip, Markdown tables, & synthetic fixture labelling | TESTED |
| M-18 | Graph Assembly | Full `StateGraph` compiled with conditional edges, `MemorySaver`, `analyse_market`, `generate_brief` & `TalentMarketScoutRunner` | Prompt 4 (base) / Prompt 7 (brief) | End-to-end tests cover clear, ambiguous-resumed, sparse-broadened, `analyse_market`, and `generate_brief` runs | TESTED |
| M-19 | CLI / Runner | Unified CLI (`python -m app`: `check`, `run`, `sample`, `samples`), terminal HITL loop, offline/live opt-in & safe export (`app/cli/`) | Prompt 8 | CLI tests pass (`--help`, `check`, `run`, HITL `sample`, `samples`, collision-safe export, & error exit codes) | TESTED |

---

## 3. Recommended Features

| ID | Category | Feature | Planned Phase | Verification Criteria | Current Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| R-01 | Reliability | Retry/backoff and graceful degradation on Jobs API timeouts or HTTP 429/5xx | Prompt 2 | Unit tests with `httpx.MockTransport` verify bounded retry & secret redaction | TESTED |
| R-02 | Analysis Quality | Explicit confidence rubric (`LOW`/`MODERATE`/`HIGH` based on sample size, disclosure %, exclusions, & source limits in `app/briefing/confidence.py`) | Prompt 7 | Confidence tags deterministically verified across 0, <5, 12, 30, & synthetic cohorts | TESTED |
| R-03 | Observability | Structured run notes logging exact search queries, broadening steps, and assumptions | Prompt 8 | Markdown/JSON run notes & CLI execution summary match actual trace | TESTED |
| R-04 | Developer UX | Sample request runner executing offline scenarios (`python -m app samples`) across `samples/sample_requests.json` | Prompt 8 | Both `clear_data_analyst` and `ambiguous_engineer_texas` pass all automated checks | TESTED |

---

## 4. Stretch Goals

| ID | Category | Stretch Goal | Planned Phase | Verification Criteria | Current Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| S-01 | Persistence | PostgreSQL LangGraph checkpointer (`PostgresSaver` via `CheckpointerManager` in `app/graph/checkpointer.py`) with restart-safe resume & `REQUIRE_DURABLE_CHECKPOINTER` guard | Prompt 9 | Tested with mocked `ConnectionPool`/`PostgresSaver` setup + cross-restart `MemorySaver` resume; live Render Postgres pending deployment | TESTED |
| S-02 | Multi-Currency | Configurable FX rate table for cross-currency salary normalization | Prompt 7 | Unit tests verify EUR/GBP/INR to target currency conversion & disclosure | NOT STARTED |
| S-03 | Evaluation | Automated evaluation harness verifying zero numeric hallucination vs. `market_metrics` | Prompt 10 | Eval script checks every number in brief matches deterministic engine | NOT STARTED |
