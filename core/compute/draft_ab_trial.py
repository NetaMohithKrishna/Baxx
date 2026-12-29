"""Randomized real-life A/B sleep/wake scheduler for the 0.5B speculative draft model.

Behavior (controlled by BAXX_DRAFT_MODEL):
  - unset / "auto" / "ab" : Randomly alternates draft OFF <-> ON every 3..10 LLM turns
                            and logs real-life latency to data/telemetry/draft_ab_trial.jsonl.
  - "0" / "off" / "false" : Strictly OFF (no restarts).
  - "1" / "on" / <path>   : Strictly ON (no restarts).
"""

from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from pathlib import Path
from typing import Any

from core.config import BASE_DIR

logger = logging.getLogger(__name__)

DEFAULT_DRAFT_PATH = BASE_DIR / "models" / "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf"
_STATE_FILE = BASE_DIR / "data" / "telemetry" / "draft_ab_state.json"
_LOG_FILE = BASE_DIR / "data" / "telemetry" / "draft_ab_trial.jsonl"
_LOCK = threading.Lock()
_MIN_WINDOW = 3
_MAX_WINDOW = 10


def _draft_env_mode() -> tuple[str, Path | None]:
    raw = os.environ.get("BAXX_DRAFT_MODEL", "").strip()
    low = raw.lower()
    if low in ("0", "off", "false", "none"):
        return "off", None
    if low in ("", "auto", "ab"):
        return "ab", (DEFAULT_DRAFT_PATH if DEFAULT_DRAFT_PATH.is_file() else None)
    if low in ("1", "on", "true"):
        return "on", (DEFAULT_DRAFT_PATH if DEFAULT_DRAFT_PATH.is_file() else None)
    p = Path(raw)
    return "on", (p if p.is_file() else None)


def _load_state() -> dict[str, Any]:
    if _STATE_FILE.is_file():
        try:
            data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("mode") in ("off", "on"):
                return {
                    "mode": str(data["mode"]),
                    "turns_in_mode": max(0, int(data.get("turns_in_mode") or 0)),
                    "next_switch_at": max(_MIN_WINDOW, int(data.get("next_switch_at") or _MAX_WINDOW)),
                }
        except (OSError, ValueError, TypeError):
            pass
    return {"mode": "off", "turns_in_mode": 0, "next_switch_at": random.randint(_MIN_WINDOW, _MAX_WINDOW)}


def _save_state(state: dict[str, Any]) -> None:
    try:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
    except OSError as exc:
        logger.debug("Could not persist draft A/B state: %s", exc)


def resolve_active_draft_path() -> Path | None:
    """Return the draft GGUF path to pass to llama-server for the current phase, or None."""
    mode, path = _draft_env_mode()
    if mode == "off" or path is None:
        return None
    if mode == "on":
        return path
    with _LOCK:
        st = _load_state()
        return path if st["mode"] == "on" else None


def record_draft_trial_turn(
    runtime: Any,
    *,
    route: str,
    latency_ms: float,
    output_chars: int,
    rng: random.Random | None = None,
) -> bool:
    """Log one real LLM turn and randomly flip draft ON/OFF after 3..10 turns.

    Returns True when a phase flip occurred (and restarts the managed server if active).
    """
    mode, path = _draft_env_mode()
    if mode != "ab" or path is None:
        return False

    chooser = rng or random
    flipped = False
    new_mode = "off"
    with _LOCK:
        st = _load_state()
        active_mode = st["mode"]
        try:
            _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            rec = {
                "ts": round(time.time(), 2),
                "draft_mode": active_mode,
                "route": str(route or "llm"),
                "latency_ms": round(float(latency_ms or 0.0), 1),
                "output_chars": int(output_chars or 0),
            }
            with _LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        except OSError as exc:
            logger.debug("Could not append draft A/B telemetry: %s", exc)

        st["turns_in_mode"] = int(st["turns_in_mode"]) + 1
        if st["turns_in_mode"] >= int(st["next_switch_at"]):
            new_mode = "on" if active_mode == "off" else "off"
            st["mode"] = new_mode
            st["turns_in_mode"] = 0
            st["next_switch_at"] = chooser.randint(_MIN_WINDOW, _MAX_WINDOW)
            flipped = True
        _save_state(st)

    if flipped and runtime is not None:
        try:
            if getattr(runtime, "is_running", False) and not runtime.is_using_worker_model():
                runtime.stop()
                runtime.start()
        except Exception as exc:
            logger.debug("Draft A/B runtime restart skipped: %s", exc)
    return flipped


def summarize_draft_trial(log_path: Path | None = None) -> dict[str, dict[str, float | int]]:
    """Aggregate real-life draft ON vs OFF turn latencies from JSONL."""
    target = log_path or _LOG_FILE
    buckets: dict[str, list[float]] = {"off": [], "on": []}
    if not target.is_file():
        return {"off": {"turns": 0, "avg_ms": 0.0}, "on": {"turns": 0, "avg_ms": 0.0}}
    for line in target.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            m = str(row.get("draft_mode") or "")
            if m in buckets:
                buckets[m].append(float(row.get("latency_ms") or 0.0))
        except (ValueError, TypeError):
            continue
    out: dict[str, dict[str, float | int]] = {}
    for m, vals in buckets.items():
        out[m] = {"turns": len(vals), "avg_ms": round(sum(vals) / len(vals), 1) if vals else 0.0}
    return out
