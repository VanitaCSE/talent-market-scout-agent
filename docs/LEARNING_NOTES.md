# Interview Learning Notes — Joveo Talent Market Scout Agent

This guide explains every key engineering concept in our architecture in plain, accurate language so you can explain, run, and defend each design choice during a live technical interview.

---

## 1. LangGraph `StateGraph`

- **What it means:** A `StateGraph` is a directed graph where **nodes** are Python functions that perform steps of work, **edges** define how control flows between steps, and a shared **state** object passes data from node to node.
- **Why our project needs it:** A talent market brief isn't a single LLM prompt—it needs branching decisions (pause for clarification vs. search), a bounded retry loop (broaden search if too few postings), and deterministic calculation steps mixed with LLM calls.
- **Where it will be implemented:** `app/graph/workflow.py`
- **How to explain it in the interview:**
  > "Instead of chaining prompts blindly, I modeled the scout as an explicit `StateGraph` so every decision—like pausing for clarification or retrying a sparse job search—is deterministic, inspectable, and bounded."

---

## 2. Typed State

- **What it means:** Defining the graph's shared memory using a Python `TypedDict` (or Pydantic state model) with explicit field names and types (e.g., `retry_count: int`, `deduplicated_postings: list[dict]`).
- **Why our project needs it:** Every node reads specific keys and returns only the keys it updates. Explicit typing prevents silent typo bugs, documents the data contract between nodes, and makes checkpoint snapshots readable.
- **Where it will be implemented:** `app/schemas/state.py`
- **How to explain it in the interview:**
  > "Typed state acts as the single source of truth across the graph. Any engineer can inspect `ScoutState` and immediately know what inputs, intermediate artifacts, retry counts, and outputs exist at every step."

---

## 3. Nodes and Conditional Edges

- **What it means:** **Nodes** are single-responsibility functions taking `state` and returning partial state updates. **Conditional edges** are routing functions that inspect `state` after a node finishes and return the name of the next node to run.
- **Why our project needs it:** We have two critical dynamic branches: (1) whether a hiring request is clear or needs user clarification, and (2) whether fetched postings are sufficient or need a broadened retry (up to 2 times).
- **Where it will be implemented:** Nodes in `app/nodes/`, routing functions in `app/graph/routing.py`.
- **How to explain it in the interview:**
  > "Nodes do the work, and conditional edges decide where to go next. Keeping routing logic separate from node logic makes both easy to unit-test independently."

---

## 4. `interrupt()`

- **What it means:** A LangGraph primitive that pauses graph execution mid-run inside a node, persists the current state via the checkpointer, and surfaces a payload (such as clarifying questions) back to the caller.
- **Why our project needs it:** When a hiring manager writes *"Hire a data person ASAP"*, guessing location or seniority would produce a misleading market report. `interrupt()` lets the agent pause safely without losing prior state.
- **Where it will be implemented:** `app/nodes/` (`clarify_request` node).
- **How to explain it in the interview:**
  > "`interrupt()` lets us implement true human-in-the-loop interaction without ugly while-loops or restarting from scratch. The graph freezes cleanly at that exact node until the user replies."

---

## 5. `Command(resume=...)`

- **What it means:** The LangGraph input object passed when re-invoking a paused thread so the interrupted node receives the user's answer as the return value of `interrupt()` and continues execution.
- **Why our project needs it:** After the user answers our 1–3 clarifying questions, we must resume the **exact same** workflow execution—not start a brand-new run—and re-evaluate clarity.
- **Where it will be implemented:** Graph runner / CLI / integration tests invoking `graph.invoke(Command(resume=...), config=...)`.
- **How to explain it in the interview:**
  > "When the user provides answers, `Command(resume=answers)` feeds those answers directly back into the paused `clarify_request` node on the same thread so the graph re-evaluates clarity and moves forward."

---

## 6. Checkpointing and Thread IDs

- **What it means:** A **checkpointer** (like `MemorySaver`) saves a snapshot of graph state after each step, keyed by a unique **`thread_id`** passed in `config={"configurable": {"thread_id": "..."}}`.
- **Why our project needs it:** Without a checkpointer and `thread_id`, `interrupt()` cannot remember where the run paused or what the original request was when the user comes back with answers.
- **Where it will be implemented:** Compiled in `app/graph/workflow.py` (`MemorySaver`), passed at runtime via `thread_id`.
- **How to explain it in the interview:**
  > "The `thread_id` identifies a specific hiring request session, and `MemorySaver` stores state checkpoints for that thread. That's what makes pause-and-resume deterministic and thread-safe."

---

## 7. LangChain `@tool`

- **What it means:** A Python decorator (`@tool` from `langchain_core.tools`) that wraps a regular Python function with a name, description, and typed argument schema so an LLM understands when and how to call it.
- **Why our project needs it:** The assessment specifically requires exposing the public Jobs API as a LangChain `@tool` rather than hardcoding hidden scripts detached from the agent's tool-calling interface.
- **Where it will be implemented:** `app/tools/jobs_tool.py`
- **How to explain it in the interview:**
  > "`@tool` turns our typed Jobs API search function into a self-describing schema that the model can call safely with validated arguments like `query`, `location`, and `days_back`."

---

## 8. Tool Calling

- **What it means:** Binding tools to a chat model (`model.bind_tools([...])`) so the model emits structured `tool_calls` (function name + JSON arguments), which our code executes and feeds back, rather than generating unstructured prose.
- **Why our project needs it:** The LLM translates the search plan into concrete API queries via structured tool calls, while Python executes the actual HTTP request so real job postings enter the state.
- **Where it will be implemented:** `app/nodes/` (`fetch_postings` node) using `app/tools/jobs_tool.py`.
- **How to explain it in the interview:**
  > "Tool calling separates reasoning from execution: the model proposes structured search parameters, and our Python runtime executes the real Jobs API call and stores verified postings."

---

## 9. Pydantic

- **What it means:** A Python library for defining data models using type hints that automatically validate, coerce, and serialize data at runtime.
- **Why our project needs it:** External APIs and LLM outputs are noisy. Pydantic enforces strict contracts on environment settings, normalized job postings, and the final `TalentMarketBrief`.
- **Where it will be implemented:** `app/config/settings.py` and `app/schemas/` (`posting.py`, `output.py`).
- **How to explain it in the interview:**
  > "Pydantic gives us runtime guarantees—if a hiring outlook isn't one of `Favourable`, `Competitive`, or `Hard to fill`, or if a required field is missing, validation fails immediately instead of leaking bad output."

---

## 10. Structured Output

- **What it means:** Constraining an LLM response to conform directly to a Pydantic schema (e.g., via `model.with_structured_output(TalentMarketBrief)`), rather than parsing fragile free-text strings with regex.
- **Why our project needs it:** Downstream systems and our JSON/Markdown renderers depend on predictable fields: summary, confidence-tagged insights with posting counts, recommendations, hiring outlook, and run notes.
- **Where it will be implemented:** `app/nodes/` (`generate_brief` and `validate_output`) and `app/schemas/output.py`.
- **How to explain it in the interview:**
  > "Structured output guarantees the brief matches our exact schema so the same validated Pydantic object can render both machine-readable JSON and clean Markdown."

---

## 11. API Integration

- **What it means:** Connecting to an external HTTP service cleanly using a dedicated client module (`httpx`), timeouts, status-code checks, credential injection from `.env`, and normalization into an internal schema.
- **Why our project needs it:** Real job postings come from a public Jobs API, which can have inconsistent fields, missing salaries, rate limits, or timeouts.
- **Where it will be implemented:** `app/services/jobs_client.py`
- **How to explain it in the interview:**
  > "Isolating the HTTP client in `services/jobs_client.py` keeps API-specific field quirks out of the graph and lets us swap or mock the provider cleanly in tests."

---

## 12. Data Deduplication

- **What it means:** Identifying and removing duplicate job postings before computing statistics—for example, when multiple title variants (`Backend Engineer`, `Python Developer`) return the same job listing.
- **Why our project needs it:** Without deduplication, posting counts, top employers, salary medians, and skill frequencies would be artificially inflated.
- **Where it will be implemented:** `app/utils/deduplication.py` and `app/nodes/` (`deduplicate_postings`).
- **How to explain it in the interview:**
  > "We deduplicate deterministically by canonical URL first and fallback composite fingerprints—like normalized company, title, and location—so one job never gets counted twice."

---

## 13. Salary Normalisation

- **What it means:** Converting heterogeneous salary formats (hourly, monthly, annual; single figures vs. min/max ranges; currency handling) into one comparable unit (annualized target currency) while excluding missing/invalid values.
- **Why our project needs it:** Averaging `$60/hr` directly with `$120,000/yr` produces garbage numbers. True market medians and 25th–75th percentile bands require apples-to-apples units and explicit disclosure tracking.
- **Where it will be implemented:** `app/analysis/compensation.py`
- **How to explain it in the interview:**
  > "We normalize hourly (`* 2080`) and monthly (`* 12`) rates to annual figures, exclude missing or incomparable currencies, track disclosure rate separately, and document every assumption in `run_notes`."

---

## 14. Batch Processing

- **What it means:** Splitting large datasets (>200 postings) into manageable chunks, extracting per-batch intermediate statistics, and merging them mathematically without losing evidence or double-counting.
- **Why our project needs it:** When a search returns hundreds of postings, naive prompt stuffing hits token limits and naive metric averaging (`mean of medians`) produces mathematically wrong results.
- **Where it will be implemented:** `app/analysis/batching.py`
- **How to explain it in the interview:**
  > "For >200 postings, we process in batches and merge raw sufficient statistics—normalized salary lists, posting-level unique skill counts, and date bounds—rather than averaging medians, so the merged result equals a full-dataset pass."


---

## 15. Provider Abstraction (`JobProvider` ABC)

- **What it means:** Defining an abstract Python base class (`JobProvider`) with a standard input (`JobSearchQuery`) and output (`JobSearchResult` containing `JobPosting` objects), while keeping vendor-specific HTTP details inside concrete subclasses (`AdzunaJobProvider`).
- **Why our project needs it:** Today we use Adzuna, but later we may add another authorized API (such as Jooble after verifying its API docs and terms). An abstraction lets us swap or combine providers without rewriting LangGraph nodes or analysis code.
- **Where it is implemented:** `app/services/job_providers/base.py` and `app/services/job_providers/adzuna.py`.
- **How to explain it in the interview:**
  > "Our workflow and analysis engine only talk to `JobProvider` and `JobPosting`. Adzuna's URL structure and JSON quirks stay isolated inside `AdzunaJobProvider`, so adding a second provider later is just adding one new adapter class."

---

## 16. API vs. MCP Server vs. MCP Tool vs. LangChain `@tool`

- **What it means:**
  - **API:** A remote web service (like Adzuna's REST endpoint) returning JSON over HTTP.
  - **LangChain `@tool`:** An in-process Python function wrapped with a schema so a LangChain/LangGraph chat model can call it directly via `bind_tools`.
  - **MCP Server / MCP Tool:** A standalone protocol server (Model Context Protocol) exposing standardized tools over stdio/HTTP so *any* compatible AI host (Claude Desktop, IDE agents, etc.) can discover and invoke them.
- **Why our project needs this distinction:** The Joveo assessment specifically requires exposing the Jobs API as a LangChain `@tool` bound to our model. We keep our core `JobProvider` independent of both LangChain and MCP so we fulfill the `@tool` requirement directly today while leaving the door open for an optional MCP wrapper later.
- **Where it is documented / designed:** `app/services/job_providers/` (pure provider layer) and `docs/ARCHITECTURE.md` (Section 8.5).
- **How to explain it in the interview:**
  > "An API is the vendor's HTTP interface; a LangChain `@tool` is how our in-process LangGraph agent calls that API; and an MCP server is a transport protocol for sharing tools across external clients. Keeping our `JobProvider` layer pure Python means we can expose it as a LangChain `@tool` now and optionally wrap it in an MCP server later with zero rewrite."

---

## 17. Mocked Unit Tests vs. Live API Smoke Tests

- **What it means:** **Mocked tests** (`httpx.MockTransport`) intercept HTTP calls in memory to test parsing, pagination, 401/429/5xx handling, and timeouts deterministically without network access or credentials. **Live tests** (`scripts/test_adzuna_live.py`) send real authenticated requests to `api.adzuna.com` using `.env` keys.
- **Why our project needs both:** Mocked tests run fast and reliably in CI and catch edge cases (like HTTP 429 rate limits) that are hard to trigger on demand, while live tests prove our endpoint URL, query parameters, and response mapping truly match the external server.
- **Where it is implemented:** `tests/test_adzuna_provider.py` (mocked) and `scripts/test_adzuna_live.py` (live).
- **How to explain it in the interview:**
  > "We never confuse mocked passes with live verification. `httpx.MockTransport` proves our retry, auth-fail-fast, and normalization logic deterministically, while `scripts/test_adzuna_live.py` tests real connectivity when `.env` credentials are supplied."


---

## 18. Job Quality Assessment vs. Fraud Detection

- **What it means:** Separating **data quality gaps** (missing employer/salary), **staleness** (old posting date), **duplicates** (same job across URLs/providers), and **suspicious risk signals** (requests for fees or OTPs) using transparent deterministic rules before running market analytics.
- **Why our project needs it:** Raw job feeds include incomplete or duplicate postings; rejecting every incomplete posting would destroy sample size, while trusting every posting blindly would inflate demand and contaminate salary/skill insights.
- **Where it is implemented:** `app/quality/` (`models.py`, `url_checks.py`, `duplicate_checks.py`, `content_checks.py`, `trust_assessor.py`).
- **How to explain it in the interview:**
  > "We compute separate eligibility booleans for demand, salary, and skills. A posting without salary still counts toward demand and skills, predicted salaries aren't mixed with employer-disclosed pay, and high-risk scam signals are isolated for human review rather than treated as statistically calibrated fraud probabilities."


---

## 19. How `ScoutState` Updates Work Without Erasing History

- **What it means:** LangGraph merges the dictionary returned by each node into the shared checkpointed state; nodes preserve append-only lists (`run_notes`, `search_errors`, `clarification_history`, `retrieved_postings`) by spreading existing state values (`[*existing, new_item]`).
- **Why our project needs it:** When `broaden_search` triggers a second fetch or `clarify_request` resumes a thread, we must keep prior search attempts, clarification questions/answers, and diagnostics intact for `run_notes`.
- **Where it is implemented:** `app/graph/state.py` and `app/nodes/`.
- **How to explain it in the interview:**
  > "Each node returns only the fields it updates while explicitly extending audit lists like `run_notes` and `retrieved_postings`, so retries and human-in-the-loop resumes never wipe earlier evidence."


---

## 20. `model.bind_tools()` and `ToolMessage` Loop

- **What it means:** `model.bind_tools([search_jobs])` attaches the `@tool` schema to the LLM so it can emit structured `tool_calls`; our executor validates arguments, calls `JobProvider`, and returns results inside a `ToolMessage` tied by `tool_call_id`.
- **Why our project needs it:** Keeps real HTTP job lookups in Python while letting the model participate in structured tool calling as required by the assessment.
- **Where it is implemented:** `app/tools/jobs_search.py` and `app/services/llm/` (`client.py`, `tool_executor.py`).
- **How to explain it in the interview:**
  > "We wrap `JobProvider` in `@tool('search_jobs')` with a Pydantic `SearchJobsInput` schema, call `model.bind_tools(tools)`, and run a bounded loop that executes validated tool calls and feeds `ToolMessage` results back to the model."
