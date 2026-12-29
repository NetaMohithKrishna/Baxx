"""HTTP routes for Jarvis hands-free voice mode, multi-voice catalog, and /voice PWA."""

from __future__ import annotations

import base64
from http import HTTPStatus
from pathlib import Path
from typing import Any

from core.media.voice import (
    list_available_voices,
    synthesize_speech_wav,
    transcribe_audio_bytes,
    voice_status,
)

_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _send_static(handler: Any, file_path: Path, content_type: str) -> bool:
    if not file_path.is_file():
        handler._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        return True
    body = file_path.read_bytes()
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler._send_security_headers()
    handler.end_headers()
    handler.wfile.write(body)
    return True


def handle_voice_get(handler: Any, _app: Any, path: str) -> bool:
    if path == "/api/voice/status":
        handler._send_json(voice_status())
        return True
    if path == "/api/voice/voices":
        handler._send_json({"voices": list_available_voices()})
        return True
    if path == "/voice":
        file_path = _STATIC_DIR / "voice.html"
        if not file_path.is_file():
            handler._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return True
        html_text = file_path.read_text(encoding="utf-8").replace("__BAXX_CSRF__", getattr(_app, "csrf_token", ""))
        body = html_text.encode("utf-8")
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler._send_security_headers()
        handler.end_headers()
        handler.wfile.write(body)
        return True
    if path == "/manifest.json":
        return _send_static(handler, _STATIC_DIR / "manifest.json", "application/manifest+json; charset=utf-8")
    return False


def handle_voice_post(handler: Any, _app: Any, path: str, data: dict[str, Any]) -> bool:
    if path == "/api/voice/transcribe":
        b64 = str(data.get("audio_b64") or "").strip()
        if not b64:
            handler._send_json({"ok": False, "error": "Missing audio_b64"}, HTTPStatus.BAD_REQUEST)
            return True
        if "," in b64 and b64.startswith("data:"):
            b64 = b64.split(",", 1)[1]
        try:
            raw = base64.b64decode(b64, validate=True)
        except (ValueError, TypeError):
            handler._send_json({"ok": False, "error": "Invalid base64 audio"}, HTTPStatus.BAD_REQUEST)
            return True
        ext = str(data.get("ext") or ".webm").strip().lower()
        if ext not in (".wav", ".webm", ".ogg", ".mp3", ".m4a"):
            ext = ".webm"
        res = transcribe_audio_bytes(raw, ext=ext)
        handler._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_GATEWAY)
        return True

    if path == "/api/voice/speak":
        text = str(data.get("text") or "").strip()
        voice_id = str(data.get("voice_id") or "").strip() or None
        res = synthesize_speech_wav(text, voice_id=voice_id)
        wav_bytes = res.pop("wav_bytes", b"")
        if res.get("ok") and wav_bytes:
            res["wav_b64"] = base64.b64encode(wav_bytes).decode("ascii")
        handler._send_json(res)
        return True

    return False
