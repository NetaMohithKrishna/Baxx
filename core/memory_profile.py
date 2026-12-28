"""Zero-LLM, zero-VRAM compact profile summary and lazy cross-chat recall.

Mirrors the two-layer memory pattern used by modern cloud assistants locally:
  1. Compact Profile Summary: short deduplicated snapshot of saved persona +
     top long-term facts, mtime-cached so unchanged state costs ~0 ms.
  2. Lazy Cross-Chat Recall: scans older saved `ChatStore` threads ONLY when
     the prompt explicitly references prior chats/sessions (0 ms on normal turns).
"""

from __future__ import annotations

import re
import weakref
from pathlib import Path
from typing import Any

_CROSS_CHAT_CUE_RE = re.compile(
    r"\b(?:last|earlier|previous|other|another|past|older)\s+(?:chat|chats|thread|threads|session|sessions|conversation|conversations)\b"
    r"|\bwe\s+(?:discussed|talked\s+about|decided|mentioned)\s+(?:before|earlier|previously)\b"
    r"|\bin\s+a\s+previous\s+(?:chat|conversation|session)\b",
    re.IGNORECASE,
)

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "what", "when", "where", "which", "who", "how", "why",
    "you", "your", "our", "last", "earlier", "previous", "other", "another",
    "past", "older", "chat", "chats", "thread", "threads", "session", "sessions",
    "conversation", "conversations", "discussed", "talked", "about", "before",
    "previously", "mentioned", "did", "can", "could", "would", "should", "tell",
    "recall", "remember", "find", "show", "exact", "value", "said",
})

_PROFILE_CACHE: weakref.WeakKeyDictionary[Any, tuple[tuple[int, int, int, int, int], str]] = weakref.WeakKeyDictionary()


def _stat_mtime_ns(obj: Any) -> int:
    path = getattr(obj, "path", None)
    if not path:
        return 0
    try:
        return Path(path).stat().st_mtime_ns
    except OSError:
        return 0


def _tokenize(text: str) -> set[str]:
    return {
        tok.lower()
        for tok in re.findall(r"[A-Za-z0-9_]+", text or "")
        if (len(tok) >= 3 or any(ch.isdigit() for ch in tok)) and tok.lower() not in _STOPWORDS
    }


def _extract_entry_text(item: Any) -> str:
    if isinstance(item, dict):
        return str(
            item.get("text")
            or item.get("content")
            or item.get("memory")
            or item.get("value")
            or ""
        ).strip()
    return str(item or "").strip()


def clear_profile_cache() -> None:
    """Clear the in-process compact profile summary cache."""
    _PROFILE_CACHE.clear()


def build_compact_profile_summary(
    baxx: Any,
    *,
    max_chars: int = 420,
    max_facts: int = 5,
) -> str:
    """Build a concise, deduplicated profile summary from PersonaManager + Memory."""
    persona_mgr = getattr(baxx, "persona", None)
    memory = getattr(baxx, "memory", None)
    if persona_mgr is None and memory is None:
        return ""

    stamp = (
        _stat_mtime_ns(persona_mgr),
        _stat_mtime_ns(memory),
        max_chars,
        max_facts,
        len((memory.current().get("long") or [])) if memory is not None and callable(getattr(memory, "current", None)) else 0,
    )
    try:
        cached = _PROFILE_CACHE.get(baxx)
    except TypeError:
        cached = None
    if cached is not None and cached[0] == stamp:
        return cached[1]

    bullets: list[str] = []
    seen_low: set[str] = set()

    def _add(line: str) -> None:
        clean = " ".join((line or "").split()).strip()
        if not clean:
            return
        low = clean.lower()
        if low in seen_low:
            return
        seen_low.add(low)
        bullets.append(clean)

    if persona_mgr is not None:
        st = getattr(persona_mgr, "state", None)
        if st is not None:
            name = str(getattr(st, "user_name", "") or "").strip()
            loc = str(getattr(st, "location", "") or "").strip()
            if name and name.lower() != "user":
                _add(f"User: {name}")
            if loc:
                _add(f"Location: {loc}")
            for pref in list(getattr(st, "learned_preferences", None) or ())[:3]:
                _add(str(pref))

    if memory is not None and callable(getattr(memory, "current", None)):
        raw_long = list((memory.current().get("long") or []))
        # Prefer the most recently saved facts while keeping order clean
        added_facts = 0
        for item in reversed(raw_long):
            if added_facts >= max_facts:
                break
            txt = _extract_entry_text(item)
            if not txt:
                continue
            if len(txt) > 100:
                txt = txt[:99].rstrip() + "…"
            before = len(bullets)
            _add(txt)
            if len(bullets) > before:
                added_facts += 1

    if not bullets:
        try:
            _PROFILE_CACHE[baxx] = (stamp, "")
        except TypeError:
            pass
        return ""

    out_lines: list[str] = []
    used = 0
    for b in bullets:
        entry = f"- {b}"
        if out_lines and used + len(entry) + 1 > max_chars:
            break
        out_lines.append(entry)
        used += len(entry) + 1

    result = "\n".join(out_lines)
    try:
        _PROFILE_CACHE[baxx] = (stamp, result)
    except TypeError:
        pass
    return result


def should_recall_cross_chat(user_input: str) -> bool:
    """True only when the user explicitly asks about an earlier/other chat thread."""
    return bool(_CROSS_CHAT_CUE_RE.search(user_input or ""))


def recall_cross_chat(
    baxx: Any,
    user_input: str,
    *,
    max_hits: int = 3,
    max_chars: int = 520,
) -> str:
    """Lazily search older saved ChatStore threads for matching snippets."""
    if not should_recall_cross_chat(user_input):
        return ""
    chat_store = getattr(baxx, "chat_store", None)
    if chat_store is None:
        return ""

    q_toks = _tokenize(user_input)
    if not q_toks:
        return ""
    id_toks = {t for t in q_toks if "_" in t or any(ch.isdigit() for ch in t)}

    try:
        active = chat_store.get_active_chat()
        active_id = str(active.get("id") or "") if isinstance(active, dict) else ""
        ordered_ids = list(chat_store._ordered_ids())
    except (OSError, ValueError, TypeError, AttributeError):
        return ""

    scored: list[tuple[int, str, str, str]] = []
    for cid in ordered_ids:
        if cid == active_id:
            continue
        try:
            messages = list(chat_store._load_messages(cid) or [])
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        for msg in reversed(messages):
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or msg.get("who") or "")
            content = " ".join(str(msg.get("content") or msg.get("text") or "").split()).strip()
            if not content:
                continue
            m_toks = _tokenize(content)
            overlap = q_toks & m_toks
            if not overlap:
                continue
            has_id = bool(id_toks & overlap)
            if not has_id and len(overlap) < min(2, len(q_toks)):
                continue
            score = len(overlap) + (10 if has_id else 0)
            snippet = content if len(content) <= 150 else content[:149].rstrip() + "…"
            scored.append((score, cid, role, snippet))

    if not scored:
        return ""
    scored.sort(key=lambda item: item[0], reverse=True)
    lines: list[str] = []
    used = 0
    for _score, cid, role, snippet in scored[:max_hits]:
        line = f"- [{cid} {role}]: {snippet}"
        if lines and used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)
