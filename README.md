# Era (ইরা): AI Consultant for European IT Institute

An AI consultant and support agent built with Google ADK. Era (ইরা in Bangla) answers questions about courses, fees,
admission and schedules in Bangla or English (matching the user's language).

**Answer order:** 1) `knowledge/` files, 2) live lookup of the official website, 3) WhatsApp and e-mail
contact links when nothing is found.

## Project structure

```
euro_agent_bot/
├── api.py                  Production REST API (FastAPI): POST /api/chat
├── api_limits.py           Rate limiter used by api.py
├── Dockerfile              Container image for deployment
├── euro_agent/
│   ├── agent.py            Agent definition and configuration
│   ├── system_prompt.md    Behaviour, tone and rules
│   ├── website.py          Website lookup tool and the list of readable pages
│   ├── history.py          Chat history limiter (cost control)
│   └── .env                API key and settings (never commit)
├── knowledge/              Source of truth (Markdown files)
├── docs/                   INTEGRATION_GUIDE.md (web and Flutter), DEPLOY_CLOUD_RUN.md (test server)
├── deploy/env.test.yaml    Settings template for the test server
└── tests/                  Unit tests
```

## Setup

Requires Python 3.10+.

```
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Copy `euro_agent/.env.example` to `euro_agent/.env` and add your Gemini API key
(https://aistudio.google.com/apikey).

## Run

| Purpose | Command | Address |
|---|---|---|
| Quick test in ADK's developer UI | `python -m google.adk.cli web` | http://localhost:8000 (choose **euro_agent**) |
| Customer-facing API (rate limits, CORS, retries) | `python api.py` | http://localhost:8080/docs |

Run both from the project root. (`python -m ...` is used because the `adk`/`uvicorn` launcher executables can be
blocked by Windows application control policies.)

Do not expose `adk web` or `adk api_server` publicly: use `api.py`.

## Configuration (`euro_agent/.env`)

| Variable | Default | Purpose |
|---|---|---|
| `GOOGLE_API_KEY` | none (required) | Gemini API key |
| `AGENT_NAME` | none (required) | Assistant display name in English (e.g. `Era`) |
| `AGENT_NAME_BN` | none (required) | Assistant display name in Bangla (e.g. `ইরা`) |
| `AGENT_MODEL` | none (required) | Gemini model name (e.g. `gemini-3.8-flash`) |
| `AGENT_MAX_HISTORY_TURNS` | `8` | Only the last N user messages are sent to the model |
| `AGENT_THINKING_LEVEL` | off | e.g. `LOW`: limits model reasoning to cut cost. Compare answers before enabling |
| `ALLOWED_ORIGINS` | the institute's website | Browser origins allowed by CORS (comma separated) |
| `SESSION_DB_URL` | memory | Persistent chat history, e.g. `sqlite+aiosqlite:///./sessions.db` |
| `RATE_SESSION_PER_MINUTE` / `_PER_DAY` | `10` / `100` | Limits per chat |
| `RATE_IP_PER_MINUTE` / `_PER_DAY` | `30` / `500` | Limits per IP address |
| `RATE_GLOBAL_PER_DAY` | `3000` | Daily cap for the whole service (spending safety net) |
| `MAX_MESSAGE_CHARS` | `1000` | Maximum message length |
| `TRUSTED_PROXY_COUNT` | `0` | Number of reverse proxies in front of the server |
| `ENABLE_DOCS` | `1` | Set `0` to hide `/docs` |

Without `SESSION_DB_URL`, chat history is kept in memory and lost on restart (`/health` shows `"sessions": "memory"`).
If the database cannot start, the server logs an error and falls back to memory.

## Where to change things

| To change | Edit |
|---|---|
| Behaviour, tone, rules | `euro_agent/system_prompt.md` |
| Courses, fees, admission details | `knowledge/*.md` |
| Agent name, contact details | `euro_agent/agent.py` (or `AGENT_NAME` / `AGENT_NAME_BN` env vars) |
| Website pages the agent may read | `SITE_PAGES` in `euro_agent/website.py` |

`system_prompt.md` and `knowledge/` are re-read on every message. Python files and `.env` need a restart.

## Deployment

The container listens on the port given by the `PORT` environment variable (default 7860).
All platforms below build the included `Dockerfile` from the GitHub repository.

**Render (free plan, suitable for testing and low traffic):**

1. Push the project to GitHub (never commit `euro_agent/.env`; `.gitignore` already excludes it).
2. Render Dashboard > New + > Web Service > connect GitHub > select the repository.
3. Runtime **Docker**, instance type **Free**, region closest to your users, branch `main`.
4. Environment variables: `GOOGLE_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI=FALSE`, `AGENT_NAME`,
   `AGENT_NAME_BN`, `AGENT_MODEL`, `ALLOWED_ORIGINS`, `PORT=10000`. Optional Health Check Path: `/health`.
5. Deploy, then open `https://<service>.onrender.com/health` and `/docs`.
6. Until the proxy setup is verified, set `RATE_IP_PER_MINUTE=0`, `RATE_IP_PER_DAY=0` and `LOG_CLIENT_IP=1`, read the
   logs, set `TRUSTED_PROXY_COUNT`, then restore the IP limits and remove `LOG_CLIENT_IP`.

Free-plan limits: the service sleeps after 15 minutes without traffic and takes about a minute to wake up; memory
(chat history and rate-limit counters) is lost whenever it sleeps or restarts; 512 MB RAM and 0.1 CPU. Clients should
call `GET /health` first (see `docs/INTEGRATION_GUIDE.md`).

**Docker (any VPS or container host):**

```
docker build -t euro-agent-api .
docker run -p 7860:7860 \
  -e GOOGLE_API_KEY=... -e GOOGLE_GENAI_USE_VERTEXAI=FALSE \
  -e ALLOWED_ORIGINS=https://europeanit-inst.com,https://www.europeanit-inst.com \
  -e SESSION_DB_URL=sqlite+aiosqlite:////data/sessions.db -v euro-agent-data:/data \
  euro-agent-api
```

**Google Cloud Run (example, adapt to your project):**

```
gcloud run deploy euro-agent-api --source . --region asia-south1 --allow-unauthenticated \
  --set-env-vars GOOGLE_GENAI_USE_VERTEXAI=FALSE,ALLOWED_ORIGINS=https://europeanit-inst.com
```

**Hugging Face Spaces:** Docker Spaces currently require a paid Hugging Face plan. If you use one, add this block at the
very top of this README (Spaces reads it) and create a Docker Space:

```
---
title: Euro Agent Chat API
sdk: docker
app_port: 7860
---
```

General notes:
- Store `GOOGLE_API_KEY` in the platform's environment or secret settings, never in the image or the repository.
- Disk storage is temporary on free plans: use a managed database for `SESSION_DB_URL` if chat history must survive
  restarts (for example PostgreSQL with `postgresql+asyncpg://...` and the `asyncpg` package).
- Rate limits are kept in memory per server instance and reset on restart. Add a budget alert on the Google side as the
  real spending safety net.
- Behind a reverse proxy set `TRUSTED_PROXY_COUNT` (after checking which `X-Forwarded-For` entry holds the real
  client IP), otherwise all users appear to come from the proxy's address.

## Tests

```
python -m unittest discover -s tests -v
```

Covers the rate limiter, history trimming and the website tool (no API key or network needed).

## Cost controls included

- Shorter system prompt; website pages are referenced by name instead of full URLs.
- Chat history limited to the most recent turns (`AGENT_MAX_HISTORY_TURNS`).
- Website pages cached for one hour; model calls retried only for temporary errors.
- Rate limits and a global daily cap.
- Optional: `AGENT_THINKING_LEVEL`, a cheaper model via `AGENT_MODEL`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `NOT_FOUND` for the model | Set a currently available model in `AGENT_MODEL` |
| `503 UNAVAILABLE` | Temporary overload; the API retries automatically. Use a paid key for production |
| Browser shows a CORS error | Add the site's origin to `ALLOWED_ORIGINS` |
| `/health` shows `"sessions": "memory"` | `SESSION_DB_URL` missing or the database could not start (see server log) |
