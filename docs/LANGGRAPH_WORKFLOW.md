# LangGraph Workflow & Human-in-the-Loop Architecture

## 1. What LangGraph Does in This Project

LangGraph orchestrates the Talent Market Scout Agent as an explicit, checkpointed state machine (`StateGraph`). Rather than running a single fragile prompt, every stage—request intake, clarity assessment, human pause/resume, search planning, fetching, quality filtering, and bounded retries—runs as an inspectable Python node connected by typed state and deterministic routing edges.

---

## 2. Implemented Workflow Diagram (Prompt 4)

```mermaid
flowchart TD
    START([START]) --> intake_request["intake_request"]
    intake_request --> assess_clarity["assess_clarity"]

    assess_clarity -->|"ambiguous"| clarify_request["clarify_request (interrupt)"]
    clarify_request -->|"Command(resume=...)"| assess_clarity
    assess_clarity -->|"clarification_limit (max 3)"| END([END])

    assess_clarity -->|"clear"| plan_search["plan_search"]
    plan_search --> fetch_postings["fetch_postings"]
    fetch_postings --> deduplicate_and_quality["deduplicate_and_quality"]
    deduplicate_and_quality --> assess_sufficiency["assess_sufficiency"]

    assess_sufficiency -->|"broaden (retries < 2)"| broaden_search["broaden_search"]
    broaden_search --> fetch_postings

    assess_sufficiency -->|"sufficient OR retry_limit_reached"| END
```

---

## 3. Core Concepts Explained Simply

- **`StateGraph`:** A graph builder (`app/graph/builder.py`) where you register nodes, edges, and conditional routing functions, then compile with a checkpointer.
- **Typed State (`ScoutState` in `app/graph/state.py`):** A `TypedDict` defining every field passed between nodes (`original_request`, `normalized_request`, `clarification_questions`, `search_plan`, `search_attempt`, `retrieved_postings`, `eligible_postings_*`, `run_notes`, `workflow_status`, `checkpoint_metadata`). No API keys or secrets are ever stored in state.
- **Nodes (`app/nodes/`):** Pure functions taking `ScoutState` and returning partial dictionary updates while preserving prior `run_notes`, `search_errors`, and `retrieved_postings`.
- **Conditional Edges (`route_clarity`, `route_sufficiency`):** Routing functions that inspect state and select the next node cleanly.
- **`interrupt()` (`clarify_request`):** Pauses execution inside the graph when a request lacks role specificity or location/remote scope, surfacing 1–3 concise questions without blocking on `input()`.
- **Checkpointer (`MemorySaver`) & `thread_id`:** `MemorySaver` (`app/graph/checkpointer.py`) saves state snapshots keyed by `thread_id` (`{"configurable": {"thread_id": "..."}}`). Different `thread_id`s remain isolated.
- **`Command(resume=...)`:** Resumes the **exact same** paused `thread_id` (`TalentMarketScoutRunner.resume_request()`), passing human answers directly back into `clarify_request`, updating `normalized_request`, and looping to `assess_clarity` so clarity is re-verified.
- **Bounded Retries (`assess_sufficiency` + `broaden_search`):**
  - Attempt 1 = initial search.
  - Attempt 2 = retry 1 (adds meaning-preserving title variants, widens `days_back` from 30 to 60).
  - Attempt 3 = retry 2 (widens `days_back` to 90, increases `max_pages` to 4; preserves explicit city unless `allow_location_expansion=True`).
  - After attempt 3 (`max_retries=2`), the graph **stops retrying** and finishes with `workflow_status="completed_with_insufficient_data"` and an explicit caveat in `run_notes`.

---

## 4. Implementation Status Breakdown

### Implemented and Tested (Mocked / Offline)
- Typed `ScoutState`, `MemorySaver` checkpointer, compiled `StateGraph` (`app/graph/builder.py`)
- Nodes: `intake_request`, `assess_clarity`, `clarify_request`, `plan_search`, `fetch_postings`, `deduplicate_and_quality`, `assess_sufficiency`, `broaden_search`
- `TalentMarketScoutRunner` (`app/runner.py`) & CLI demo (`scripts/run_agent.py`)

### Implemented but Not Live-Verified
- Live `AdzunaJobProvider` execution inside `fetch_postings` (currently **BLOCKED** because `.env` lacks `ADZUNA_APP_ID` and `ADZUNA_APP_KEY`).

### Planned for Later Prompts
- Exposing job search as a LangChain `@tool` bound to an LLM (`Prompt 5`)
- Deterministic demand, compensation, skill, and batch analysis engine (`Prompt 6/7`)
- Pydantic `TalentMarketBrief` generation and JSON/Markdown report rendering (`Prompt 8+`)
