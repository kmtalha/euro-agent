"""Conversation history limiter.

Every model call re-sends the whole chat history, so cost per message grows with
conversation length. This module keeps only the most recent user turns.
Trimming always happens at a user-message boundary, so tool calls and their
responses are never split apart.
"""


def _is_user_text_turn(content) -> bool:
    """True for a real user message (not a tool response, which also has role 'user')."""
    if getattr(content, "role", None) != "user":
        return False
    parts = getattr(content, "parts", None) or []
    has_text = any(getattr(p, "text", None) for p in parts)
    has_function_response = any(getattr(p, "function_response", None) for p in parts)
    return has_text and not has_function_response


def trim_history(contents: list, max_turns: int) -> list:
    """Return `contents` limited to the last `max_turns` user messages (and what followed them)."""
    if max_turns <= 0 or not contents:
        return contents
    starts = [i for i, c in enumerate(contents) if _is_user_text_turn(c)]
    if len(starts) <= max_turns:
        return contents
    return contents[starts[-max_turns]:]


def make_history_limiter(max_turns: int):
    """Build an ADK `before_model_callback` that trims the history sent to the model.

    ADK calls model callbacks with keyword arguments, so the parameter names
    must stay exactly `callback_context` and `llm_request`.
    """

    def limit_history(callback_context, llm_request):
        try:
            llm_request.contents = trim_history(llm_request.contents, max_turns)
        except Exception:  # Never let trimming break a conversation.
            pass
        return None  # None means: continue with the (trimmed) request.

    return limit_history
