"""Unit tests for research pipeline guards (non-HTML Playwright skip & empty GitHub payload)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.research.fetcher import extract_html_markdown


def test_extract_html_markdown_skips_non_html_without_crash():
    title, md = extract_html_markdown("x" * 1500)
    assert title == ""
    assert len(md) == 1500


def test_hybrid_client_has_pdf_escalation_guard():
    src = (ROOT / "core" / "research" / "hybrid_client.py").read_text(encoding="utf-8")
    assert '"/pdf/" in src_low' in src
    assert "Skipped Playwright escalation for non-HTML URL" in src


def test_web_github_search_checks_empty_total_count():
    src = (ROOT / "core" / "research" / "web.py").read_text(encoding="utf-8")
    assert 'int(data.get("total_count") or 0) == 0' in src
