"""History inclusion, clipping, and 3-tier sliding window helpers."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

_FOLLOWUP_ANAPHORA_RE = re.compile(
    r"\b(?:it|that|this|them|those|above|previous|prior|again|instead|continue|expand|elaborate|shorter|longer)\b"
    r"|\bwho\s+am\s+i\b|\bwhat\s+did\s+we\b"
    r"|\bthe\s+same\s+(?:thing|one|file|query|topic|question|output)\b"
    r"|\b(?:explanation|solution|steps?|derivation|formula\s+used|full\s+working|how\s+did\s+you\s+get|walk\s+me\s+through|break\s+down)\b"
    r"|^\s*(?:also|and|now|then|why|what\s+about|how\s+about|more\s+detail)\b",
    re.IGNORECASE,
)

_CODE_QUOTE_EDIT_BYPASS_RE = re.compile(
    r"\b(?:quote|verbatim|exact\s+(?:text|line|json)|fix\s+line|line\s+\d+|patch|refactor|that\s+(?:code|json|snippet|error|output))\b",
    re.IGNORECASE,
)

# Short affirmative, negative, or continuation replies always depend on the previous turn.
_SHORT_REPLY_RE = re.compile(
    r"^\s*(?:"
    r"yes(?:\s+please)?|yeah|yep|yup|sure|ok|okay|alright|go\s+ahead|proceed|do\s+it|try\s+it|"
    r"show\s+me|tell\s+me|give\s+me\s+(?:one|another|more)|more|another(?:\s+one)?|next|one\s+more|"
    r"no(?:\s+thanks)?|nope|nah|not\s+now|skip|maybe|both|either|"
    r"first|second|third|last|option\s*[1-9]|[1-9]"
    r")[\s!.?,]*$",
    re.IGNORECASE,
)

def extract_pending_offer(assistant_text: str) -> str:
    """Return the final closing question/offer from an assistant reply, if any."""
    matches = re.findall(r"([^.!?\n]{10,140}\?)\s*$", (assistant_text or "").strip(), re.MULTILINE)
    return matches[-1].strip() if matches else ""


def should_include_history(
    user_input: str,
    previous_user_text: str = "",
    *,
    intent: str = "",
) -> bool:
    """Regression guard against cross-topic history bleed (L07->L08, M13->M14, R12->R13)."""
    q = (user_input or "").strip()
    if not q:
        return False
    if intent == "follow_up":
        return True
    # Short replies ("Yes", "yess", "ha", "sure, go ahead", "1") depend on the previous turn.
    if len(q.split()) <= 5:
        return True
    if _SHORT_REPLY_RE.match(q):
        return True
    if _CODE_QUOTE_EDIT_BYPASS_RE.search(q):
        return True
    if _FOLLOWUP_ANAPHORA_RE.search(q):
        return True
    # Lexical overlap fallback for pronoun-free continuations.
    stop = {"the", "and", "for", "with", "that", "this", "from", "are", "was", "your", "about", "what", "how"}
    q_toks = {t for t in re.findall(r"[a-z0-9_]{3,}", q.lower()) if t not in stop}
    p_toks = {t for t in re.findall(r"[a-z0-9_]{3,}", (previous_user_text or "").lower()) if t not in stop}
    if q_toks and p_toks:
        overlap = len(q_toks & p_toks) / min(len(q_toks), len(p_toks))
        if overlap >= 0.4:
            return True
    return False


def clip_history_messages(
    messages: list[Any],
    *,
    max_messages: int = 4,
    max_total_chars: int = 900,
    max_assistant_chars: int = 180,
) -> list[dict[str, str]]:
    """Apply hard turn + char budget and clip verbose assistant prose."""
    tail = list(messages or [])[-max(1, int(max_messages)) :]
    selected: list[dict[str, str]] = []
    used = 0
    for msg in reversed(tail):
        role = str(msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", "user") or "user")
        content = str(msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", "") or "")
        if role == "assistant" and len(content) > max_assistant_chars:
            content = content[:max_assistant_chars].rstrip() + "…"
        cost = len(content)
        if selected and used + cost > max_total_chars:
            break
        selected.append({"role": role, "content": content})
        used += cost
    selected.reverse()
    return selected


_WINDOW_STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "your", "about", "what", "how", "did", "does", "have", "has", "had", "can",
    "could", "would", "should", "will", "just", "you", "our", "earlier", "before",
    "please", "tell", "show", "give", "make", "into", "over", "then", "also",
})


def _msg_role_content(msg: Any) -> tuple[str, str]:
    if isinstance(msg, dict):
        return str(msg.get("role") or "user"), str(msg.get("content") or "")
    return str(getattr(msg, "role", "user") or "user"), str(getattr(msg, "content", "") or "")


def _content_tokens(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9_]{3,}", (text or "").lower())
        if t not in _WINDOW_STOPWORDS
    }


def build_three_tier_history(
    messages: list[Any],
    user_input: str = "",
    *,
    recent_messages: int = 4,
    recent_total_chars: int = 900,
    recent_assistant_chars: int = 180,
    max_summary_chars: int = 360,
    max_recall_turns: int = 2,
    max_recall_chars: int = 420,
) -> dict[str, Any]:
    """Zero-LLM 3-tier sliding window over conversation history.

    Tier 1 (`recent`): Verbatim last `recent_messages` clipped to char budget.
    Tier 2 (`summary`): Compact 1-line topic bullets of older user turns.
    Tier 3 (`recalled`): Relevant older user/assistant pairs matching `user_input`.
    """
    all_msgs = list(messages or [])
    recent = clip_history_messages(
        all_msgs,
        max_messages=recent_messages,
        max_total_chars=recent_total_chars,
        max_assistant_chars=recent_assistant_chars,
    )
    pending_offer = ""
    if all_msgs:
        last_role, last_content = _msg_role_content(all_msgs[-1])
        if last_role == "assistant":
            pending_offer = extract_pending_offer(last_content)
    if len(all_msgs) <= recent_messages:
        return {"recent": recent, "summary": "", "recalled": [], "pending_offer": pending_offer}

    older = all_msgs[: len(all_msgs) - recent_messages]

    # Tier 2: compact deterministic digest of older user topics (newest-first cap).
    seen_topics: set[str] = set()
    summary_lines: list[str] = []
    used_sum = 0
    for msg in older:
        role, content = _msg_role_content(msg)
        if role != "user":
            continue
        snippet = re.sub(r"\s+", " ", content).strip()
        if not snippet:
            continue
        if len(snippet) > 72:
            snippet = snippet[:72].rstrip() + "…"
        key = snippet.lower()
        if key in seen_topics:
            continue
        seen_topics.add(key)
        bullet = f"- {snippet}"
        if summary_lines and used_sum + len(bullet) + 1 > max_summary_chars:
            break
        summary_lines.append(bullet)
        used_sum += len(bullet) + 1

    # Tier 3: BM25 + exponential recency decay over older exchanges.
    recalled: list[dict[str, str]] = []
    q_toks = list(_content_tokens(user_input))
    if q_toks and older:
        older_pairs: list[tuple[str, str, list[str]]] = []
        i = 0
        while i < len(older):
            r, c = _msg_role_content(older[i])
            if r == "user":
                a_text = ""
                if i + 1 < len(older):
                    r2, c2 = _msg_role_content(older[i + 1])
                    if r2 == "assistant":
                        a_text = c2
                        i += 1
                doc_toks = [
                    t
                    for t in re.findall(r"[a-z0-9_]{3,}", (c + " " + a_text[:240]).lower())
                    if t not in _WINDOW_STOPWORDS
                ]
                if doc_toks:
                    older_pairs.append((c, a_text, doc_toks))
            i += 1
        n_docs = len(older_pairs)
        if n_docs:
            df: Counter[str] = Counter()
            for _u, _a, dt in older_pairs:
                for tok in set(dt):
                    df[tok] += 1
            avgdl = sum(len(dt) for _u, _a, dt in older_pairs) / max(1, n_docs)
            scored_pairs: list[tuple[float, int, str, str]] = []
            for idx, (u_txt, a_txt, dt) in enumerate(older_pairs):
                tf = Counter(dt)
                bm25 = 0.0
                for tok in q_toks:
                    if tok in tf:
                        idf = math.log((n_docs - df[tok] + 0.5) / (df[tok] + 0.5) + 1.0)
                        k1, b = 1.2, 0.75
                        denom = tf[tok] + k1 * (1.0 - b + b * len(dt) / max(1.0, avgdl))
                        bm25 += idf * (tf[tok] * (k1 + 1.0)) / max(1e-6, denom)
                if bm25 > 0.0:
                    age = (n_docs - 1) - idx
                    recency = math.exp(-age / 2.5) * 0.5
                    offer_boost = 0.25 if extract_pending_offer(a_txt) else 0.0
                    scored_pairs.append((bm25 + recency + offer_boost, idx, u_txt, a_txt))
            scored_pairs.sort(key=lambda item: (item[0], item[1]), reverse=True)
            used_rec = 0
            for _score, _idx, u_txt, a_txt in scored_pairs[:max_recall_turns]:
                u_clip = re.sub(r"\s+", " ", u_txt).strip()[:120]
                a_clip = re.sub(r"\s+", " ", a_txt).strip()[:160]
                cost = len(u_clip) + len(a_clip)
                if recalled and used_rec + cost > max_recall_chars:
                    break
                recalled.append({"user": u_clip, "assistant": a_clip})
                used_rec += cost

    return {
        "recent": recent,
        "summary": "\n".join(summary_lines),
        "recalled": recalled,
        "pending_offer": pending_offer,
    }


