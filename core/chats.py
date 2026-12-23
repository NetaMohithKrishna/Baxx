"""Per-account multi-chat storage with gzip compression and chat summaries.

Rules enforced:
  - Multiple chats are preserved across '+ New Chat' (previous chats are never auto-deleted).
  - Only the 5 latest chats stay uncompressed for fast, direct access (`recent`).
  - Older chats beyond the 5 latest are automatically gzip-compressed (`*.json.gz`, 0o600)
    to save storage space (`archived`), and decompressed on demand if re-opened.
  - When a chat ends, a concise summary is generated so the user can choose to Save or Delete it.
"""

from __future__ import annotations

import functools
import gzip
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from core.config import BASE_DIR
from core.integration.security import redact_secrets

DEFAULT_CHATS_DIR = BASE_DIR / "data" / "chats"
RECENT_VISIBLE_LIMIT = 5


class PendingFeedbackError(ValueError):
    """Raised when trying to start a new chat while current chat awaits closing feedback."""

    def __init__(self, message: str, summary: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.summary = summary


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def _atomic_write_json(path: Path, payload: Any) -> None:
    _atomic_write_bytes(path, json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"))


def _locked(fn):
    @functools.wraps(fn)
    def _wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return _wrapper


class ChatStore:
    """Manages isolated multi-chat sessions, gzip archiving (>5), and summaries."""

    def __init__(self, chats_dir: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        env_dir = os.environ.get("BAXX_CHATS_DIR")
        self.chats_dir = Path(chats_dir) if chats_dir else (Path(env_dir) if env_dir else DEFAULT_CHATS_DIR)
        self.chats_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.chats_dir.chmod(0o700)
        except OSError:
            pass
        self.index_path = self.chats_dir / "index.json"
        self._active_id: str | None = None
        self._meta: dict[str, dict[str, Any]] = {}
        self._load_index()

    def _raw_path(self, chat_id: str) -> Path:
        return self.chats_dir / f"{chat_id}.json"

    def _gz_path(self, chat_id: str) -> Path:
        return self.chats_dir / f"{chat_id}.json.gz"

    def _load_index(self) -> None:
        self._meta.clear()
        self._active_id = None
        if not self.index_path.exists():
            return
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        for item in raw.get("chats") or []:
            if isinstance(item, dict) and item.get("id"):
                cid = str(item["id"]).strip()
                if cid:
                    self._meta[cid] = dict(item)
        aid = raw.get("active_id")
        self._active_id = str(aid).strip() if aid and str(aid).strip() in self._meta else None

    def _save_index(self) -> None:
        ordered = sorted(
            self._meta.values(),
            key=lambda c: float(c.get("updated_at") or 0.0),
            reverse=True,
        )
        _atomic_write_json(
            self.index_path,
            {
                "version": 1,
                "active_id": self._active_id,
                "chats": ordered,
            },
        )

    def _load_messages(self, chat_id: str) -> list[dict[str, Any]]:
        rp = self._raw_path(chat_id)
        gp = self._gz_path(chat_id)
        data: Any = None
        if rp.exists():
            try:
                data = json.loads(rp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = None
        elif gp.exists():
            try:
                with gzip.open(gp, "rt", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, json.JSONDecodeError):
                data = None
        if isinstance(data, dict) and isinstance(data.get("messages"), list):
            return list(data["messages"])
        if isinstance(data, list):
            return list(data)
        return []

    def _write_chat_payload(self, chat_id: str, messages: list[dict[str, Any]], *, compressed: bool) -> int:
        payload_bytes = json.dumps(
            {"id": chat_id, "messages": messages},
            ensure_ascii=False,
            separators=(",", ":") if compressed else None,
            indent=None if compressed else 2,
        ).encode("utf-8")
        rp = self._raw_path(chat_id)
        gp = self._gz_path(chat_id)
        if compressed:
            gz_bytes = gzip.compress(payload_bytes, compresslevel=9)
            _atomic_write_bytes(gp, gz_bytes)
            if rp.exists():
                try:
                    rp.unlink()
                except OSError:
                    pass
            return len(gz_bytes)
        _atomic_write_bytes(rp, payload_bytes)
        if gp.exists():
            try:
                gp.unlink()
            except OSError:
                pass
        return len(payload_bytes)

    def _ordered_ids(self) -> list[str]:
        return [
            str(m["id"])
            for m in sorted(
                self._meta.values(),
                key=lambda c: float(c.get("updated_at") or 0.0),
                reverse=True,
            )
        ]

    @_locked
    def enforce_compression(self, keep_recent: int = RECENT_VISIBLE_LIMIT) -> list[str]:
        """Keep at most `keep_recent` latest chats uncompressed; gzip older chats cleanly."""
        ordered = self._ordered_ids()
        newly_compressed: list[str] = []
        for idx, cid in enumerate(ordered):
            meta = self._meta[cid]
            msgs = self._load_messages(cid)
            should_compress = idx >= keep_recent
            if should_compress and (not meta.get("compressed") or not self._gz_path(cid).exists()):
                size = self._write_chat_payload(cid, msgs, compressed=True)
                meta["compressed"] = True
                meta["bytes_on_disk"] = size
                newly_compressed.append(cid)
            elif not should_compress and (meta.get("compressed") or not self._raw_path(cid).exists()):
                size = self._write_chat_payload(cid, msgs, compressed=False)
                meta["compressed"] = False
                meta["bytes_on_disk"] = size
        self._save_index()
        return newly_compressed

    def _new_chat_record(self, title: str = "New Chat") -> dict[str, Any]:
        now = time.time()
        cid = f"chat_{int(now * 1000)}_{secrets.token_hex(2)}"
        rec = {
            "id": cid,
            "title": title,
            "created_at": now,
            "updated_at": now,
            "message_count": 0,
            "compressed": False,
            "saved": False,
            "closed": False,
            "needs_feedback": False,
            "feedback": "",
            "summary": "",
            "bytes_on_disk": 0,
        }
        self._meta[cid] = rec
        rec["bytes_on_disk"] = self._write_chat_payload(cid, [], compressed=False)
        return rec

    @_locked
    def get_active_chat(self) -> dict[str, Any]:
        if not self._active_id or self._active_id not in self._meta:
            ordered = self._ordered_ids()
            if ordered:
                self._active_id = ordered[0]
            else:
                rec = self._new_chat_record()
                self._active_id = rec["id"]
                self._save_index()
        cid = self._active_id
        meta = dict(self._meta[cid])
        meta["messages"] = self._load_messages(cid)
        return meta

    @_locked
    def append_turn(
        self,
        user_text: str,
        assistant_text: str,
        *,
        meta_text: str = "",
        chat_id: str | None = None,
        attachments: list[dict[str, Any]] | None = None,
        user_attachments: list[str] | None = None,
    ) -> dict[str, Any]:
        target_id = chat_id or self.get_active_chat()["id"]
        if target_id not in self._meta:
            target_id = self.get_active_chat()["id"]
        meta = self._meta[target_id]
        msgs = self._load_messages(target_id)
        now = time.time()
        clean_user = redact_secrets(str(user_text or ""))
        clean_baxx = redact_secrets(str(assistant_text or ""))

        if clean_user:
            user_entry: dict[str, Any] = {"who": "user", "text": clean_user, "metaText": "", "ts": now}
            if user_attachments:
                user_entry["attached_docs"] = [str(x).strip() for x in user_attachments if str(x).strip()][:20]
            msgs.append(user_entry)
        if clean_baxx:
            baxx_entry: dict[str, Any] = {
                "who": "baxx",
                "text": clean_baxx,
                "metaText": str(meta_text or ""),
                "userPrompt": clean_user,
                "ts": now,
            }
            if attachments:
                baxx_entry["attachments"] = list(attachments)
            msgs.append(baxx_entry)

        if (not meta.get("title") or meta.get("title") == "New Chat") and clean_user:
            first_line = " ".join(clean_user.split())
            meta["title"] = (first_line[:44] + "…") if len(first_line) > 45 else first_line
        meta["updated_at"] = now
        meta["message_count"] = len(msgs)
        meta["compressed"] = False
        if msgs:
            meta["closed"] = False
            meta["needs_feedback"] = True
        meta["bytes_on_disk"] = self._write_chat_payload(target_id, msgs, compressed=False)
        self._active_id = target_id
        self.enforce_compression()
        return self.get_chat(target_id)

    @_locked
    def get_chat(self, chat_id: str) -> dict[str, Any]:
        cid = (chat_id or "").strip()
        if cid not in self._meta:
            raise KeyError(f"Unknown chat: {chat_id!r}")
        meta = dict(self._meta[cid])
        meta["messages"] = self._load_messages(cid)
        return meta

    @_locked
    def switch_chat(self, chat_id: str) -> dict[str, Any]:
        cid = (chat_id or "").strip()
        if cid not in self._meta:
            raise KeyError(f"Unknown chat: {chat_id!r}")
        was_compressed = bool(self._meta[cid].get("compressed") or (self._gz_path(cid).exists() and not self._raw_path(cid).exists()))
        self._active_id = cid
        msgs = self._load_messages(cid)
        self._meta[cid]["updated_at"] = time.time()
        self._meta[cid]["bytes_on_disk"] = self._write_chat_payload(cid, msgs, compressed=False)
        self._meta[cid]["compressed"] = False
        self.enforce_compression()
        out = self.get_chat(cid)
        out["was_compressed"] = was_compressed
        return out

    @_locked
    def summarize_chat(self, chat_id: str | None = None) -> dict[str, Any]:
        cid = chat_id or self.get_active_chat()["id"]
        if cid not in self._meta:
            raise KeyError(f"Unknown chat: {chat_id!r}")
        meta = self._meta[cid]
        msgs = self._load_messages(cid)
        user_msgs = [str(m.get("text") or "").strip() for m in msgs if m.get("who") == "user"]
        baxx_msgs = [str(m.get("text") or "").strip() for m in msgs if m.get("who") == "baxx"]

        if not msgs:
            summary = "Empty chat (no messages yet)."
        else:
            topics = []
            for u in user_msgs[:4]:
                snippet = " ".join(u.split())
                topics.append((snippet[:60] + "…") if len(snippet) > 61 else snippet)
            last_ans = " ".join((baxx_msgs[-1] if baxx_msgs else "").split())
            last_snip = (last_ans[:110] + "…") if len(last_ans) > 111 else last_ans
            lines = [
                f"Exchanges: {len(user_msgs)} question(s), {len(baxx_msgs)} reply/replies.",
                "Topics: " + "; ".join(topics) if topics else "",
                f"Latest outcome: {last_snip}" if last_snip else "",
            ]
            summary = " | ".join(ln for ln in lines if ln)

        meta["summary"] = summary
        self._save_index()
        out = dict(meta)
        out["summary"] = summary
        return out

    def _chat_needs_feedback(self, chat: dict[str, Any]) -> bool:
        count = int(chat.get("message_count") or len(chat.get("messages") or []) or 0)
        if count <= 0:
            return False
        if "needs_feedback" in chat:
            return bool(chat["needs_feedback"])
        return not bool(chat.get("closed", False) or chat.get("saved", False))

    @_locked
    def start_new_chat(self, *, require_feedback: bool = True) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Create a fresh chat without deleting previous chat data; enforce feedback unless closed."""
        prev = self.get_active_chat()
        prev_summary: dict[str, Any] | None = None
        if prev.get("messages"):
            prev_summary = self.summarize_chat(prev["id"])
            if require_feedback and self._chat_needs_feedback(prev):
                raise PendingFeedbackError(
                    "Current chat is not closed yet. Please give Save or Delete feedback before starting a new chat.",
                    summary=prev_summary,
                )
        elif prev["id"] in self._meta and len(self._meta) >= 1:
            # Reuse active empty New Chat stub instead of piling empty stubs
            return prev, None

        rec = self._new_chat_record()
        self._active_id = rec["id"]
        self.enforce_compression()
        new_chat = self.get_chat(rec["id"])
        return new_chat, prev_summary

    @_locked
    def save_chat(self, chat_id: str, feedback: str = "") -> dict[str, Any]:
        cid = (chat_id or "").strip()
        if cid not in self._meta:
            raise KeyError(f"Unknown chat: {chat_id!r}")
        if not self._meta[cid].get("summary"):
            self.summarize_chat(cid)
        self._meta[cid]["saved"] = True
        self._meta[cid]["closed"] = True
        self._meta[cid]["needs_feedback"] = False
        if feedback:
            self._meta[cid]["feedback"] = redact_secrets(str(feedback).strip())[:240]
        self._save_index()
        return self.get_chat(cid)

    @_locked
    def rename_chat(self, chat_id: str, title: str) -> dict[str, Any]:
        cid = (chat_id or "").strip()
        if cid not in self._meta:
            raise KeyError(f"Unknown chat: {chat_id!r}")
        clean = redact_secrets(" ".join(str(title or "").split()))[:80].strip()
        if not clean:
            raise ValueError("Chat title cannot be empty.")
        self._meta[cid]["title"] = clean
        self._save_index()
        return self.get_chat(cid)

    @_locked
    def search_chats(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Search across both recent (.json) and compressed archived (.json.gz) chats."""
        q = str(query or "").strip().lower()
        results: list[dict[str, Any]] = []
        for cid in self._ordered_ids():
            meta = dict(self._meta[cid])
            title = str(meta.get("title") or "")
            summary = str(meta.get("summary") or "")
            snippet = ""
            matched = (not q) or (q in title.lower()) or (q in summary.lower())
            if not matched or q:
                for m in self._load_messages(cid):
                    txt = str(m.get("text") or "")
                    if q and q in txt.lower():
                        matched = True
                        flat = " ".join(txt.split())
                        snippet = (flat[:95] + "…") if len(flat) > 96 else flat
                        break
            if matched:
                if not snippet:
                    snippet = summary or f"{meta.get('message_count', 0)} message(s)"
                meta["snippet"] = snippet
                results.append(meta)
                if len(results) >= max(1, int(limit)):
                    break
        return results

    @_locked
    def suggest_takeaway(self, chat_id: str | None = None) -> str:
        """Build a concise one-line reusable takeaway suitable for long-term Memory.remember()."""
        cid = chat_id or self.get_active_chat()["id"]
        if cid not in self._meta:
            raise KeyError(f"Unknown chat: {chat_id!r}")
        meta = self._meta[cid]
        if not meta.get("summary"):
            self.summarize_chat(cid)
        title = str(meta.get("title") or "Chat").strip()
        msgs = self._load_messages(cid)
        user_msgs = [" ".join(str(m.get("text") or "").split()) for m in msgs if m.get("who") == "user"]
        baxx_msgs = [" ".join(str(m.get("text") or "").split()) for m in msgs if m.get("who") == "baxx"]
        if user_msgs and baxx_msgs:
            q = (user_msgs[-1][:70] + "…") if len(user_msgs[-1]) > 71 else user_msgs[-1]
            a = (baxx_msgs[-1][:120] + "…") if len(baxx_msgs[-1]) > 121 else baxx_msgs[-1]
            raw = f"[{title}] {q} -> {a}"
        else:
            raw = f"[{title}] {meta.get('summary') or 'Saved chat takeaway'}"
        return redact_secrets(raw)[:240]

    @_locked
    def delete_chat(self, chat_id: str) -> bool:
        cid = (chat_id or "").strip()
        if cid not in self._meta:
            return False
        del self._meta[cid]
        for p in (self._raw_path(cid), self._gz_path(cid)):
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        if self._active_id == cid:
            ordered = self._ordered_ids()
            if ordered:
                self._active_id = ordered[0]
            else:
                rec = self._new_chat_record()
                self._active_id = rec["id"]
        self.enforce_compression()
        return True

    @_locked
    def list_view(self) -> dict[str, Any]:
        ordered = [dict(self._meta[cid]) for cid in self._ordered_ids()]
        for c in ordered:
            c["needs_feedback"] = self._chat_needs_feedback(c)
        recent = ordered[:RECENT_VISIBLE_LIMIT]
        archived = ordered[RECENT_VISIBLE_LIMIT:]
        active = self.get_active_chat()
        active["needs_feedback"] = self._chat_needs_feedback(active)
        pending_chat = None
        if active.get("needs_feedback"):
            pending_chat = {
                "id": active["id"],
                "title": active.get("title", "Chat"),
                "summary": active.get("summary") or self.summarize_chat(active["id"]).get("summary", ""),
                "message_count": len(active.get("messages") or []),
            }
        non_empty = [c for c in ordered if int(c.get("message_count") or 0) > 0]
        return {
            "active_id": active["id"],
            "active_chat": active,
            "recent": recent,
            "archived_count": len(archived),
            "archived": archived,
            "total_count": len(ordered),
            "non_empty_count": len(non_empty),
            "pending_feedback_chat": pending_chat,
        }
