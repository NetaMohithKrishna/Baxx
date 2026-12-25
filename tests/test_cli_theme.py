"""Tests for core.cli_theme (accessible badges, NO_COLOR, banner, footer, Ctrl+C safety)."""

from __future__ import annotations

from types import SimpleNamespace

from core.cli_theme import (
    BADGE_LABELS,
    ansi_enabled,
    badge,
    render_approval_prompt,
    render_continuation_cue,
    render_startup_banner,
    render_turn_footer,
)


def test_ansi_disabled_when_no_color_or_non_tty(monkeypatch):
    class _TTY:
        def isatty(self):
            return True

    class _Pipe:
        def isatty(self):
            return False

    monkeypatch.delenv("NO_COLOR", raising=False)
    assert ansi_enabled(stream=_TTY()) is True
    assert ansi_enabled(stream=_Pipe()) is False

    monkeypatch.setenv("NO_COLOR", "1")
    assert ansi_enabled(stream=_TTY()) is False
    assert "\033[" not in badge("ok", use_ansi=False)


def test_color_blind_safe_badges_and_continuation_cue():
    for key, label in BADGE_LABELS.items():
        assert badge(key, use_ansi=False) == label
    cue_batch = render_continuation_cue("batch", use_ansi=False)
    cue_cap = render_continuation_cue("cap", use_ansi=False)
    assert cue_batch.startswith("[paused]") and "continue" in cue_batch and "skip" in cue_batch
    assert cue_cap.startswith("[paused]") and "token cap" in cue_cap


def test_startup_banner_approval_prompt_and_turn_footer():
    baxx = SimpleNamespace(
        llm=SimpleNamespace(model_name="qwen2.5-7b-test"),
        mcp_manager=SimpleNamespace(list_servers=lambda: [{"name": "a"}, {"name": "b"}]),
    )
    banner = render_startup_banner(baxx, use_ansi=False)
    assert "qwen2.5-7b-test" in banner
    assert "privacy=" in banner
    assert "handlers=" in banner
    assert "mcp=2" in banner
    assert "runtime=" in banner

    prompt = render_approval_prompt(
        "write_file", "/tmp/demo.py", "policy:ask", action_hash="abcdef1234567890ffff", use_ansi=False
    )
    assert "[gate]" in prompt
    assert "write_file" in prompt
    assert "/tmp/demo.py" in prompt
    assert "abcdef1234567890" in prompt
    assert "[y] approve" in prompt and "[n] deny" in prompt and "[d] details" in prompt

    req = SimpleNamespace(total_time_ms=14.2, route="deterministic")
    footer = render_turn_footer(req, handler_name="privacy_and_cloud", use_ansi=False)
    assert "14 ms" in footer and "T1" in footer and "privacy_and_cloud" in footer
