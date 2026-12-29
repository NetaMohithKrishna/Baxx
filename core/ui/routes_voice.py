"""HTTP routes for Jarvis hands-free voice mode (STT/TTS/status)."""

from __future__ import annotations

import base64
from http import HTTPStatus
from typing import Any

from core.media.voice import synthesize_speech_wav, transcribe_audio_bytes, voice_status


def handle_voice_get(handler: Any, _app: Any, path: str) -> bool:
    if path == "/api/voice/status":
        handler._send_json(voice_status())
        return True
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
        res = synthesize_speech_wav(text)
        wav_bytes = res.pop("wav_bytes", b"")
        if res.get("ok") and wav_bytes:
            res["wav_b64"] = base64.b64encode(wav_bytes).decode("ascii")
        handler._send_json(res)
        return True

    return False
