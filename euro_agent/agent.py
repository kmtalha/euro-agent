"""AI consultant and support agent for European IT Institute (package: euro_agent).

Built with Google ADK. The agent answers from the local knowledge base
(knowledge/*.md), falls back to the official website, and finally to the
support team's contact links. Behaviour is defined in euro_agent/system_prompt.md.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.agents.readonly_context import ReadonlyContext
from google.genai import types

from .history import make_history_limiter
from .website import get_website_page, site_pages_index

# Load environment variables (API key, model name, options) from euro_agent/.env.
load_dotenv(Path(__file__).resolve().parent / ".env")

# ---------------------------------------------------------------------------
# Configuration (change the bot's display name here or via BOT_NAME / BOT_NAME_BN)
# ---------------------------------------------------------------------------
AGENT_NAME = os.getenv("BOT_NAME", "Era").strip() or "Era"
AGENT_NAME_BN = os.getenv("BOT_NAME_BN", "ইরা").strip() or "ইরা"
COMPANY = "European IT Institute"

# The model can be changed without touching code by setting BOT_MODEL in euro_agent/.env
# (legacy ERA_MODEL / ZARA_MODEL env vars are still accepted as fallbacks).
MODEL = (
    os.getenv("BOT_MODEL")
    or os.getenv("ERA_MODEL")
    or os.getenv("ZARA_MODEL")
    or "gemini-3.8-flash"
).strip()

# Cost control: only the most recent N user messages (plus replies) are sent to
# the model. Normal chats (a handful of messages) are not affected.
MAX_HISTORY_TURNS = int(
    os.getenv("BOT_MAX_HISTORY_TURNS")
    or os.getenv("ERA_MAX_HISTORY_TURNS")
    or os.getenv("ZARA_MAX_HISTORY_TURNS")
    or "8"
)

# Support contact details shown to users when the agent cannot answer.
SUPPORT_EMAIL = "help@europeanit-inst.com"
ADMISSION_EMAIL = "admission@europeanit-inst.com"
WHATSAPP_NUMBER = "8801889977951"  # International format, digits only (no "+").

EMAIL_LINK = f"mailto:{SUPPORT_EMAIL}?subject=Support%20Request"
ADMISSION_EMAIL_LINK = f"mailto:{ADMISSION_EMAIL}?subject=Admission%20Inquiry"
WHATSAPP_LINK = (
    f"https://wa.me/{WHATSAPP_NUMBER}"
    "?text=Hello%20European%20IT%2C%20I%20need%20help%20with%20a%20course%20inquiry."
)

ADMISSION_PAGE = "https://europeanit-inst.com/admission-now/"
DISCOUNT_PAGE = "https://europeanit-inst.com/discount/"

PROMPT_FILE = Path(__file__).resolve().parent / "system_prompt.md"
KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "knowledge"


def load_knowledge() -> str:
    """Read every Markdown file in knowledge/ and join them into one text block."""
    parts = []
    if KNOWLEDGE_DIR.exists():
        for path in sorted(KNOWLEDGE_DIR.glob("*.md")):
            parts.append(f"<<< FILE: {path.name} >>>\n{path.read_text(encoding='utf-8')}")
    return "\n\n".join(parts) if parts else "(No knowledge files found.)"


def build_instruction(context: ReadonlyContext) -> str:
    """Build the system instruction for each turn.

    system_prompt.md and knowledge/ are re-read on every turn, so edits take
    effect immediately without restarting the server.
    """
    template = PROMPT_FILE.read_text(encoding="utf-8")
    values = {
        "AGENT_NAME": AGENT_NAME,
        "AGENT_NAME_BN": AGENT_NAME_BN,
        "COMPANY": COMPANY,
        "WHATSAPP_LINK": WHATSAPP_LINK,
        "EMAIL_LINK": EMAIL_LINK,
        "ADMISSION_EMAIL_LINK": ADMISSION_EMAIL_LINK,
        "ADMISSION_PAGE": ADMISSION_PAGE,
        "DISCOUNT_PAGE": DISCOUNT_PAGE,
        "WEBSITE_PAGES": site_pages_index(),
    }
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    # The knowledge base is inserted last so that any placeholder-like text
    # inside it is never treated as a template variable.
    return template.replace("{{KNOWLEDGE}}", load_knowledge())


def build_planner():
    """Optional cost saver: limit the model's internal reasoning ("thinking").

    Disabled by default so answers stay exactly as they are. To enable, set
    BOT_THINKING_LEVEL=LOW in euro_agent/.env, then compare answers before using it
    in production. Invalid values are ignored.
    """
    level = (
        os.getenv("BOT_THINKING_LEVEL")
        or os.getenv("ERA_THINKING_LEVEL")
        or os.getenv("ZARA_THINKING_LEVEL")
        or ""
    ).strip().upper()
    if not level:
        return None
    try:
        from google.adk.planners import BuiltInPlanner

        config = types.ThinkingConfig(thinking_level=getattr(types.ThinkingLevel, level))
        return BuiltInPlanner(thinking_config=config)
    except Exception as exc:
        print(f"[euro_agent] BOT_THINKING_LEVEL={level!r} ignored: {exc!r}")
        return None


_agent_options = dict(
    name="euro_agent",
    model=MODEL,
    description=f"{AGENT_NAME} ({AGENT_NAME_BN}), AI consultant and support agent of {COMPANY}.",
    instruction=build_instruction,
    tools=[get_website_page],
    before_model_callback=make_history_limiter(MAX_HISTORY_TURNS),
    # A low temperature keeps answers consistent and factual.
    generate_content_config=types.GenerateContentConfig(temperature=0.2),
)
_planner = build_planner()
if _planner is not None:
    _agent_options["planner"] = _planner

root_agent = Agent(**_agent_options)
