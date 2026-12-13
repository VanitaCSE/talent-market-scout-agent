# Render Deployment Guide — Talent Market Scout Agent

This guide explains how to deploy the **FastAPI Web Interface + LangGraph Agent** to Render safely without exposing secrets or exhausting external API quotas.

---

## 1. Service Configuration (`render.yaml`)

- **Runtime:** Python `3.11.5` (`PYTHON_VERSION=3.11.5`)
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn app.web.app:app --host 0.0.0.0 --port $PORT`
- **Health Check Path:** `/health` (returns `{"status": "ok"}` with zero external calls)
- **Readiness Endpoint:** `/api/health` (returns boolean readiness for PostgreSQL, live flag, Adzuna, and Groq without printing secret values)

---

## 2. Step-by-Step Deployment on Render

### Step 1: Connect GitHub Repository
1. Ensure `.env`, `.env.*`, `outputs/`, and any confidential `*.pdf` files remain excluded by `.gitignore` before pushing your repository to GitHub.
2. In the Render Dashboard, choose **New + -> Web Service** (or **Blueprint** using `render.yaml`) and connect your GitHub repository.

### Step 2: Configure Build, Start & Health Check
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn app.web.app:app --host 0.0.0.0 --port $PORT`
- **Health Check Path:** `/health`

### Step 3: Set Up PostgreSQL for Durable HITL Checkpointing
Render free-tier web containers use **ephemeral local filesystems** and spin down during idle cold starts—local SQLite files or `MemorySaver` lose interrupted HITL threads on restart.
1. In Render, create a **PostgreSQL** instance (free or managed).
2. Copy the **Internal Database URL** (or External Database URL for external connections) and add it to the Web Service environment as **`DATABASE_URL`** (marked secret).
3. Set **`REQUIRE_DURABLE_CHECKPOINTER=true`** once `DATABASE_URL` is attached so the application fails fast on startup if PostgreSQL is unreachable rather than silently degrading to `MemorySaver`.
4. On FastAPI startup (`CheckpointerManager.startup()`), the app normalizes `postgres://` to `postgresql://`, opens a `psycopg_pool.ConnectionPool` (`autocommit=True, prepare_threshold=0`), instantiates `PostgresSaver(conn=pool)`, and runs `saver.setup()` idempotently.

### Step 4: Configure Environment Variables & Secrets in Render Dashboard
Never commit credentials into `render.yaml` or source code. Add secrets under **Environment -> Secret Files / Env Vars**:

| Variable | Recommended Value | Secret? | Notes |
| :--- | :--- | :---: | :--- |
| `PYTHON_VERSION` | `3.11.5` | No | Matches tested runtime |
| `APP_ALLOW_LIVE` | `false` | No | **Keep `false`** until controlled live testing is desired |
| `PUBLIC_LIVE_MAX_RESULTS` | `10` | No | Caps postings fetched per public live web request |
| `LIVE_RATE_LIMIT_MAX_REQUESTS` | `10` | No | Max live API runs inside the sliding window |
| `LIVE_RATE_LIMIT_WINDOW_SECONDS` | `60` | No | Sliding window duration in seconds |
| `LLM_PROVIDER` | `groq` | No | Active LLM provider for tool calling / optional narrative |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | No | Verified tool-calling model |
| `FETCH_EXECUTION_MODE` | `direct_provider` | No | Or `llm_tool_calling` when Groq quota is enabled |
| `REQUIRE_DURABLE_CHECKPOINTER` | `true` (with Postgres) | No | Set `false` only for temporary in-memory testing |
| `DATABASE_URL` | `<Render Postgres URL>` | **Yes** | Required for restart-safe `thread_id` resume |
| `ADZUNA_APP_ID` | `<your Adzuna App ID>` | **Yes** | Only needed when `APP_ALLOW_LIVE=true` |
| `ADZUNA_APP_KEY` | `<your Adzuna App Key>` | **Yes** | Only needed when `APP_ALLOW_LIVE=true` |
| `GROQ_API_KEY` | `<your Groq API Key>` | **Yes** | Needed for Groq tool calling / optional narrative |

---

## 3. Enabling vs. Disabling Live API Mode (Groq + Adzuna)

### How Live Web Mode Works Together
When **Live Mode** is enabled and selected in the web UI (`mode="live"`):
1. FastAPI checks `APP_ALLOW_LIVE=true`, server-side Adzuna + Groq readiness (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `LLM_PROVIDER=groq`, `GROQ_API_KEY`), result cap (`PUBLIC_LIVE_MAX_RESULTS`), and the sliding-window rate limiter (`LIVE_RATE_LIMIT_MAX_REQUESTS` / `LIVE_RATE_LIMIT_WINDOW_SECONDS`).
2. `POST /api/runs` routes live runs through LangGraph `llm_tool_calling` mode: Groq (`GROQ_MODEL`, default `openai/gpt-oss-120b`) calls the LangChain `@tool("search_jobs")`, which invokes `AdzunaJobProvider`, normalizes real postings, and runs quality, deduplication, analytics, `HiringOutlookSection`, and `TalentMarketBrief` generation.
3. The UI distinguishes **Live Real Market Data** (`is_synthetic_data: false`, `actual_provider: "adzuna"`) from **Offline Demonstration Data** (`is_synthetic_data: true`, `actual_provider: "mock_offline_provider"`). Live failures never fall back silently to mock postings.

### Why Render Live Mode Remains Disabled by Default
To protect shared free-tier Adzuna & Groq quotas on a public Render URL, `render.yaml` keeps **`APP_ALLOW_LIVE=false`**:
1. `GET /api/health` reports `app_allow_live: false`, the web UI disables Live Mode selection automatically, and any `POST /api/runs` requesting `"mode": "live"` returns **HTTP `403`**.
2. Startup and `/health` / `/api/health` never call Adzuna or Groq.

### Enabling Live Web Mode Locally
Add `APP_ALLOW_LIVE=true` alongside your local `.env` credentials (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `LLM_PROVIDER=groq`, `GROQ_API_KEY`, `GROQ_MODEL`), keep requests small (`PUBLIC_LIVE_MAX_RESULTS=10`), and avoid repeated manual runs when testing quota-limited free keys.

---

## 4. First Deployment Verification Checklist

1. Open `https://<your-service>.onrender.com/health` -> expect HTTP `200` `{"status":"ok"}`.
2. Open `https://<your-service>.onrender.com/api/health` -> verify `checkpointer_backend: "postgres"` (if `DATABASE_URL` is configured) and `app_allow_live: false`.
3. Open `https://<your-service>.onrender.com/` and submit an **Offline** ambiguous request (`Role: Engineer`, `Location: Texas`):
   - Confirm LangGraph returns `requires_clarification` with clarification questions.
   - Answer with `Backend Software Engineer` and resume -> confirm `Texas` stays preserved, **Hiring Outlook** renders (`Favourable`/`Competitive`/`Hard to fill`), and both JSON and Markdown downloads succeed.

---

## 5. Free-Tier Operational Limitations

- **Cold starts:** Free Render web services sleep after ~15 minutes of inactivity; the first HTTP request after sleep takes several seconds while Uvicorn boots and connects to PostgreSQL.
- **Free PostgreSQL expiry:** Render free-tier PostgreSQL databases expire after their trial/retention period unless upgraded or backed up externally.
- **In-memory rate limiter:** `SlidingWindowRateLimiter` protects a single Uvicorn worker process; horizontal multi-instance scaling would require Redis-backed rate limiting.
