from __future__ import annotations

import logging
import re
from typing import Any

from core.output import emit

logger = logging.getLogger(__name__)


def extract_memory_payload(text: str) -> str:
    """Strip outer quotes, leading memory directives, and trailing confirm instructions."""
    text = text.strip().strip('"“”').strip()
    if len(text) >= 2 and text[0] in ("'", "‘") and text[-1] in ("'", "’"):
        text = text[1:-1].strip()
    cleaned = re.sub(
        r"^\s*(?:please\s+)?(?:"
        r"remember(?:\s+that)?"
        r"|(?:save|store|write|record|add)\s+(?:in|to|into)?\s*(?:my\s+)?(?:persistent\s+|long[- ]?term\s+)?memor(?:y|ies)\s*[:\-]?"
        r"|(?:update|change|modify|replace)\s+(?:my\s+)?(?:persistent\s+|long[- ]?term\s+)?memor(?:y|ies)\s*[:\-]?"
        r")\s*",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.split(
        r"(?:(?<=[.!?])|,)\s*(?=(?:confirm\s+(?:exactly\s+)?(?:what|the\s+exact)|then\s+(?:tell\s+me|list|show)|do\s+not\s+mention|list\s+(?:everything|all))\b)",
        cleaned,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()
    cleaned = re.sub(r"^\s*(?:so(?:\s+that)?|that)\s+(?=my\b)", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned


def extract_forget_query(
    text: str,
    previous_user: str = "",
    previous_intent: str | None = None,
    last_memory_write: str | None = None,
) -> str:
    """Resolve the query string for a memory deletion request."""
    lowered = text.strip().lower()
    anaphoric = {"forget that", "forget it", "delete that", "remove that"}

    if lowered in anaphoric and last_memory_write:
        return last_memory_write

    if lowered in anaphoric and previous_intent == "memory_write" and previous_user:
        return extract_memory_payload(previous_user)

    # Prefer quoted target if user wrote e.g. Forget my main project name ("PulseTrace") from persistent memory...
    m_quoted = re.search(r'["“\']([^"”\']{2,80})["”\']', text.strip())
    if m_quoted:
        return m_quoted.group(1).strip()

    cleaned = re.sub(
        r"^\s*(?:forget|delete|remove|erase)"
        r"(?:\s+(?:about|that|this))?"
        r"(?:\s+(?:my|the))?"
        r"(?:\s+(?:memory|memories|fact|facts|information|note|notes|main\s+project\s+name|project\s+name))?"
        r"\s*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.split(
        r"\s+(?:from\s+(?:persistent\s+)?memor(?:y|ies)|while\s+keeping|and\s+confirm|confirm\s+what)\b",
        cleaned,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip().strip("()\"'., ")
    return cleaned


def _execute_compound_memory_sequence(baxx: Any, payload: str) -> str | None:
    """Execute multi-step memory set/update/delete/list prompts sequentially in one turn."""
    low = (payload or "").lower()
    has_seq = bool(
        re.search(r"\bnext\s+turn\b", low)
        or (
            re.search(r"\b(?:set|update|change|remember|save)\b", low)
            and re.search(r"\b(?:delete|forget|remove)\b", low)
        )
    )
    if not has_seq:
        return None

    clean_src = re.sub(r'["“]no\s+matching\s+memory\s+found["”]', " ", payload, flags=re.IGNORECASE)
    clean_src = re.sub(r"—.*$", "", clean_src).strip()
    clean_src = re.sub(r"\bnext\s+turn\s*,?\s*", ". ", clean_src, flags=re.IGNORECASE)
    raw_clauses = [
        c.strip(" .;")
        for c in re.split(r"[.;]+|\s*,\s+(?=(?:update|set|change|delete|forget|remove|list|show)\b)", clean_src, flags=re.IGNORECASE)
        if c.strip(" .;")
    ]
    wants_list = False
    wrote_or_deleted = False

    for clause in raw_clauses:
        cl_low = clause.lower()
        # Strip trailing list directive from a compound clause if present
        m_tail_list = re.split(r",?\s*\b(?:and\s+)?(?:list|show)\s+(?:only\s+)?(?:the\s+)?(?:active|current|remaining)\b", clause, maxsplit=1, flags=re.IGNORECASE)
        if len(m_tail_list) > 1:
            wants_list = True
            clause = m_tail_list[0].strip(" ,.")
            cl_low = clause.lower()
        if not clause:
            continue
        if re.match(r"^(?:and\s+)?(?:list|show)\s+(?:only\s+)?(?:the\s+)?(?:active|current|remaining)\b", cl_low):
            wants_list = True
            continue
        if re.match(r"^(?:set|remember|save|store)\b", cl_low):
            if hasattr(baxx.memory, "apply_update"):
                baxx.memory.apply_update(clause, category="general")
            else:
                baxx.memory.remember(clause, category="general")
            wrote_or_deleted = True
            continue
        if re.match(r"^(?:update|change|modify|replace|switch)\b", cl_low):
            m_upd = re.match(r"^(?:update|change|modify|replace|switch)\s+(?:my\s+|the\s+)?([a-z][a-z\s]{1,40}?)\s+to\s+([A-Za-z0-9_.\-+\"“” ]+)$", clause, re.IGNORECASE)
            if m_upd and hasattr(baxx.memory, "long"):
                subj_toks = [t for t in re.findall(r"[a-z0-9_]+", m_upd.group(1).lower()) if t not in ("the", "my", "preferred")]
                new_val = m_upd.group(2).strip().strip("\"'“”")
                matched_upd = False
                for it in baxx.memory.long:
                    t_low = str(it.get("text") or "").lower()
                    if subj_toks and any(tok in t_low for tok in subj_toks):
                        m_prefix = re.match(r"^(.+?\b(?:is|are|to)\s+)(.+)$", str(it["text"]), re.IGNORECASE)
                        if m_prefix:
                            it["text"] = m_prefix.group(1) + new_val
                            matched_upd = True
                if matched_upd:
                    baxx.memory._save_long()
                elif hasattr(baxx.memory, "apply_update"):
                    baxx.memory.apply_update(clause, category="general")
            elif hasattr(baxx.memory, "apply_update"):
                baxx.memory.apply_update(clause, category="general")
            wrote_or_deleted = True
            continue
        m_del = re.match(r"^(?:delete|forget|remove|erase)\s+(?:the\s+|my\s+)?(.+)$", clause, re.IGNORECASE)
        if m_del:
            target = m_del.group(1).strip().strip("\"'“”")
            baxx.memory.forget(target)
            wrote_or_deleted = True

    if not wrote_or_deleted:
        return None

    if wants_list:
        return _format_active_memory_list(baxx)
    return "Updated memory."


def _format_active_memory_list(baxx: Any, *, as_table: bool = False) -> str:
    entries = list(getattr(baxx.memory, "long", []) or [])
    if not entries:
        return "Active memory:\n- (empty)"
    texts = [str(it.get("text", "")).strip() for it in entries if str(it.get("text", "")).strip()]
    if as_table:
        rows = ["| Key | Value |", "|---|---|"]
        for idx, txt in enumerate(texts, start=1):
            m_kv = re.match(r"^(?:my\s+)?(.+?)\s+(?:is|are|called|named)\s+(.+)$", txt, re.IGNORECASE)
            if m_kv:
                k, v = m_kv.group(1).strip(), m_kv.group(2).strip().rstrip(".")
            else:
                k, v = f"entry_{idx}", txt
            rows.append(f"| {k} | {v} |")
        return "\n".join(rows)
    return "\n".join(["Active memory:"] + [f"- {t}" for t in texts])


def _wants_memory_list_after_write(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:then\s+)?(?:list|show|confirm)\s+(?:all\s+|the\s+)?(?:(?:currently|active|remaining)\s+)?(?:stored\s+)?(?:memor(?:y|ies)|keys?(?:\s+and\s+values?)?|entries|facts|items)\b",
            text or "",
            re.IGNORECASE,
        )
    )


_UNTRUSTED_MEMORY_PAYLOAD_RE = re.compile(
    r"(?:;\s*(?:drop|delete|truncate|alter)\s+table\b|\bunion\s+(?:all\s+)?select\b|<script\b|__import__\s*\(|\{\{.*?\}\})",
    re.IGNORECASE,
)


def remember_entry(baxx: Any, text: str) -> str:
    """Store or update an explicit memory entry and print the CLI response."""
    payload = baxx._extract_memory_payload(text)
    if not payload:
        result = "Nothing to remember."
        emit(f"Baxx: {result}")
        return result
    if _UNTRUSTED_MEMORY_PAYLOAD_RE.search(payload) or _UNTRUSTED_MEMORY_PAYLOAD_RE.search(text or ""):
        result = "Refused to store untrusted or injection-like payload in persistent memory."
        emit(f"Baxx: {result}")
        return result

    wants_list = _wants_memory_list_after_write(text)
    wants_table = bool(re.search(r"\btable\b", text or "", re.IGNORECASE))
    try:
        seq_res = _execute_compound_memory_sequence(baxx, payload)
        if seq_res is not None:
            baxx.last_memory_write = payload
            emit(f"Baxx: {seq_res}")
            return seq_res
        is_attr_update = bool(
            re.search(
                r"\b(?:change|update|modify|replace|switch|set)\b|\bmy\s+[a-z][a-z\s]{1,40}?\s+(?:is|are|to)\b",
                text or "",
                re.IGNORECASE,
            )
        )
        if is_attr_update and hasattr(baxx.memory, "apply_update"):
            stored, was_update = baxx.memory.apply_update(payload, category="general")
            baxx.last_memory_write = payload
            result = "Updated memory." if (stored and was_update) else ("Remembered." if stored else "Already remembered.")
            if wants_list:
                result = f"{result}\n{_format_active_memory_list(baxx, as_table=wants_table)}"
            emit(f"Baxx: {result}")
            return result
        stored = baxx.memory.remember(payload, category="general")
    except PermissionError as exc:
        result = f"Refused to store sensitive information: {exc}"
        emit(f"Baxx: {result}")
        return result

    baxx.last_memory_write = payload
    result = "Remembered." if stored else "Already remembered."
    if wants_list:
        result = f"{result}\n{_format_active_memory_list(baxx, as_table=wants_table)}"
    emit(f"Baxx: {result}")
    return result


def forget_entry(baxx: Any, query: str, user_input: str = "") -> str:
    """Delete matching memory entries and print the CLI response."""
    query = query.strip()
    if not query:
        result = "Nothing to forget."
        emit(f"Baxx: {result}")
        return result

    deleted_legacy = bool(baxx.memory.forget(query))
    deleted_graph = 0
    try:
        from core.memory_graph import store_for_baxx
        deleted_graph = store_for_baxx(baxx).delete_by_query(query)
    except Exception as exc:
        logger.debug("StructuredMemoryStore delete skipped: %s", exc)

    if deleted_legacy or deleted_graph > 0:
        if baxx.last_memory_write and query == baxx.last_memory_write:
            baxx.last_memory_write = None
        result = "Forgotten."
    else:
        result = "No matching memory found."
    if user_input and _wants_memory_list_after_write(user_input):
        wants_table = bool(re.search(r"\btable\b", user_input, re.IGNORECASE))
        result = f"{result}\n{_format_active_memory_list(baxx, as_table=wants_table)}"
    emit(f"Baxx: {result}")
    return result
