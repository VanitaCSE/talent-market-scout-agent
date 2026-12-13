# API Verification Log — Adzuna, Groq, Google Gemini & OpenAI

## 1. Adzuna Job Search API (VERIFIED)

| Field | Value |
| :--- | :--- |
| **Verification Date** | 2026-12-13 |
| **Provider** | Adzuna (`GET https://api.adzuna.com/v1/api/jobs/in/search/1`) |
| **Local `.env` Present** | Yes (`Test-Path .env == True`, excluded by `.gitignore`) |
| **Credentials Configured** | Yes (`ADZUNA_APP_ID` and `ADZUNA_APP_KEY` loaded via `SecretStr`, never printed) |
| **Standalone Live Check** | HTTP 200 OK (`scripts/test_adzuna_live.py`, `LIVE_EXIT=0`, `636` total results, `5` postings retrieved) |
| **Mocked Unit Verification** | 8/8 mocked tests in `tests/test_adzuna_provider.py` PASS (`httpx.MockTransport`) |

---

## 2. Groq Live Verification (VERIFIED — `openai/gpt-oss-120b`)

| Field | Value |
| :--- | :--- |
| **Verification Date** | 2026-12-13 |
| **Provider / Endpoint / Model** | `groq` (`ChatOpenAI` with `base_url="https://api.groq.com/openai/v1"`) / `openai/gpt-oss-120b` |
| **Credentials Configured** | Yes (`GROQ_API_KEY` in local `.env`, `LLM_PROVIDER=groq`) |
| **Part 1 — Live Tool-Calling Executor** | **PASS** (`Rounds executed: 2`, `status="completed"`, requested `search_jobs` with `job_role='Data Analyst'`, `location='Bengaluru'`, `country='in'`, `results_per_page=3`; Adzuna returned 3 real postings; `ToolMessage` returned; Groq produced final summary) |
| **Part 2 — Live LangGraph Workflow (`llm_tool_calling`)** | **PASS** (`Thread ID: live-groq-graph-smoke`, `Runner status: completed`, `Workflow status: completed`, `Search attempts: 1`, `Preserved location: Bengaluru, India`, `Retrieved postings: 3`, `Eligible counts: {'demand': 3, 'salary': 0, 'skills': 3}`) |
| **Exit Code** | `GROQ_LIVE_EXIT=0` (`LIVE GROQ + ADZUNA + LANGGRAPH TEST: PASS`) |
| **Mocked Groq Verification** | 4/4 mocked tests in `tests/test_groq_tool_calling.py` + Groq binding tests in `tests/test_llm_binding.py` PASS |

---

## 3. Optional Providers Status (Unchanged)

- **Google Gemini (`scripts/test_gemini_live.py`):** **BLOCKED** (no `GOOGLE_API_KEY` / `GEMINI_API_KEY` in `.env`; mocked tests PASS).
- **OpenAI (`scripts/test_openai_live.py`):** **BLOCKED** by OpenAI billing quota (`HTTP 429 insufficient_quota / credit_balance_exhausted`).
