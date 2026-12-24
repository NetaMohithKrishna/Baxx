"""Episodic chat distiller & session continuity brief (Athena-Public / EverOS inspired)."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import re
import time
from pathlib import Path
from typing import Any

from core.integration.security import contains_secret_or_unsafe, redact_secrets

_PROJECT_HINTS = re.compile(
    r"\b(esp32|stm32|lora|baxx|python|rust|playwright|sqlite|rag|obsidian|mcp|lora|qlora|docker|linux)\b",
    re.I,
)


class EpisodeDistiller:
    """Maintains per-account episodic continuity (episodes.jsonl + context.md)."""

    def __init__(self, adaptive_dir: str | Path) -> None:
        self.adaptive_dir = Path(adaptive_dir)
        self.adaptive_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.adaptive_dir.chmod(0o700)
        except OSError:
            pass
        self.episodes_path = self.adaptive_dir / "episodes.jsonl"
        self.context_path = self.adaptive_dir / "context.md"

    def distill_chat(
        self,
        chat_id: str,
        messages: list[dict[str, Any]],
        *,
        chat_title: str = "Chat",
        persona: Any = None,
    ) -> dict[str, Any]:
        """Extract non-sensitive topics, active stack/projects, and latest state into Context.md."""
        user_msgs = [
            str(m.get("text") or m.get("content") or "").strip()
            for m in (messages or [])
            if str(m.get("who") or m.get("role") or "").lower() == "user"
        ]
        user_msgs = [u for u in user_msgs if u and not u.startswith("/")]
        if not user_msgs:
            return {"ok": True, "distilled": False, "topics": []}

        topics: list[str] = []
        interests: list[str] = []
        seen_int: set[str] = set()
        for u in user_msgs[-12:]:
            bad, _ = contains_secret_or_unsafe(u)
            if bad:
                continue
            clean_u = redact_secrets(" ".join(u.split()))
            if len(topics) < 4:
                topics.append(clean_u[:80] + ("..." if len(clean_u) > 80 else ""))
            for hit in _PROJECT_HINTS.findall(clean_u):
                k = hit.lower()
                if k not in seen_int:
                    seen_int.add(k)
                    interests.append(hit)

        episode = {
            "chat_id": str(chat_id or ""),
            "chat_title": redact_secrets(str(chat_title or "Chat"))[:80],
            "timestamp": time.time(),
            "turns": len(user_msgs),
            "topics": topics,
            "focus_areas": interests[:8],
        }
        with self.episodes_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(episode, ensure_ascii=False) + "\n")
        try:
            self.episodes_path.chmod(0o600)
        except OSError:
            pass

        if persona is not None and interests and hasattr(persona, "add_learned_preference"):
            try:
                persona.add_learned_preference("Focus areas: " + ", ".join(interests[:5]))
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/adaptive/continuity.py: %s", exc)

        self._rebuild_context_md()
        return {"ok": True, "distilled": True, **episode}

    def _recent_episodes(self, limit: int = 5) -> list[dict[str, Any]]:
        if not self.episodes_path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        for ln in self.episodes_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict):
                    rows.append(obj)
            except json.JSONDecodeError:
                continue
        return rows[-limit:]

    def _rebuild_context_md(self) -> None:
        eps = self._recent_episodes(limit=5)
        focus: list[str] = []
        seen: set[str] = set()
        for ep in reversed(eps):
            for f in ep.get("focus_areas") or []:
                fl = str(f).lower()
                if fl not in seen:
                    seen.add(fl)
                    focus.append(str(f))
        lines = ["# Active User Continuity Context", ""]
        if focus:
            lines.append("- **Active Focus Areas:** " + ", ".join(focus[:8]))
        for ep in reversed(eps[:3]):
            tlist = "; ".join(ep.get("topics") or [])
            lines.append(f"- **Recent Session ({ep.get('chat_title', 'Chat')}):** {tlist}")
        lines.append("")
        tmp = self.context_path.with_suffix(".md.tmp")
        tmp.write_text("\n".join(lines), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.context_path)

    def build_brief(self, *, max_chars: int = 360) -> str:
        if not self.context_path.is_file():
            return ""
        raw = self.context_path.read_text(encoding="utf-8", errors="replace").strip()
        body = "\n".join(ln for ln in raw.splitlines() if ln.strip() and not ln.startswith("# ")).strip()
        if len(body) > max_chars:
            body = body[: max_chars - 3].rstrip() + "..."
        return body

    def status(self) -> dict[str, Any]:
        eps = self._recent_episodes(limit=5)
        return {
            "episodes_count": len(eps),
            "brief": self.build_brief(),
            "recent_episodes": eps,
            "context_file": str(self.context_path),
        }
