# Talent Market Scout Agent — CLI Usage Guide

## 1. Quick Start (Windows PowerShell)

The unified CLI entrypoint is `python -m app` (`app/__main__.py` -> `app/cli/main.py`).

### Display Help
```powershell
python -m app --help
python -m app run --help
```

### Check Environment & Credentials Safely
Displays Python version and **boolean** credential status (`True`/`False`) only—never prints API keys or tokens:
```powershell
python -m app check
```

---

## 2. Running a Hiring Request (`python -m app run`)

By default, `python -m app run` uses **offline mode** (`OfflineMockJobProvider`), making **zero network or paid API calls** and clearly marking all reports as `"Mock offline provider data"`.

### Offline Run Example (Safe Repeatable Default)
```powershell
python -m app run --role "Data Analyst" --location "Bengaluru" --country "in" --work-mode hybrid --days-back 30 --max-results 10 --output-dir outputs/reports
```

### Supported `run` Options
- `--role` (required): Target job title (e.g., `"Data Analyst"`).
- `--location`: City, state, or region (e.g., `"Bengaluru"` or `"Texas"`).
- `--country`: 2-letter Adzuna country code (`in`, `us`, `gb`, etc.).
- `--work-mode`: `onsite`, `hybrid`, or `remote`.
- `--employment-type`: `full_time`, `part_time`, `contract`, or `permanent`.
- `--seniority`: Optional seniority filter (e.g., `Senior`).
- `--currency`: Preferred currency label (e.g., `INR`, `USD`).
- `--days-back`: Posting age window in days (`1–365`, default `30`).
- `--max-results`: Results per page (`1–50`, default `30`).
- `--mode`: `offline` (default) or `live` (explicit opt-in).
- `--provider-mode`: `direct_provider` (default) or `llm_tool_calling` (uses Groq tool binding in live mode).
- `--use-llm-narrative`: Enable optional Groq narrative prose in live mode (falls back automatically to deterministic templates on any error or unsupported claim).
- `--output-dir`: Destination folder for exported files (default: `outputs/reports`, ignored by Git).
- `--export-format`: `both` (default), `json`, `markdown`, or `none`.

---

## 3. Running Sample Scenarios (`sample` and `samples`)

Sample definitions live in `samples/sample_requests.json`:

1. **`clear_data_analyst`** — Clear request (`Data Analyst` in `Bengaluru, India`). Skips clarification interrupt and executes `Search -> Quality -> Analytics -> Brief`.
2. **`ambiguous_engineer_texas`** — Ambiguous request (`Engineer` in `Texas`). Triggers LangGraph `interrupt()`, prompts for clarification, resumes the **same `thread_id`**, preserves `Texas`, and finishes Analytics + Brief.

### Run One Sample Interactively
```powershell
python -m app sample --name clear_data_analyst
python -m app sample --name ambiguous_engineer_texas
```

### Run the Offline Sample Suite
```powershell
python -m app samples
# Or run all 5 sample_requests.json definitions:
python -m app samples --all
# Or prompt manually during ambiguous scenarios:
python -m app samples --interactive
```

---

## 4. Human-in-the-Loop (HITL) Interaction

When a request is ambiguous (such as `--role "Engineer" --location "Texas"`), LangGraph suspends execution with `interrupt()` and persists state (`MemorySaver` locally, or PostgreSQL `PostgresSaver` in the FastAPI deployment via [Render Deployment Guide](DEPLOYMENT_RENDER.md)) under a unique `thread_id`. The CLI displays the preserved constraints and each question in plain English, reads your answer via terminal input, and resumes the **same** checkpointed `thread_id` via `Command(resume=...)`. Pressing `Ctrl+C` or `EOF` aborts safely with exit code `4`.

### Web Server Equivalent
To test the responsive FastAPI web UI locally:
```powershell
uvicorn app.web.app:app --reload --port 8000
```

---

## 5. Offline vs. Live Execution Modes

- **Offline (`--mode offline`, default):** Uses `OfflineMockJobProvider` (`mock_offline_provider`). Zero Adzuna or Groq API quota is consumed. Output metadata marks `is_synthetic_data: true` and `Mock offline provider data`.
- **Live (`--mode live`, explicit opt-in):** Uses `AdzunaJobProvider` (and optionally Groq for `--provider-mode llm_tool_calling` or `--use-llm-narrative`). Never falls back silently to mock data. Output metadata records `data_source: "adzuna"` (`Real Adzuna API data`).

### Live Execution Example (Requires `.env` Credentials)
```powershell
python -m app run --role "Data Analyst" --location "Bengaluru" --country "in" --mode live --provider-mode llm_tool_calling --output-dir outputs/live_reports
```

---

## 6. Report Export & Collision Protection

- Reports are exported as UTF-8 `.json` and/or `.md` under `outputs/reports/` by default (`outputs/` is excluded in `.gitignore`).
- Missing directories are created automatically.
- Unique filenames (`brief_<role>_<location>_<utc_timestamp>_<run_id>.[json|md]`) and exclusive creation (`_v2`, `_v3` suffixes if needed) guarantee existing reports are never accidentally overwritten.

---

## 7. Exit Codes & Common Errors

| Exit Code | Meaning | Typical Cause & Resolution |
| :---: | :--- | :--- |
| `0` | Success | Workflow completed and any requested reports exported cleanly. |
| `1` | Unexpected Error / Sample Failure | Internal error or sample verification mismatch. |
| `2` | Invalid Input / Missing Live Config | Invalid CLI flags (`--days-back`, `--country`), unknown `--name`, or missing `ADZUNA_*` / `GROQ_API_KEY` in `.env` for `--mode live`. |
| `3` | Live Provider / API Error | Adzuna HTTP 401/429/network failure during live retrieval. |
| `4` | HITL Interrupted | Terminal EOF/`Ctrl+C` during clarification or clarification attempt limit reached. |
| `5` | Export Write Error | Read-only or blocked `--output-dir` (in-memory brief & console summary are still preserved). |
