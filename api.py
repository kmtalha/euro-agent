"""Production-ready REST API for European IT Institute's AI consultant (FastAPI).

Wraps the ADK agent behind a single endpoint, POST /api/chat, used by the website
and the mobile app. Adds protection for a public deployment:

  * CORS allow-list (browsers only; mobile apps are not affected by CORS)
  * per-session, per-IP and global daily rate limits
  * message length limit, one in-flight request per session
  * automatic retries and a hard time limit for model calls
  * optional persistent chat sessions (SESSION_DB_URL)

Run locally:   python api.py        (interactive docs: http://localhost:8080/docs)
"""

import asyncio
import logging
import os
import re
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from euro_agent import agent as euro_agent  # Importing this also loads euro_agent/.env.
from api_limits import SlidingWindow, acquire

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("euro_agent.api")


# ---------------------------------------------------------------------------
# Configuration (all values can be overridden with environment variables)
# ---------------------------------------------------------------------------
def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        log.warning("Invalid value for %s, using %s", name, default)
        return default


def _list_env(name: str, default: str) -> list:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


APP_NAME = "euro_agent"
USER_ID = "anonymous"  # Chats are identified by session_id; there are no user accounts.
MAX_MESSAGE_CHARS = _int_env("MAX_MESSAGE_CHARS", 1000)
REQUEST_DEADLINE_SECONDS = _int_env("REQUEST_DEADLINE_SECONDS", 60)
MAX_ATTEMPTS = 3

# Rate limits. Use 0 to disable a rule.
RATE_SESSION_PER_MINUTE = _int_env("RATE_SESSION_PER_MINUTE", 10)
RATE_SESSION_PER_DAY = _int_env("RATE_SESSION_PER_DAY", 100)
RATE_IP_PER_MINUTE = _int_env("RATE_IP_PER_MINUTE", 30)    # Higher: many mobile users share one IP.
RATE_IP_PER_DAY = _int_env("RATE_IP_PER_DAY", 500)
RATE_GLOBAL_PER_DAY = _int_env("RATE_GLOBAL_PER_DAY", 3000)  # Spending safety net for the whole service.

# Number of trusted reverse proxies in front of this server (0 = none). When > 0 the client IP
# is read from X-Forwarded-For, counting from the right.
TRUSTED_PROXY_COUNT = _int_env("TRUSTED_PROXY_COUNT", 0)
# Temporary setup aid: log the detected client IP and the raw X-Forwarded-For header so that
# TRUSTED_PROXY_COUNT can be configured correctly. IP addresses are personal data: turn this off afterwards.
LOG_CLIENT_IP = os.getenv("LOG_CLIENT_IP", "0") == "1"

ALLOWED_ORIGINS = _list_env("ALLOWED_ORIGINS", "https://europeanit-inst.com,https://www.europeanit-inst.com")
ENABLE_DOCS = os.getenv("ENABLE_DOCS", "1") == "1"

SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

# ---------------------------------------------------------------------------
# User-facing messages (bilingual, because the user's language is unknown here)
# ---------------------------------------------------------------------------
CONTACT_LINKS = (
    f"\n- 💬 [WhatsApp-এ মেসেজ করুন / Chat on WhatsApp]({euro_agent.WHATSAPP_LINK})"
    f"\n- 📧 [ইমেইল করুন / Send an Email]({euro_agent.EMAIL_LINK})"
)
MESSAGES = {
    "invalid_message": "অনুগ্রহ করে একটি মেসেজ লিখুন।\nPlease type a message.",
    "message_too_long": (
        f"মেসেজটি অনেক বড়। অনুগ্রহ করে {MAX_MESSAGE_CHARS} অক্ষরের মধ্যে লিখুন।\n"
        f"Your message is too long. Please keep it under {MAX_MESSAGE_CHARS} characters."
    ),
    "invalid_session_id": "Invalid session_id. Use a random UUID (16-64 letters, digits, '-' or '_').",
    "busy": (
        "আপনার আগের মেসেজের উত্তর তৈরি হচ্ছে, একটু অপেক্ষা করুন।\n"
        "Your previous message is still being answered. Please wait a moment."
    ),
    "rate_limited": (
        "আপনি অনেক দ্রুত মেসেজ পাঠাচ্ছেন। কিছুক্ষণ পর আবার চেষ্টা করুন, অথবা সরাসরি যোগাযোগ করুন:\n"
        "You are sending messages too quickly. Please try again shortly, or contact us directly:" + CONTACT_LINKS
    ),
    "capacity_reached": (
        "আজকের জন্য আমাদের চ্যাট সীমা পূর্ণ হয়েছে। অনুগ্রহ করে সরাসরি যোগাযোগ করুন:\n"
        "Our chat capacity for today has been reached. Please contact us directly:" + CONTACT_LINKS
    ),
    "unavailable": (
        "দুঃখিত, এই মুহূর্তে একটু সমস্যা হচ্ছে। কিছুক্ষণ পর আবার চেষ্টা করুন, অথবা সরাসরি যোগাযোগ করুন:\n"
        "Sorry, something went wrong on our side. Please try again shortly, or contact us directly:" + CONTACT_LINKS
    ),
}


def error_response(status: int, code: str, headers: dict = None, **extra) -> JSONResponse:
    """Every error carries a ready-to-display `reply`, so simple clients can just show it."""
    body = {"error": code, "reply": MESSAGES[code]}
    body.update(extra)
    return JSONResponse(body, status_code=status, headers=headers)


# ---------------------------------------------------------------------------
# Agent runner and sessions
# ---------------------------------------------------------------------------
def build_session_service():
    """Persistent sessions if SESSION_DB_URL is set, otherwise in-memory (lost on restart)."""
    url = os.getenv("SESSION_DB_URL", "").strip()
    if not url:
        log.warning("SESSION_DB_URL is not set: chat history lives in memory and is lost on restart.")
        return InMemorySessionService(), "memory"
    try:
        try:
            from google.adk.sessions import DatabaseSessionService
        except ImportError:
            from google.adk.sessions.database_session_service import DatabaseSessionService
        return DatabaseSessionService(db_url=url), "database"
    except Exception as exc:
        log.error(
            "Could not start the database session service (%r). Falling back to memory. "
            "Check SESSION_DB_URL and run: pip install aiosqlite \"sqlalchemy[asyncio]\"",
            exc,
        )
        return InMemorySessionService(), "memory"


session_service, SESSION_BACKEND = build_session_service()
runner = Runner(agent=euro_agent.root_agent, app_name=APP_NAME, session_service=session_service)

# ---------------------------------------------------------------------------
# Rate limiting state
# ---------------------------------------------------------------------------
_session_minute = SlidingWindow(RATE_SESSION_PER_MINUTE, 60)
_session_day = SlidingWindow(RATE_SESSION_PER_DAY, 86_400)
_ip_minute = SlidingWindow(RATE_IP_PER_MINUTE, 60)
_ip_day = SlidingWindow(RATE_IP_PER_DAY, 86_400)
_global_day = SlidingWindow(RATE_GLOBAL_PER_DAY, 86_400)

_active_sessions: set = set()  # Sessions with a request currently in progress.


def client_ip(request: Request) -> str:
    if TRUSTED_PROXY_COUNT > 0:
        parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(parts) >= TRUSTED_PROXY_COUNT:
            return parts[-TRUSTED_PROXY_COUNT]
    return request.client.host if request.client else "unknown"


def check_rate_limits(ip: str, session_id: str):
    checks = [
        ("rate_limited", _ip_minute, ip),
        ("rate_limited", _ip_day, ip),
        ("rate_limited", _session_minute, session_id),
        ("rate_limited", _session_day, session_id),
        ("capacity_reached", _global_day, "*"),
    ]
    return acquire(checks)


# ---------------------------------------------------------------------------
# Talking to the agent
# ---------------------------------------------------------------------------
class AgentUnavailable(Exception):
    """The model could not produce an answer in time."""


def is_temporary_error(err: Exception) -> bool:
    text = str(err).upper()
    return any(k in text for k in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "OVERLOADED"))


async def ensure_session(session_id: str) -> None:
    existing = await session_service.get_session(app_name=APP_NAME, user_id=USER_ID, session_id=session_id)
    if existing is None:
        await session_service.create_session(app_name=APP_NAME, user_id=USER_ID, session_id=session_id)


async def run_once(session_id: str, text: str) -> str:
    content = types.Content(role="user", parts=[types.Part(text=text)])
    replies = []
    async for event in runner.run_async(user_id=USER_ID, session_id=session_id, new_message=content):
        if event.is_final_response() and event.content and event.content.parts:
            chunk = "".join(
                p.text for p in event.content.parts
                if getattr(p, "text", None) and not getattr(p, "thought", False)
            )
            if chunk:
                replies.append(chunk)
    return "\n".join(replies).strip()


async def ask_agent(session_id: str, text: str) -> str:
    """Run the agent with retries for temporary overload errors (503/429) and a hard deadline."""
    deadline = time.monotonic() + REQUEST_DEADLINE_SECONDS
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        remaining = deadline - time.monotonic()
        if remaining < 3:
            break
        try:
            reply = await asyncio.wait_for(run_once(session_id, text), timeout=remaining)
            if reply:
                return reply
            last_error = RuntimeError("empty reply")
        except asyncio.TimeoutError as exc:
            last_error = exc
            log.warning("model call timed out (attempt %d)", attempt)
            break
        except Exception as exc:
            last_error = exc
            log.warning("model call failed (attempt %d): %r", attempt, exc)
            if not is_temporary_error(exc):
                break
        await asyncio.sleep(2 * attempt)
    raise AgentUnavailable() from last_error


# ---------------------------------------------------------------------------
# HTTP API
# ---------------------------------------------------------------------------
app = FastAPI(
    title=f"{euro_agent.AGENT_NAME} Chat API",
    description=f"Chat API for {euro_agent.AGENT_NAME} ({euro_agent.AGENT_NAME_BN}), the AI consultant of {euro_agent.COMPANY}.",
    version="1.0.0",
    docs_url="/docs" if ENABLE_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if ENABLE_DOCS else None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
    allow_credentials=False,
    max_age=600,
)


class ChatRequest(BaseModel):
    session_id: str  # Random UUID generated by the client, one per chat.
    message: str     # The user's text.


@app.get("/health")
async def health():
    return {"status": "ok", "model": euro_agent.MODEL, "sessions": SESSION_BACKEND}


@app.post("/api/chat")
async def chat(req: ChatRequest, request: Request):
    session_id = req.session_id.strip()
    message = req.message.strip()

    if not SESSION_ID_PATTERN.match(session_id):
        return error_response(422, "invalid_session_id")
    if not message:
        return error_response(400, "invalid_message")
    if len(message) > MAX_MESSAGE_CHARS:
        return error_response(400, "message_too_long")

    # One request at a time per chat; checked before rate limits so a double click is not counted twice.
    if session_id in _active_sessions:
        return error_response(409, "busy")

    ip = client_ip(request)
    if LOG_CLIENT_IP:
        log.info("client_ip=%s x-forwarded-for=%r", ip, request.headers.get("x-forwarded-for"))
    wait, rule = check_rate_limits(ip, session_id)
    if wait:
        return error_response(429, rule, headers={"Retry-After": str(wait)}, retry_after=wait)

    _active_sessions.add(session_id)
    try:
        await ensure_session(session_id)
        reply = await ask_agent(session_id, message)
        return {"reply": reply}
    except AgentUnavailable:
        return error_response(503, "unavailable")
    except Exception as exc:  # Never leak internal details to the client.
        log.error("unexpected error: %r", exc)
        return error_response(503, "unavailable")
    finally:
        _active_sessions.discard(session_id)


if __name__ == "__main__":
    log.info(
        "%s API starting | model=%s | sessions=%s | origins=%s",
        euro_agent.AGENT_NAME, euro_agent.MODEL, SESSION_BACKEND, ALLOWED_ORIGINS,
    )
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=_int_env("PORT", 8080))
