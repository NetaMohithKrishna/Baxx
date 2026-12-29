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
    assert isinstance(st["stt_available"], bool)
    assert isinstance(st["tts_package_installed"], bool)
    assert "jarvis" in st["wake_words"]
    if st["stt_available"]:
        assert st["stt_backend"] == "faster-whisper"
    if st["vad_available"]:
        assert st["vad_backend"] == "rms_energy"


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


def test_multi_voice_catalog_and_pwa_assets() -> None:
    from core.media.voice import list_available_voices

    voices = list_available_voices()
    ids = {v["id"] for v in voices}
    assert "en_GB-alan-medium" in ids
    assert "en_US-ryan-high" in ids
    assert "en_US-lessac-medium" in ids
    assert len(voices) >= 6

    root = Path(__file__).resolve().parents[1]
    assert (root / "core" / "ui" / "static" / "voice.html").is_file()
    assert (root / "core" / "ui" / "static" / "manifest.json").is_file()
    voice_html = (root / "core" / "ui" / "static" / "voice.html").read_text(encoding="utf-8")
    assert "/api/voice/voices" in voice_html
    assert "manifest.json" in voice_html


def test_ui_server_serves_voice_and_artifact_assets_200() -> None:
    import json
    import re
    import urllib.request
    from core.ui.server import start_ui_server

    httpd, url = start_ui_server(port=0, background=True, idle_timeout=0)
    try:
        for path in ("/", "/voice", "/manifest.json", "/static/jarvis_artifacts.css", "/static/jarvis_artifacts.js", "/api/voice/voices"):
            with urllib.request.urlopen(url + path, timeout=5) as r:
                assert r.status == 200, path
        with urllib.request.urlopen(url + "/voice", timeout=5) as r:
            vhtml = r.read().decode("utf-8")
        m = re.search(r'name="baxx-csrf" content="([^"]+)"', vhtml)
        assert m is not None and m.group(1) != "__BAXX_CSRF__"
        req = urllib.request.Request(
            url + "/api/voice/speak",
            data=json.dumps({"text": "System check complete.", "voice_id": "en_GB-alan-medium"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Baxx-CSRF": m.group(1)},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            assert r.status == 200
            payload = json.loads(r.read().decode("utf-8"))
            if payload.get("ok"):
                assert payload.get("wav_b64")
            else:
                assert payload.get("fallback_browser_tts") is True
    finally:
        httpd.shutdown()
        httpd.server_close()
