"""Unit tests for the pure-Python parts (no Gemini key or network needed).

Run from the project root:   python -m unittest discover -s tests -v
"""

import asyncio
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def load(name: str, relative_path: str):
    """Import a module from a file path (avoids importing the whole euro_agent package)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


limits = load("api_limits", "api_limits.py")
history = load("euro_agent_history", "euro_agent/history.py")
website = load("euro_agent_website", "euro_agent/website.py")


class RateLimiterTests(unittest.TestCase):
    def test_blocks_after_limit_and_recovers(self):
        w = limits.SlidingWindow(3, 60)
        for t in (0, 1, 2):
            self.assertEqual(w.retry_after("a", t), 0)
            w.record("a", t)
        self.assertGreater(w.retry_after("a", 3), 0)
        self.assertEqual(w.retry_after("b", 3), 0)      # other keys are independent
        self.assertEqual(w.retry_after("a", 61), 0)     # window passed

    def test_zero_disables_rule(self):
        w = limits.SlidingWindow(0, 60)
        for _ in range(100):
            w.record("a", 0)
        self.assertEqual(w.retry_after("a", 0), 0)

    def test_acquire_does_not_consume_when_rejected(self):
        strict, loose = limits.SlidingWindow(1, 60), limits.SlidingWindow(10, 60)
        checks = [("x", strict, "k"), ("y", loose, "k")]
        self.assertEqual(limits.acquire(checks, 0), (0, ""))
        wait, rule = limits.acquire(checks, 1)
        self.assertEqual(rule, "x")
        self.assertGreater(wait, 0)
        self.assertEqual(len(loose._hits["k"]), 1)      # rejected request was not recorded

    def test_garbage_collection_removes_expired_keys(self):
        w = limits.SlidingWindow(5, 10, max_keys=3)
        for i in range(10):
            w.record(f"k{i}", 0)
        w.record("late", 100)
        self.assertLessEqual(len(w._hits), 3)


def msg(role, text=None, function_call=False, function_response=False):
    parts = []
    if text:
        parts.append(SimpleNamespace(text=text, function_call=None, function_response=None))
    if function_call:
        parts.append(SimpleNamespace(text=None, function_call=object(), function_response=None))
    if function_response:
        parts.append(SimpleNamespace(text=None, function_call=None, function_response=object()))
    return SimpleNamespace(role=role, parts=parts)


class HistoryTests(unittest.TestCase):
    def test_short_chats_are_untouched(self):
        contents = [msg("user", "a"), msg("model", "b"), msg("user", "c")]
        self.assertEqual(history.trim_history(contents, 8), contents)

    def test_keeps_last_turns_and_starts_with_user_text(self):
        contents = []
        for i in range(12):
            contents += [msg("user", f"q{i}"), msg("model", f"a{i}")]
        trimmed = history.trim_history(contents, 8)
        self.assertEqual(len(trimmed), 16)
        self.assertEqual(trimmed[0].parts[0].text, "q4")

    def test_never_cuts_between_tool_call_and_response(self):
        contents = [
            msg("user", "old"), msg("model", "old reply"),
            msg("user", "needs lookup"), msg("model", function_call=True),
            msg("user", function_response=True), msg("model", "answer"),
            msg("user", "latest"), msg("model", "latest reply"),
        ]
        trimmed = history.trim_history(contents, 2)
        self.assertEqual(trimmed[0].parts[0].text, "needs lookup")
        self.assertEqual(len(trimmed), 6)               # tool call and response stay together

    def test_callback_uses_adk_parameter_names_and_never_raises(self):
        limiter = history.make_history_limiter(1)
        request = SimpleNamespace(contents=[msg("user", "a"), msg("model", "b"), msg("user", "c")])
        self.assertIsNone(limiter(callback_context=None, llm_request=request))
        self.assertEqual(len(request.contents), 1)
        self.assertIsNone(limiter(callback_context=None, llm_request=object()))  # broken request: no crash


class WebsiteTests(unittest.TestCase):
    def test_allowed_urls(self):
        self.assertTrue(website.is_allowed_url("https://europeanit-inst.com/contact-us/"))
        self.assertFalse(website.is_allowed_url("http://europeanit-inst.com/"))
        self.assertFalse(website.is_allowed_url("https://europeanit-inst.com.evil.com/"))
        self.assertFalse(website.is_allowed_url("https://evil.com/?u=europeanit-inst.com"))

    def test_all_listed_pages_are_allowed_and_names_unique(self):
        self.assertEqual(len({n.lower() for n in website.SITE_PAGES}), len(website.SITE_PAGES))
        for url in website.SITE_PAGES.values():
            self.assertTrue(website.is_allowed_url(url), url)

    def test_page_name_resolution(self):
        self.assertEqual(website.resolve_page("Contact"), "https://europeanit-inst.com/contact-us/")
        self.assertEqual(website.resolve_page("  refund policy "), "https://europeanit-inst.com/terms-refund-policy/")
        self.assertEqual(website.resolve_page("python development with django"),
                         "https://europeanit-inst.com/course/python-development/")
        self.assertEqual(website.resolve_page("https://europeanit-inst.com/contact-us/"),
                         "https://europeanit-inst.com/contact-us/")
        self.assertIsNone(website.resolve_page("pilot training"))
        self.assertIsNone(website.resolve_page("https://evil.com/"))
        self.assertIsNone(website.resolve_page(""))

    def test_clean_html(self):
        html = ("<header>MENU</header><h1>Course</h1><p>Duration: 4 months</p><p>Duration: 4 months</p>"
                "<script>x()</script><footer>FOOT</footer>")
        text = website.clean_html(html)
        self.assertNotIn("MENU", text)
        self.assertNotIn("FOOT", text)
        self.assertEqual(text.count("Duration"), 1)

    def test_tool_success_cache_and_errors(self):
        website._cache.clear()
        page = "<h1>Contact</h1><p>" + "Mirpur office details. " * 10 + "</p>"
        response = SimpleNamespace(url="https://europeanit-inst.com/contact-us/", text=page,
                                   raise_for_status=lambda: None)
        with mock.patch.object(website.requests, "get", return_value=response) as get:
            first = asyncio.run(website.get_website_page("Contact"))
            second = asyncio.run(website.get_website_page("Contact"))
        self.assertEqual(first["status"], "success")
        self.assertEqual(get.call_count, 1)             # second call served from cache
        self.assertEqual(second, first)

        self.assertEqual(asyncio.run(website.get_website_page("unknown page"))["status"], "error")

        website._cache.clear()
        redirected = SimpleNamespace(url="https://evil.com/", text=page, raise_for_status=lambda: None)
        with mock.patch.object(website.requests, "get", return_value=redirected):
            self.assertEqual(asyncio.run(website.get_website_page("Contact"))["status"], "error")

        with mock.patch.object(website.requests, "get", side_effect=TimeoutError()):
            result = asyncio.run(website.get_website_page("About us"))
        self.assertEqual(result["status"], "error")


class PromptBrandingTests(unittest.TestCase):
    def test_system_prompt_is_name_agnostic_and_agent_requires_env(self):
        prompt = (ROOT / "euro_agent" / "system_prompt.md").read_text(encoding="utf-8")
        agent_src = (ROOT / "euro_agent" / "agent.py").read_text(encoding="utf-8")
        self.assertIn('_require_env("AGENT_NAME")', agent_src)
        self.assertIn('_require_env("AGENT_NAME_BN")', agent_src)
        self.assertIn('_require_env("AGENT_MODEL")', agent_src)
        self.assertNotIn("ZARA_", agent_src)
        self.assertNotIn("ERA_", agent_src)
        self.assertNotIn("BOT_", agent_src)
        self.assertIn("{{AGENT_NAME}}", prompt)
        self.assertIn("{{AGENT_NAME_BN}}", prompt)
        self.assertNotIn("Zara", prompt)
        self.assertNotIn("Era", prompt)
        self.assertNotIn("ইরা", prompt)


if __name__ == "__main__":
    unittest.main()
