# LangChain Jobs Tool & Model Binding Guide

This guide explains how the **Talent Market Scout Agent** exposes its job-search API as a LangChain `@tool`, binds it to **Groq** (default), **Google Gemini** (optional), or **OpenAI** (optional) using `model.bind_tools(tools)`, and executes real tool-call turns safely.

---

## 1. End-to-End Sequence Diagram

```mermaid
sequenceDiagram
    participant Caller as Runner / LangGraph Node
    participant Exec as JobSearchToolExecutor
    participant LLM as Bound Chat Model (Groq / Gemini / OpenAI)
    participant Tool as @tool search_jobs (SearchJobsInput)
    participant Prov as JobProvider (AdzunaJobProvider)

    Caller->>Exec: run(prompt, search_context)
    Exec->>LLM: invoke([SystemMessage, HumanMessage])
    LLM-->>Exec: AIMessage(tool_calls=[{name: "search_jobs", args: {...}}])
    Exec->>Tool: invoke(validated args)
    Tool->>Prov: search(JobSearchQuery)
    Prov-->>Tool: JobSearchResult(postings, total_results)
    Tool-->>Exec: SearchJobsToolOutput JSON
    Exec->>LLM: invoke([..., AIMessage, ToolMessage(content=JSON)])
    LLM-->>Exec: AIMessage(final summary response)
    Exec-->>Caller: ToolCallExecutionResult(postings, errors, status)
```

---

## 2. Plain-Language Concepts (Interview Reference)

1. **What is a LangChain tool?**
   A Python function wrapped with `@tool` (`langchain_core.tools.tool`) and a Pydantic `args_schema` (`SearchJobsInput`) so any compatible chat model receives a validated JSON parameter schema.
2. **Why wrap the Jobs API with `@tool`?**
   The LLM cannot make HTTP calls directly. Wrapping `JobProvider` behind `@tool("search_jobs")` lets the model request real job searches while keeping HTTP calls, retries, and secret redaction safely inside Python.
3. **Configurable LLM Providers (`app/services/llm/client.py`):**
   - **Default (`LLM_PROVIDER=groq`):** Constructs `ChatOpenAI` pointed at Groq's OpenAI-compatible endpoint (`https://api.groq.com/openai/v1`) using `GROQ_API_KEY` and `GROQ_MODEL` (default `openai/gpt-oss-120b`).
   - **Optional Gemini (`LLM_PROVIDER=google` or `gemini`):** Constructs `ChatGoogleGenerativeAI` using `GOOGLE_API_KEY` (with `GEMINI_API_KEY` alias) and `GOOGLE_MODEL` (`gemini-2.5-flash`).
   - **Optional OpenAI (`LLM_PROVIDER=openai`):** Constructs `ChatOpenAI` using `OPENAI_API_KEY` and `LLM_MODEL` (`gpt-4o-mini`).
   - **Direct Mode (`FETCH_EXECUTION_MODE=direct_provider`):** Runs the deterministic LangGraph search path with **zero** LLM API key required.
4. **What does `model.bind_tools()` do?**
   `bind_jobs_tools()` runs `bound_model = model.bind_tools(list(tools))` (passing `tool_choice` on Round 1 when `force_first_tool_call=True`), attaching the `search_jobs` schema to the model.
5. **How does the executor execute and return tool results?**
   `JobSearchToolExecutor` checks tool names against `_tool_map`, validates args with `SearchJobsInput`, invokes `search_jobs`, collects normalized postings, and appends `ToolMessage(content=json_output, tool_call_id=call_id, name="search_jobs")` so the model can synthesize a final answer—capped at `LLM_MAX_TOOL_ROUNDS` (default `3`).
6. **How does this differ from MCP?**
   - **LangChain `@tool`** runs **in-process** inside our application and binds directly to our chat model (required by the assessment).
   - **MCP (Model Context Protocol)** is an external protocol for sharing tools across separate host applications. Keeping `JobProvider` pure Python allows an optional MCP wrapper later without replacing `@tool`.

---

## 3. Verification Status Breakdown

### Tested with Mocks (Offline, Deterministic)
- `search_jobs` schema validation, provider delegation, pagination, empty results, and redacted errors (`tests/test_jobs_tool.py`).
- Groq (`GROQ_BASE_URL`, `openai/gpt-oss-120b`, `GROQ_API_KEY`), Gemini, and OpenAI configuration, `SecretStr` masking, and `bind_tools()` (`tests/test_llm_binding.py`).
- Multi-turn Groq, Gemini, and generic mock `JobSearchToolExecutor` roundtrips, `ToolMessage` ID matching, invalid arg guards, max-round enforcement, LangGraph `llm_tool_calling` integration, and `direct_provider` no-key compatibility (`tests/test_groq_tool_calling.py`, `tests/test_gemini_tool_calling.py`, `tests/test_tool_execution.py`).

### Live API Verification Status (`2026-12-13`)
- **Adzuna Live API (`scripts/test_adzuna_live.py`):** **VERIFIED** (`LIVE_EXIT=0`, HTTP 200 OK, `636` total results, `5` real postings retrieved & validated).
- **Groq Live Verification (`scripts/test_groq_live.py`):** **VERIFIED** (`GROQ_LIVE_EXIT=0`, `openai/gpt-oss-120b` at `https://api.groq.com/openai/v1` — Part 1 tool-calling roundtrip returned 3 real Adzuna postings + final Groq summary; Part 2 full LangGraph `llm_tool_calling` workflow completed with `Eligible counts: {'demand': 3, 'salary': 0, 'skills': 3}`).
- **Google Gemini Live Verification (`scripts/test_gemini_live.py`):** **BLOCKED** (`GEMINI_LIVE_EXIT=2` — `GOOGLE_API_KEY` / `GEMINI_API_KEY` not set in local `.env`).
- **OpenAI Live Verification (`scripts/test_openai_live.py`):** **BLOCKED** (`OPENAI_LIVE_EXIT=1` — HTTP 429 `insufficient_quota` / `credit_balance_exhausted`).
