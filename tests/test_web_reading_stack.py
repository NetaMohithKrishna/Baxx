"""Unit tests for the local Web & Reading stack: SearXNG config, Obscura, and Crawl4AI."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

from core.browser.obscura_engine import fetch_with_obscura, obscura_status
from core.research.crawl4ai_adapter import crawl4ai_status, extract_markdown_with_crawl4ai

ROOT = Path(__file__).resolve().parents[1]


def test_searxng_compose_is_localhost_only_and_json_enabled():
    compose = (ROOT / "infra" / "searxng" / "docker-compose.yml").read_text(encoding="utf-8")
    settings = (ROOT / "infra" / "searxng" / "settings.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:8888:8080"' in compose
    assert "cap_drop:" in compose and "ALL" in compose
    assert "- json" in settings


def test_obscura_and_crawl4ai_block_ssrf_before_execution():
    bad_urls = (
        "http://127.0.0.1:8080/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]:8080/status",
        "http://0x7f000001/secret",
    )
    with mock.patch("core.browser.obscura_engine.subprocess.run", side_effect=AssertionError("must not exec")):
        for u in bad_urls:
            res = fetch_with_obscura(u)
            assert res["ok"] is False and "SSRF blocked" in res["error"], u

    with mock.patch("core.research.crawl4ai_adapter._run_crawl", side_effect=AssertionError("must not crawl")):
        for u in bad_urls:
            res = extract_markdown_with_crawl4ai(u)
            assert res["ok"] is False and "SSRF blocked" in res["error"], u


def test_obscura_missing_binary_fails_closed():
    with mock.patch("core.browser.obscura_engine._resolve_obscura_bin", return_value=None):
        st = obscura_status()
        assert st["installed"] is False
        res = fetch_with_obscura("https://example.com")
        assert res["ok"] is False and "not installed" in res["error"]


def test_crawl4ai_status_returns_bool():
    st = crawl4ai_status()
    assert isinstance(st["available"], bool)


def test_fetcher_rich_fallback_prefers_obscura_then_crawl4ai():
    from core.research.fetcher import PageFetcher
    from core.turn_telemetry import capture_turn_telemetry, snapshot_turn_telemetry

    # 1. Prefers Obscura when installed
    with capture_turn_telemetry(), \
         mock.patch("core.browser.obscura_engine.obscura_status", return_value={"installed": True}), \
         mock.patch("core.browser.obscura_engine.fetch_with_obscura", return_value={"ok": True, "text": "Rendered by Obscura" * 20}), \
         mock.patch("core.research.crawl4ai_adapter.extract_markdown_with_crawl4ai", side_effect=AssertionError("should not fall through to crawl4ai")):
        title, txt = PageFetcher._try_rich_fetch_fallback("https://example.com")
        assert title == "" and "Rendered by Obscura" in txt
        assert "rich_fetch:obscura" in snapshot_turn_telemetry()["guard_events"]

    # 2. Falls through to Crawl4AI when Obscura is not installed
    with capture_turn_telemetry(), \
         mock.patch("core.browser.obscura_engine.obscura_status", return_value={"installed": False}), \
         mock.patch("core.research.crawl4ai_adapter.crawl4ai_status", return_value={"available": True}), \
         mock.patch("core.research.crawl4ai_adapter.extract_markdown_with_crawl4ai", return_value={"ok": True, "title": "Docs", "markdown": "# Clean Markdown" * 20}):
        title, txt = PageFetcher._try_rich_fetch_fallback("https://example.com")
        assert title == "Docs" and "Clean Markdown" in txt
        assert "rich_fetch:crawl4ai" in snapshot_turn_telemetry()["guard_events"]


def test_human_verification_asks_first_and_only_auto_opens_as_final_fallback(monkeypatch):
    from types import SimpleNamespace
    from core.context_providers import handle_captcha_challenge

    opened: list[str] = []
    bm = SimpleNamespace(
        _get_automated_engine=lambda: "obscura",
        open_captcha_in_ai_profile=lambda u: opened.append(u) or {"ok": True},
    )
    baxx = SimpleNamespace(browser_manager=bm, _in_web_ui=False)
    exc = SimpleNamespace(url="https://example.com/login", title="Sign In", message="Login wall")

    # 1. Default: asks first, does NOT auto-open, explains reason
    monkeypatch.delenv("BAXX_NON_INTERACTIVE", raising=False)
    monkeypatch.delenv("BAXX_AUTO_OPEN_HUMAN_BROWSER", raising=False)
    msg = handle_captcha_challenge(baxx, exc, reason="site requires sign-in")
    assert opened == []
    assert "site requires sign-in" in msg
    assert "[o] open" in msg
    assert baxx._pending_captcha_challenge["auto_opened"] is False

    # 2. Non-interactive: NEVER auto-opens even with auto_open_final=True
    monkeypatch.setenv("BAXX_NON_INTERACTIVE", "1")
    handle_captcha_challenge(baxx, exc, reason="CAPTCHA detected", auto_open_final=True)
    assert opened == []

    # 3. Interactive final fallback: opens window AND tells user why
    monkeypatch.delenv("BAXX_NON_INTERACTIVE", raising=False)
    msg3 = handle_captcha_challenge(baxx, exc, reason="Cloudflare check", auto_open_final=True)
    assert opened == ["https://example.com/login"]
    assert "Cloudflare check" in msg3 and "final fallback" in msg3.lower()
    assert baxx._pending_captcha_challenge["auto_opened"] is True
