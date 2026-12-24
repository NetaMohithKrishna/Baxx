"""Unit tests for intent-scaled token caps, delta truncation notice, and bot-wall skip."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_baxx_intent_max_tokens_and_truncation_cue():
    src = (ROOT / "baxx.py").read_text(encoding="utf-8")
    assert "_INTENT_MAX_TOKENS" in src
    assert '"coding": 2048' in src
    assert "_looks_long_task" in src
    assert "_gen_delta >= _mt" in src
    assert '[Output reached token cap — reply "continue" for more.]' in src


def test_hybrid_client_bot_wall_skip_and_single_browser_try():
    src = (ROOT / "core" / "research" / "hybrid_client.py").read_text(encoding="utf-8")
    assert "browser_tries < 1" in src
    assert "page_status in (401, 403, 429, 451)" in src
    assert "Skipped Playwright escalation for auth/bot-wall URL" in src
