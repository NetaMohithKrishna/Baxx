"""Local Jarvis-style Voice Engine for Baxx (faster-whisper STT + Piper TTS + VAD).

Runs STT on CPU (int8) by default so it never steals VRAM from the local 7B LLM
on 4 GB GPUs. All functions fail closed gracefully with clear status metadata.
"""

from __future__ import annotations

import io
import logging
import os
import re
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any

from core.config import BASE_DIR

logger = logging.getLogger(__name__)

_STT_LOCK = threading.Lock()
_STT_MODEL: Any = None
_TTS_LOCK = threading.Lock()
_TTS_VOICE: Any = None
_TTS_VOICE_PATH: Path | None = None

_VOICE_DIRS = (
    BASE_DIR / "models" / "voice",
    BASE_DIR / "models" / "piper",
    BASE_DIR / "data" / "voices",
)

# Widely-used smooth, natural Piper neural voices (not robotic).
CURATED_PIPER_VOICES: tuple[dict[str, str], ...] = (
    {"id": "en_GB-alan-medium", "label": "Alan (British Male — Jarvis style)", "lang": "en-GB", "gender": "male"},
    {"id": "en_GB-northern_english_male-medium", "label": "Northern (Warm British Male)", "lang": "en-GB", "gender": "male"},
    {"id": "en_US-ryan-high", "label": "Ryan (Crisp American Male, High)", "lang": "en-US", "gender": "male"},
    {"id": "en_US-joe-medium", "label": "Joe (Deep Calm American Male)", "lang": "en-US", "gender": "male"},
    {"id": "en_US-lessac-medium", "label": "Lessac (Warm Clear Female)", "lang": "en-US", "gender": "female"},
    {"id": "en_US-amy-medium", "label": "Amy (Smooth Natural Female)", "lang": "en-US", "gender": "female"},
)
_TTS_CACHE: dict[Path, Any] = {}
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_URL_RE = re.compile(r"https?://\S+")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_WS_RE = re.compile(r"\s+")
_WAKE_RE = re.compile(r"^(?:hey\s+|ok\s+|okay\s+)?(?:baxx|jarvis)\b[\s,:.!?-]*", re.IGNORECASE)


def find_piper_voice_model(voice_id: str | None = None) -> Path | None:
    """Locate a local Piper `.onnx` voice model (optionally matching `voice_id`)."""
    wanted = str(voice_id or "").strip().lower()
    if wanted:
        for d in _VOICE_DIRS:
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.onnx")):
                if p.stem.lower() == wanted or wanted in p.stem.lower():
                    return p
    env_voice = os.environ.get("BAXX_PIPER_VOICE", "").strip()
    if env_voice:
        p = Path(env_voice)
        return p if p.is_file() else None
    for d in _VOICE_DIRS:
        if not d.is_dir():
            continue
        models = sorted(d.glob("*.onnx"))
        if models:
            return models[0]
    return None


def list_available_voices() -> list[dict[str, Any]]:
    """Return installed local Piper voices plus curated smooth voice presets."""
    installed: dict[str, Path] = {}
    for d in _VOICE_DIRS:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.onnx")):
            installed[p.stem] = p
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for meta in CURATED_PIPER_VOICES:
        vid = meta["id"]
        seen.add(vid)
        out.append({
            **meta,
            "backend": "piper",
            "installed": vid in installed,
            "path": str(installed[vid]) if vid in installed else None,
        })
    for stem, p in installed.items():
        if stem not in seen:
            out.append({
                "id": stem,
                "label": stem.replace("_", " ").replace("-", " "),
                "lang": "en",
                "gender": "unknown",
                "backend": "piper",
                "installed": True,
                "path": str(p),
            })
    return out


def voice_status() -> dict[str, Any]:
    """Return local STT/TTS/VAD availability without triggering heavy model loads."""
    import importlib.util

    has_fw = importlib.util.find_spec("faster_whisper") is not None
    has_piper = importlib.util.find_spec("piper") is not None
    has_np = importlib.util.find_spec("numpy") is not None
    piper_model = find_piper_voice_model()
    return {
        "stt_available": has_fw,
        "stt_backend": "faster-whisper" if has_fw else None,
        "stt_model_name": os.environ.get("BAXX_WHISPER_MODEL", "base.en"),
        "tts_available": has_piper and piper_model is not None,
        "tts_package_installed": has_piper,
        "tts_backend": "piper" if (has_piper and piper_model is not None) else "browser_fallback",
        "tts_voice_model": str(piper_model) if piper_model else None,
        "vad_available": has_np,
        "vad_backend": "rms_energy" if has_np else None,
        "wake_words": ["baxx", "jarvis"],
    }


def clean_text_for_speech(text: str, *, max_chars: int = 900) -> str:
    """Strip Markdown noise, code fences, and URLs so spoken replies sound natural."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    s = _CODE_FENCE_RE.sub(" (code shown on screen) ", raw)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _URL_RE.sub("", s)
    s = re.sub(r"[#*_`>|]+", " ", s)
    s = re.sub(r"^\s*[-+]\s+", "", s, flags=re.MULTILINE)
    s = _WS_RE.sub(" ", s).strip()
    if len(s) > max_chars:
        cut = s[:max_chars].rsplit(".", 1)[0].strip()
        s = (cut + ".") if cut else (s[:max_chars].rstrip() + "...")
    return s


def strip_wake_word(text: str) -> tuple[bool, str]:
    """Return `(matched_wake, remainder)` for Jarvis/Baxx wake words."""
    clean = str(text or "").strip()
    m = _WAKE_RE.match(clean)
    if not m:
        return False, clean
    return True, clean[m.end():].strip()


def has_speech_pcm16(pcm_bytes: bytes, *, rms_threshold: float = 420.0) -> bool:
    """Fast local RMS energy VAD check on 16-bit mono PCM audio bytes."""
    if not pcm_bytes or len(pcm_bytes) < 64:
        return False
    try:
        import numpy as np

        samples = np.frombuffer(pcm_bytes[: (len(pcm_bytes) // 2) * 2], dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return False
        rms = float(np.sqrt(np.mean(samples * samples)))
        return rms >= float(rms_threshold)
    except (ImportError, ValueError, TypeError):
        return len(pcm_bytes) >= 4000


def _get_stt_model() -> Any:
    global _STT_MODEL
    if _STT_MODEL is not None:
        return _STT_MODEL
    with _STT_LOCK:
        if _STT_MODEL is None:
            from faster_whisper import WhisperModel  # type: ignore

            os.environ.setdefault("OMP_NUM_THREADS", "4")
            model_name = os.environ.get("BAXX_WHISPER_MODEL", "tiny.en").strip() or "tiny.en"
            device = os.environ.get("BAXX_WHISPER_DEVICE", "cpu").strip() or "cpu"
            compute_type = os.environ.get("BAXX_WHISPER_COMPUTE", "int8").strip() or "int8"
            cpu_threads = max(1, int(os.environ.get("BAXX_WHISPER_THREADS", "4") or "4"))
            _STT_MODEL = WhisperModel(model_name, device=device, compute_type=compute_type, cpu_threads=cpu_threads)
        return _STT_MODEL


def transcribe_audio_bytes(raw_bytes: bytes, *, ext: str = ".wav") -> dict[str, Any]:
    """Transcribe local audio bytes with faster-whisper and check wake word."""
    t0 = time.perf_counter()
    if not raw_bytes:
        return {"ok": False, "text": "", "has_speech": False, "error": "Empty audio payload", "latency_ms": 0.0}
    suffix = ext if str(ext).startswith(".") else f".{ext}"
    if suffix.lower() == ".wav":
        try:
            with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
                pcm = wf.readframes(wf.getnframes())
            if not has_speech_pcm16(pcm):
                return {"ok": True, "text": "", "has_speech": False, "wake_matched": False, "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1)}
        except (wave.Error, EOFError):
            pass

    try:
        model = _get_stt_model()
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
            tf.write(raw_bytes)
            tmp_path = Path(tf.name)
        try:
            segments, _info = model.transcribe(str(tmp_path), vad_filter=True, beam_size=1)
            text = " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip()).strip()
        finally:
            try:
                tmp_path.unlink()
            except OSError:
                pass
        wake_matched, command_text = strip_wake_word(text)
        return {
            "ok": True,
            "text": text,
            "command_text": command_text or text,
            "has_speech": bool(text),
            "wake_matched": wake_matched,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
    except Exception as exc:
        logger.debug("faster-whisper transcription failed: %s", exc)
        return {
            "ok": False,
            "text": "",
            "has_speech": False,
            "error": f"{type(exc).__name__}: {exc}",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }


def _get_piper_voice(voice_id: str | None = None) -> Any:
    global _TTS_VOICE, _TTS_VOICE_PATH
    model_path = find_piper_voice_model(voice_id=voice_id)
    if model_path is None:
        return None
    if model_path in _TTS_CACHE:
        return _TTS_CACHE[model_path]
    with _TTS_LOCK:
        if model_path not in _TTS_CACHE:
            from piper import PiperVoice  # type: ignore

            _TTS_CACHE[model_path] = PiperVoice.load(str(model_path))
        _TTS_VOICE = _TTS_CACHE[model_path]
        _TTS_VOICE_PATH = model_path
        return _TTS_CACHE[model_path]


def synthesize_speech_wav(text: str, *, voice_id: str | None = None) -> dict[str, Any]:
    """Synthesize Jarvis-cleaned reply text into WAV bytes via local Piper TTS."""
    t0 = time.perf_counter()
    speech_text = clean_text_for_speech(text)
    if not speech_text:
        return {"ok": False, "speech_text": "", "wav_bytes": b"", "fallback_browser_tts": False, "error": "Nothing to speak", "latency_ms": 0.0}
    try:
        voice = _get_piper_voice(voice_id=voice_id)
        if voice is None:
            return {
                "ok": False,
                "speech_text": speech_text,
                "wav_bytes": b"",
                "fallback_browser_tts": True,
                "error": "No local Piper .onnx voice model found under models/voice/",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            voice.synthesize_wav(speech_text, wf)
        return {
            "ok": True,
            "speech_text": speech_text,
            "wav_bytes": buf.getvalue(),
            "fallback_browser_tts": False,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
    except Exception as exc:
        logger.debug("Piper TTS synthesis failed: %s", exc)
        return {
            "ok": False,
            "speech_text": speech_text,
            "wav_bytes": b"",
            "fallback_browser_tts": True,
            "error": f"{type(exc).__name__}: {exc}",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
