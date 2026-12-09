"""Website lookup tool for euro_agent.

Lets the agent read pages from the institute's official website when the local
knowledge base does not contain the answer. The agent refers to pages by NAME
(see SITE_PAGES); only listed pages on europeanit-inst.com can be fetched.
Passing names instead of URLs keeps the system prompt shorter (lower cost) and
prevents the model from requesting arbitrary addresses.
"""

import asyncio
import difflib
import re
import time
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

ALLOWED_HOSTS = {"europeanit-inst.com", "www.europeanit-inst.com"}
MAX_CHARS = 7000        # Maximum amount of page text returned to the model.
CACHE_SECONDS = 3600    # Cache each page for one hour.
_cache: dict = {}

# Pages the agent may read (name -> URL). To expose another page, add a line here.
SITE_PAGES = {
    "All courses": "https://europeanit-inst.com/european-it-courses/",
    "Contact": "https://europeanit-inst.com/contact-us/",
    "Admission": "https://europeanit-inst.com/admission-now/",
    "Discount offer": "https://europeanit-inst.com/discount/",
    "About us": "https://europeanit-inst.com/about-european-it-institute/",
    "Freelancing": "https://europeanit-inst.com/freelancing/",
    "Career": "https://europeanit-inst.com/career/",
    "Mentors": "https://europeanit-inst.com/mentors/",
    "Reviews": "https://europeanit-inst.com/reviews/",
    "Success stories": "https://europeanit-inst.com/students-success/",
    "RPL certification": "https://europeanit-inst.com/rpl-certification/",
    "Industrial attachment (polytechnic students)": "https://europeanit-inst.com/industrial-attachment-for-polytechnic-students/",
    "Terms and conditions": "https://europeanit-inst.com/terms-conditions/",
    "Refund policy": "https://europeanit-inst.com/terms-refund-policy/",
    "Python Development with Django": "https://europeanit-inst.com/course/python-development/",
    "Laravel Framework": "https://europeanit-inst.com/course/best-laravel-course-in-bangladesh/",
    "App Development with Flutter": "https://europeanit-inst.com/course/app-development-with-flutter/",
    "Frontend Development with React Js": "https://europeanit-inst.com/course/react-js-course-in-bangladesh/",
    "Node.js Full Stack Web Development": "https://europeanit-inst.com/course/best-node-js-course-in-bangladesh/",
    "MERN Stack Development": "https://europeanit-inst.com/course/mern-stack-development/",
    "Modern Software Development with Python": "https://europeanit-inst.com/course/modern-software-development-with-python/",
    "Web Design & Development with WordPress": "https://europeanit-inst.com/course/web-design-development-with-wordpress/",
    "Advanced Shopify E-commerce Development with AI": "https://europeanit-inst.com/course/advanced-shopify-e-commerce-development-with-ai/",
    "Income and Ai Focus Graphic Design": "https://europeanit-inst.com/course/income-and-ai-focus-graphic-design/",
    "Income and Ai Focus UI/UX Design": "https://europeanit-inst.com/course/income-and-ai-focus-ui-ux-design/",
    "Video Editing & Motion Graphics with AI": "https://europeanit-inst.com/course/video-editing-motion-graphics-with-ai-certificate/",
    "3D Animation": "https://europeanit-inst.com/course/3d-animation/",
    "AI and Data Driven Digital Marketing": "https://europeanit-inst.com/course/ai-and-data-driven-digital-marketing/",
    "Practical Facebook Ads Mastery": "https://europeanit-inst.com/course/practical-facebook-ads-mastery/",
    "AI-Powered SEO Mastery": "https://europeanit-inst.com/course/ai-powered-seo-mastery-course/",
    "Basic Computer with AI Mastery": "https://europeanit-inst.com/course/basic-computer-with-ai-mastery-course/",
    "Communicative English": "https://europeanit-inst.com/course/communicative-english/",
    "Networking": "https://europeanit-inst.com/course/networking/",
    "MTCNA": "https://europeanit-inst.com/course/mtcna/",
    "CCNA": "https://europeanit-inst.com/course/ccna-course-in-dhaka/",
    "RHCSA/RHCE": "https://europeanit-inst.com/course/rhcsa-rhce/",
    "AWS Solutions Architect Associate": "https://europeanit-inst.com/course/aws-solutions-architect-associate-saa-c02/",
    "Data Analytics & Machine Learning with Python": "https://europeanit-inst.com/course/data-analytics-machine-learning-with-python/",
    "Blockchain Development": "https://europeanit-inst.com/course/blockchain-development/",
    "Cloud Computing": "https://europeanit-inst.com/course/cloudcomputing/",
    "IoT (Internet of Things)": "https://europeanit-inst.com/course/iot-internet-of-things/",
    "Cyber Security": "https://europeanit-inst.com/course/cyber-security/",
    "Kids Programming": "https://europeanit-inst.com/course/kids-programming-in-bangladesh/",
    "Video feedback from students": "https://europeanit-inst.com/video-feedback/",
    "Online course: Web Design & Development": "https://europeanit-inst.com/online-wordpress-web-design-development-course-bangladesh/",
    "Online course: Graphic Design": "https://europeanit-inst.com/online-graphic-design-course-bangladesh/",
    "Online course: Digital Marketing": "https://europeanit-inst.com/online-digital-marketing-course-bangladesh/",
    "Online course: UI/UX Design": "https://europeanit-inst.com/online-ui-ux-course-bangladesh/",
    "Online course: Video Editing": "https://europeanit-inst.com/online-video-editing-course-bangladesh/",
    "Online course: Basic Computer": "https://europeanit-inst.com/online-basic-computer-course-bangladesh/",
    "Offline course (Mirpur): Web Design & Development": "https://europeanit-inst.com/web-design-and-development-course-mirpur-dhaka/",
    "Offline course (Mirpur): Graphic Design": "https://europeanit-inst.com/graphic-design-course-mirpur-dhaka/",
    "Offline course (Mirpur): Digital Marketing": "https://europeanit-inst.com/digital-marketing-course-mirpur-dhaka/",
    "Offline course (Mirpur): UI/UX Design": "https://europeanit-inst.com/ui-ux-course-mirpur-dhaka/",
    "Offline course (Mirpur): Video Editing": "https://europeanit-inst.com/video-editing-course-mirpur-dhaka/",
    "Offline course (Mirpur): Basic Computer": "https://europeanit-inst.com/basic-computer-course-mirpur-dhaka/",
}


_INDEX = {name.strip().lower(): url for name, url in SITE_PAGES.items()}
_URLS = set(SITE_PAGES.values())


def site_pages_index() -> str:
    """Return the page names formatted for the system prompt (names only, to save tokens)."""
    return "\n".join(f"- {name}" for name in SITE_PAGES)


def resolve_page(page: str):
    """Map a page name (or an exact listed URL) to its URL. Returns None if unknown."""
    key = (page or "").strip()
    if key in _URLS:
        return key
    key = key.lower()
    if key in _INDEX:
        return _INDEX[key]
    contains = [n for n in _INDEX if key and (key in n or n in key)]
    if len(contains) == 1:
        return _INDEX[contains[0]]
    close = difflib.get_close_matches(key, list(_INDEX), n=1, cutoff=0.75)
    return _INDEX[close[0]] if close else None


def is_allowed_url(url: str) -> bool:
    """Allow only HTTPS URLs on the institute's own domain."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_HOSTS


def clean_html(html: str) -> str:
    """Extract readable text, dropping menus, footers, forms, scripts and styles."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "form", "svg", "iframe"]):
        tag.decompose()
    text = soup.get_text("\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    cleaned, previous = [], None
    for line in lines:
        # Skip empty lines and consecutive duplicates.
        if line and line != previous:
            cleaned.append(line)
        previous = line
    return "\n".join(cleaned)


def _fetch(url: str) -> dict:
    """Blocking download and cleanup of one page (runs in a worker thread)."""
    try:
        response = requests.get(
            url,
            timeout=12,
            headers={"User-Agent": "EuroAgent/1.0 (+https://europeanit-inst.com)"},
        )
        response.raise_for_status()
        # Reject redirects that leave the allowed domain.
        if not is_allowed_url(response.url):
            return {"status": "error", "error_message": "Redirected outside the allowed website."}
        text = clean_html(response.text)[:MAX_CHARS]
        if len(text) < 80:
            return {"status": "error", "error_message": "The page had no readable text."}
        return {"status": "success", "url": response.url, "content": text}
    except Exception as exc:  # Network errors, timeouts, HTTP errors.
        return {"status": "error", "error_message": f"Could not load the page ({type(exc).__name__})."}


async def get_website_page(page: str) -> dict:
    """Read a page of the European IT Institute website and return its text.

    Use this tool only when the knowledge base does not answer the question.
    Pass the page NAME exactly as written in the WEBSITE PAGES list of the
    instructions (for example "Contact" or "Python Development with Django").

    Args:
        page: Name of the page, taken from the WEBSITE PAGES list.

    Returns:
        A dict with "status" ("success" or "error") and either "url" and
        "content" (the page text) or "error_message".
    """
    url = resolve_page(page)
    if url is None or not is_allowed_url(url):
        return {
            "status": "error",
            "error_message": "Unknown page name. Use a name from the WEBSITE PAGES list.",
        }

    now = time.time()
    cached = _cache.get(url)
    if cached and now - cached[0] < CACHE_SECONDS:
        return cached[1]

    # requests is blocking, so run it in a thread to keep the server responsive
    # while other users are being served.
    result = await asyncio.to_thread(_fetch, url)
    if result["status"] == "success":
        _cache[url] = (now, result)
    return result
