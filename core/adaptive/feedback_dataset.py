"""Explicit reply feedback & secret-redacted LoRA ChatML dataset curator (AnythingLLM inspired)."""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from core.integration.security import redact_secrets
from core.training.hygiene import check_training_hygiene

logger = logging.getLogger(__name__)


class FeedbackDatasetStore:
    """Stores 👍/👎/Teach reply feedback and redacted ChatML training pairs."""

    def __init__(self, adaptive_dir: str | Path) -> None:
        self.adaptive_dir = Path(adaptive_dir)
        self.adaptive_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.adaptive_dir.chmod(0o700)
        except OSError:
            pass
        self.feedback_path = self.adaptive_dir / "feedback.jsonl"
        self.dataset_path = self.adaptive_dir / "training_pairs.jsonl"

    def record_feedback(
        self,
        *,
        rating: str,
        prompt: str,
        output: str,
        corrected_output: str = "",
        note: str = "",
        route: str = "",
        chat_id: str = "",
        persona: Any = None,
    ) -> dict[str, Any]:
        kind = str(rating or "").strip().lower()
        if kind not in ("up", "down", "correct"):
            raise ValueError(f"Unsupported feedback rating {rating!r}; expected 'up', 'down', or 'correct'.")

        clean_prompt = redact_secrets((prompt or "").strip())
        clean_output = redact_secrets((output or "").strip())
        clean_corr = redact_secrets((corrected_output or "").strip())
        clean_note = redact_secrets((note or "").strip())[:240]
        if not clean_prompt or not clean_output:
            raise ValueError("Both prompt and output are required for feedback.")

        target_for_check = clean_corr if (kind == "correct" and clean_corr) else clean_output
        safe_for_training, hygiene_reason, clean_prompt, target_for_check = check_training_hygiene(
            clean_prompt,
            target_for_check,
        )

        entry = {
            "timestamp": time.time(),
            "rating": kind,
            "chat_id": str(chat_id or ""),
            "route": str(route or ""),
            "prompt": clean_prompt[:2000],
            "output": clean_output[:3000],
            "corrected_output": clean_corr[:3000],
            "note": clean_note,
            "safe_for_training": safe_for_training,
            "hygiene_reason": hygiene_reason,
        }
        with self.feedback_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        try:
            self.feedback_path.chmod(0o600)
        except OSError:
            pass

        saved_pair = False
        if safe_for_training and (kind == "up" or (kind == "correct" and clean_corr)):
            pair = {
                "messages": [
                    {"role": "user", "content": clean_prompt[:2000]},
                    {"role": "assistant", "content": target_for_check[:3000]},
                ],
                "source": f"feedback:{kind}",
                "timestamp": entry["timestamp"],
            }
            with self.dataset_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(pair, ensure_ascii=False) + "\n")
            try:
                self.dataset_path.chmod(0o600)
            except OSError:
                pass
            saved_pair = True

        # Immediate persona adaptation from feedback note / rating
        if persona is not None:
            try:
                if kind == "down" and re.search(r"\b(too long|shorter|brief|concise)\b", clean_note, re.I):
                    persona.set_tone("concise")
                elif kind == "down" and clean_note:
                    persona.add_learned_preference(f"Avoid: {clean_note[:100]}")
                elif kind == "up" and clean_note:
                    persona.add_learned_preference(f"Keep doing: {clean_note[:100]}")
            except Exception as exc:
                logger.debug("Persona feedback update skipped: %s", exc)

        return {
            "ok": True,
            "rating": kind,
            "saved_training_pair": saved_pair,
            "safe_for_training": safe_for_training,
            "hygiene_reason": hygiene_reason,
            "stats": self.stats(),
        }

    def stats(self) -> dict[str, Any]:
        fb_counts = {"up": 0, "down": 0, "correct": 0}
        if self.feedback_path.is_file():
            for ln in self.feedback_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if not ln.strip():
                    continue
                try:
                    r = json.loads(ln).get("rating")
                    if r in fb_counts:
                        fb_counts[r] += 1
                except json.JSONDecodeError:
                    continue
        pairs_count = 0
        if self.dataset_path.is_file():
            pairs_count = sum(
                1 for ln in self.dataset_path.read_text(encoding="utf-8", errors="replace").splitlines()
                if ln.strip()
            )
        return {
            "feedback_counts": fb_counts,
            "training_pairs": pairs_count,
            "dataset_file": str(self.dataset_path),
        }
