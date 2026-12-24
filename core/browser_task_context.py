"""Per-chat isolated browser tab/history context (Neon-style Task workspaces).

Stores a small bounded ring of visited URLs and compressed summaries keyed by `chat_id`
so follow-up questions can reference prior pages without re-scraping or bleeding across chats.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from core.integration.security import redact_secrets

logger = logging.getLogger(__name__)

MAX_PAGES_PER_CHAT = 5
MAX_SUMMARY_CHARS = 400


@dataclass(frozen=True)
class BrowserTaskPage:
    url: str
    title: str
    summary: str
    visited_at: float


class BrowserTaskContextStore:
    """Bounded, per-chat browser history store with optional JSON persistence."""

    def __init__(
        self,
        store_path: str | Path | None = None,
        *,
        max_pages: int = MAX_PAGES_PER_CHAT,
        max_summary_chars: int = MAX_SUMMARY_CHARS,
    ) -> None:
        self.store_path = Path(store_path) if store_path else None
        self.max_pages = max(1, int(max_pages))
        self.max_summary_chars = max(80, int(max_summary_chars))
        self._by_chat: dict[str, list[BrowserTaskPage]] = {}
        if self.store_path is not None:
            self._load()

    def _load(self) -> None:
        if self.store_path is None or not self.store_path.is_file():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Browser task context load skipped: %s", exc)
            return
        if not isinstance(raw, dict):
            return
        for cid, items in raw.items():
            if not isinstance(items, list):
                continue
            pages: list[BrowserTaskPage] = []
            for row in items[-self.max_pages :]:
                if not isinstance(row, dict) or not row.get("url"):
                    continue
                pages.append(
                    BrowserTaskPage(
                        url=str(row.get("url") or "")[:500],
                        title=str(row.get("title") or "")[:160],
                        summary=str(row.get("summary") or "")[: self.max_summary_chars],
                        visited_at=float(row.get("visited_at") or 0.0),
                    )
                )
            if pages:
                self._by_chat[str(cid)] = pages

    def _save(self) -> None:
        if self.store_path is None:
            return
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {cid: [asdict(p) for p in pages] for cid, pages in self._by_chat.items()}
            self.store_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            self.store_path.chmod(0o600)
        except OSError as exc:
            logger.debug("Browser task context save skipped: %s", exc)

    def record_pages(self, chat_id: str, pages: list[dict[str, Any]]) -> list[BrowserTaskPage]:
        cid = str(chat_id or "").strip()
        if not cid:
            return []
        existing = list(self._by_chat.get(cid) or [])
        now = time.time()
        for pg in pages or ():
            if not isinstance(pg, dict):
                continue
            url = redact_secrets(str(pg.get("url") or "").strip())[:500]
            if not url:
                continue
            title = redact_secrets(str(pg.get("title") or "").strip())[:160]
            compact_txt = " ".join(redact_secrets(str(pg.get("text") or pg.get("summary") or "")).split())
            summary = compact_txt[: self.max_summary_chars]
            # Refresh duplicate URLs in-place (move to newest)
            existing = [p for p in existing if p.url != url]
            existing.append(BrowserTaskPage(url=url, title=title, summary=summary, visited_at=now))
        existing = existing[-self.max_pages :]
        self._by_chat[cid] = existing
        self._save()
        return existing

    def get_pages(self, chat_id: str) -> list[BrowserTaskPage]:
        cid = str(chat_id or "").strip()
        if not cid:
            return []
        return list(self._by_chat.get(cid) or [])

    def clear_chat(self, chat_id: str) -> None:
        cid = str(chat_id or "").strip()
        if cid and cid in self._by_chat:
            del self._by_chat[cid]
            self._save()

    def format_for_prompt(self, chat_id: str, *, max_chars: int = 1200) -> str:
        """Compact chat-scoped summary block of recently visited pages for follow-ups."""
        pages = self.get_pages(chat_id)
        if not pages:
            return ""
        lines = ["Visited pages in this chat (re-fetch if live data may have changed):"]
        used = len(lines[0])
        for idx, p in enumerate(pages, start=1):
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(p.visited_at)) if p.visited_at else "unknown"
            line = f"[P{idx}] {p.title or p.url} ({p.url}, {ts}): {p.summary}"
            if used + len(line) + 1 > max_chars:
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines) if len(lines) > 1 else ""
