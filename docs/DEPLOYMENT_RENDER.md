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

### Step 3: Checkpointing — `MemorySaver` vs. Durable PostgreSQL

LangGraph uses `CheckpointerManager` (`app/graph/checkpointer.py`) to store HITL clarification and thread state (`thread_id`):

| Mode | Triggered When | Behavior & Persistence | Cold-Start / Restart Impact |
| :--- | :--- | :--- | :--- |
| **`MemorySaver` (ephemeral in-memory)** | `DATABASE_URL` is unset **and** `REQUIRE_DURABLE_CHECKPOINTER=false` | Keeps checkpoints in Python process RAM (`checkpointer_backend="memory"`). Suitable for demos and single-session runs. | **State is lost** on Render container sleep (~15 min idle), restarts, or redeploys; paused HITL threads cannot be resumed afterward. |
| **Durable PostgreSQL (`PostgresSaver`)** | `DATABASE_URL` is configured (`postgresql://` or `postgres://`) | Normalizes DSN, opens a `psycopg_pool.ConnectionPool`, instantiates `PostgresSaver`, runs `saver.setup()` idempotently, and persists every `thread_id` across restarts. | Interrupted HITL workflows survive container sleep, restarts, and rolling deploys. |
| **Strict Fail-Fast Guard (`REQUIRE_DURABLE_CHECKPOINTER=true`)** | `REQUIRE_DURABLE_CHECKPOINTER=true` | Startup **raises `CheckpointerConfigError`** if `DATABASE_URL` is missing rather than silently falling back to `MemorySaver`. | **Required for durable production deployments** where losing paused HITL state must fail loudly. Keep `false` on `render.yaml` / free-tier deployments without an attached PostgreSQL database. |

To enable durable PostgreSQL checkpointing on Render:
1. Create a Render **PostgreSQL** instance and copy its **Internal Database URL** (or External Database URL).
2. Add it to the Web Service environment as **`DATABASE_URL`** (marked secret).
3. Set **`REQUIRE_DURABLE_CHECKPOINTER=true`** so the service enforces PostgreSQL availability on startup instead of degrading silently to `MemorySaver`.

### Step 4: Configure Environment Variables & Secrets in Render Dashboard
Never commit credentials into `render.yaml` or source code. Add secrets under **Environment -> Secret Files / Env Vars**:

| Variable | Recommended Value | Secret? | Notes |
| :--- | :--- | :---: | :--- |
| `PYTHON_VERSION` | `3.11.5` | No | Matches tested runtime |
| `APP_ALLOW_LIVE` | `false` | No | **Keep `false`** by default in `render.yaml`; set `true` only for controlled live testing |
| `TARGET_POSTING_COUNT` | `25` | No | Target unique, relevant, eligible postings per run |
| `MAX_RAW_POSTINGS` | `50` | No | Hard raw-posting retrieval cap across pages and retries |
| `MAX_SEARCH_ATTEMPTS` | `3` | No | Total search iterations (`1` initial + up to `2` broadening retries) |
| `MAX_SEARCH_RETRIES` | `2` | No | Maximum broadening retries after the initial attempt |
| `MAX_HTTP_REQUESTS` | `5` | No | Shared HTTP GET budget across pages, variants, retries, and tool calls |
| `ANALYSIS_BATCH_SIZE` | `200` | No | Batch size used by deterministic `MarketAnalyticsEngine` chunking |
| `PUBLIC_LIVE_MAX_RESULTS` | `25` | No | Per-request result cap exposed in live web runs (optional lower-quota setting: `10` or `5`) |
| `LIVE_ENFORCE_SINGLE_HTTP_REQUEST` | `false` (or `true` for strict 1-GET quota lock) | No | When `true`, strictly overrides `MAX_HTTP_REQUESTS` to `1` outbound Adzuna GET per run and stops pagination/retries |
| `LIVE_RATE_LIMIT_MAX_REQUESTS` | `10` | No | Max live API runs inside the sliding window |
| `LIVE_RATE_LIMIT_WINDOW_SECONDS` | `60` | No | Sliding window duration in seconds |
| `LLM_PROVIDER` | `groq` | No | Active LLM provider for tool calling / optional narrative |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | No | Verified tool-calling model |
| `GROQ_BASE_URL` | `https://api.groq.com/openai/v1` | No | Groq OpenAI-compatible base URL |
| `FETCH_EXECUTION_MODE` | `llm_tool_calling` | No | Matches live web API behavior (`search_jobs` -> `AdzunaJobProvider`); offline mode always runs `direct_provider` |
| `REQUIRE_DURABLE_CHECKPOINTER` | `false` (set `true` once Postgres is attached) | No | Enforces `DATABASE_URL` when `true`; `false` allows `MemorySaver` when no database is attached |
| `DATABASE_URL` | `<Render Postgres URL>` | **Yes** | Optional in `render.yaml`; required for restart-safe `thread_id` resume |
| `ADZUNA_APP_ID` | `<your Adzuna App ID>` | **Yes** | Only needed when `APP_ALLOW_LIVE=true` |
| `ADZUNA_APP_KEY` | `<your Adzuna App Key>` | **Yes** | Only needed when `APP_ALLOW_LIVE=true` |
| `GROQ_API_KEY` | `<your Groq API Key>` | **Yes** | Needed for Groq tool calling / optional narrative |

---

## 3. Enabling vs. Disabling Live API Mode (Groq + Adzuna)

### How Live Web Mode Works Together
When **Live Mode** is enabled and selected in the web UI (`mode="live"`):
1. FastAPI checks `APP_ALLOW_LIVE=true`, server-side Adzuna + Groq readiness (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `LLM_PROVIDER=groq`, `GROQ_API_KEY`), result caps (`PUBLIC_LIVE_MAX_RESULTS`, `MAX_RAW_POSTINGS`), shared HTTP budget (`MAX_HTTP_REQUESTS` or `1` when `LIVE_ENFORCE_SINGLE_HTTP_REQUEST=true`), and the sliding-window rate limiter (`LIVE_RATE_LIMIT_MAX_REQUESTS` / `LIVE_RATE_LIMIT_WINDOW_SECONDS`).
2. `POST /api/runs` routes live runs according to `provider_mode` and `FETCH_EXECUTION_MODE` (defaulting live runs in `render.yaml` to `llm_tool_calling`): Groq (`GROQ_MODEL`, default `openai/gpt-oss-120b`) calls the LangChain `@tool("search_jobs")`, which invokes `AdzunaJobProvider` under the shared HTTP request budget, normalizes real postings, and runs quality, deduplication, analytics (`ANALYSIS_BATCH_SIZE=200`), `HiringOutlookSection`, and `TalentMarketBrief` generation. Offline runs (`mode="offline"`) always run deterministic `direct_provider` without LLM calls.
3. The UI distinguishes **Live Real Market Data** (`is_synthetic_data: false`, `actual_provider: "adzuna"`) from **Offline Demonstration Data** (`is_synthetic_data: true`, `actual_provider: "mock_offline_provider"`). Live failures never fall back silently to mock postings.

### Why Render Live Mode Remains Disabled by Default
To protect shared free-tier Adzuna & Groq quotas on a public Render URL, `render.yaml` keeps **`APP_ALLOW_LIVE=false`**:
1. `GET /api/health` reports `app_allow_live: false`, the web UI disables Live Mode selection automatically, and any `POST /api/runs` requesting `"mode": "live"` returns **HTTP `403`**.
2. Startup and `/health` / `/api/health` never call Adzuna or Groq.

### Enabling Live Web Mode Locally
Add `APP_ALLOW_LIVE=true` alongside your local `.env` credentials (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `LLM_PROVIDER=groq`, `GROQ_API_KEY`, `GROQ_MODEL`). Keep `PUBLIC_LIVE_MAX_RESULTS=25` (or set `PUBLIC_LIVE_MAX_RESULTS=10` and `LIVE_ENFORCE_SINGLE_HTTP_REQUEST=true` for an optional lower-quota configuration), and avoid repeated manual runs on quota-limited keys.

---

## 4. First Deployment Verification Checklist

1. Open `https://<your-service>.onrender.com/health` -> expect HTTP `200` `{"status":"ok"}`.
2. Open `https://<your-service>.onrender.com/api/health` -> verify `checkpointer_backend: "postgres"` (if `DATABASE_URL` is configured, else `"memory"`), `public_live_max_results: 25`, and `app_allow_live: false`.
3. Open `https://<your-service>.onrender.com/` and submit an **Offline** ambiguous request (`Role: Engineer`, `Location: Texas`):
   - Confirm LangGraph returns `requires_clarification` with clarification questions.
   - Answer with `Backend Software Engineer` and resume -> confirm `Texas` stays preserved, **Hiring Outlook** renders (`Favourable`/`Competitive`/`Hard to fill`), and both JSON and Markdown downloads succeed.

---

## 5. Free-Tier Operational Limitations

- **Cold starts & in-memory checkpoints:** Free Render web services sleep after ~15 minutes of inactivity; the first HTTP request after sleep takes several seconds while Uvicorn boots. Without `DATABASE_URL`, `MemorySaver` clears paused `thread_id` state during sleep or restarts.
- **Free PostgreSQL expiry:** Render free-tier PostgreSQL databases expire after their trial/retention period unless upgraded or backed up externally.
- **In-memory rate limiter:** `SlidingWindowRateLimiter` protects a single Uvicorn worker process; horizontal multi-instance scaling would require Redis-backed rate limiting.
