"""Unit tests for Jarvis voice backend and Web UI artifacts/voice wiring."""

from __future__ import annotations

import struct
from pathlib import Path

from core.media.voice import (
    clean_text_for_speech,
    has_speech_pcm16,
    strip_wake_word,
    synthesize_speech_wav,
    voice_status,
)


def test_voice_status_detects_installed_stack() -> None:
    st = voice_status()
    assert st["stt_available"] is True
    assert st["stt_backend"] == "faster-whisper"
    assert st["tts_package_installed"] is True
    assert st["vad_available"] is True
    assert "jarvis" in st["wake_words"]


def test_clean_text_for_speech_strips_markdown_and_urls() -> None:
    raw = "## Result\nSee [docs](https://example.com/a) for details.\n```python\nprint(1)\n```"
    cleaned = clean_text_for_speech(raw)
    assert "https://" not in cleaned
    assert "##" not in cleaned
    assert "code shown on screen" in cleaned
    assert "docs" in cleaned


def test_strip_wake_word() -> None:
    assert strip_wake_word("Hey Jarvis, check the weather") == (True, "check the weather")
    assert strip_wake_word("baxx: open notes") == (True, "open notes")
    assert strip_wake_word("what is 2 + 2") == (False, "what is 2 + 2")


def test_has_speech_pcm16_vad() -> None:
    silence = struct.pack("<800h", *([0] * 800))
    loud = struct.pack("<800h", *([2500] * 800))
    assert has_speech_pcm16(silence) is False
    assert has_speech_pcm16(loud) is True


def test_synthesize_speech_fails_closed_to_browser_fallback_when_no_model() -> None:
    res = synthesize_speech_wav("Hello **world**!")
    assert isinstance(res, dict)
    assert res["speech_text"] == "Hello world !" or "Hello" in res["speech_text"]
    if not res["ok"]:
        assert res["fallback_browser_tts"] is True


def test_ui_wires_jarvis_voice_and_artifacts_safely() -> None:
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "core" / "ui" / "static" / "index.html").read_text(encoding="utf-8")
    js = (root / "core" / "ui" / "static" / "jarvis_artifacts.js").read_text(encoding="utf-8")
    assert "/static/jarvis_artifacts.css" in index_html
    assert "/static/jarvis_artifacts.js" in index_html
    # Strict iframe sandbox: allow-scripts without allow-same-origin
    assert 'iframe.setAttribute("sandbox", "allow-scripts")' in js
    code_lines = [ln for ln in js.splitlines() if not ln.lstrip().startswith("//")]
    assert not any("allow-same-origin" in ln for ln in code_lines)
