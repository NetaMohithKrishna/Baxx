"""Optional Crawl4AI clean Markdown extractor with fail-closed SSRF guard.

Uses the already-installed `crawl4ai` package when available to convert JS-heavy
or table-rich web pages into clean LLM-ready Markdown. Every target URL MUST pass
`validate_public_url()` before Crawl4AI is invoked.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
from typing import Any

from core.integration.security import validate_public_url

logger = logging.getLogger(__name__)


def crawl4ai_status() -> dict[str, Any]:
    """Return whether `crawl4ai` is importable in the active Python environment."""
    return {"available": importlib.util.find_spec("crawl4ai") is not None}


async def _run_crawl(url: str, timeout: float) -> tuple[str, str]:
    from crawl4ai import AsyncWebCrawler

    async with AsyncWebCrawler() as crawler:
        result = await asyncio.wait_for(crawler.arun(url=url), timeout=timeout)
    title = ""
    meta = getattr(result, "metadata", None)
    if isinstance(meta, dict):
        title = str(meta.get("title") or "").strip()
    md = str(getattr(result, "markdown", "") or "").strip()
    return title, md


def extract_markdown_with_crawl4ai(url: str, *, timeout: float = 25.0) -> dict[str, Any]:
    """Fetch and extract clean Markdown from a public URL using Crawl4AI.

    Always fails closed on SSRF-unsafe URLs before starting Crawl4AI.
    """
    raw_url = (url or "").strip()
    try:
        safe_url = str(validate_public_url(raw_url))
    except (PermissionError, ValueError) as exc:
        return {
            "ok": False,
            "url": raw_url,
            "title": "",
            "markdown": "",
            "engine": "crawl4ai",
            "error": f"SSRF blocked: {exc}",
        }
    raw_url = safe_url

    if not crawl4ai_status()["available"]:
        return {
            "ok": False,
            "url": raw_url,
            "title": "",
            "markdown": "",
            "engine": "crawl4ai",
            "error": "crawl4ai is not installed in the active environment",
        }

    try:
        title, markdown = asyncio.run(_run_crawl(raw_url, max(2.0, float(timeout))))
    except Exception as exc:
        logger.warning("Crawl4AI extraction failed for %s: %s", raw_url, exc)
        return {
            "ok": False,
            "url": raw_url,
            "title": "",
            "markdown": "",
            "engine": "crawl4ai",
            "error": f"{type(exc).__name__}: {exc}",
        }

    return {
        "ok": True,
        "url": raw_url,
        "title": title,
        "markdown": markdown,
        "engine": "crawl4ai",
        "error": "",
    }
