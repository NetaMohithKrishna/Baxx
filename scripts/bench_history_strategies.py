"""Head-to-head benchmark: 5 conversation-history strategies for 10+ turn follow-ups.

Compares:
  A0_current_regex        - Existing should_include_history + clip_history_messages baseline
  A1_last1_plus_cards     - Always keep last 1 exchange + post-gen compact turn cards (pending_offer)
  A2_git_diff_delta       - Borrowed from VCS: state-delta ledger (+added, ~updated, -closed, HEAD)
  A3_bm25_recency_graph   - Borrowed from search: BM25-like overlap + exp recency decay + open-Q boost
  A4_video_ip_frames      - Borrowed from H.264 video: I-frame keyframes on topic shift + P-frame deltas

Usage:
  .venv-trial/bin/python scripts/bench_history_strategies.py
"""

from __future__ import annotations

import math
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.history_window import clip_history_messages, should_include_history

_WORD_RE = re.compile(r"[a-z0-9_]{2,}")
_STOP = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "you", "your",
    "have", "has", "had", "can", "could", "would", "should", "will", "just", "about", "what",
    "how", "did", "does", "into", "not", "but", "our", "all", "its", "one", "more", "some",
    "like", "use", "using", "need", "know", "very", "also", "then", "than", "when", "where",
})
_QUESTION_OFFER_RE = re.compile(
    r"([^.!?\n]{10,140}\?)\s*$",
    re.MULTILINE,
)
_KEY_RESULT_RE = re.compile(
    r"(?:=\s*[-+]?\d+(?:\.\d+)?|x\s*=\s*[-+]?\d+|port\s+\d+|saved:\s*[^.\n]+|total\s*[:=]\s*\S+)",
    re.IGNORECASE,
)


def _toks(text: str) -> list[str]:
    return [t for t in _WORD_RE.findall((text or "").lower()) if t not in _STOP]


def _est_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4) if text else 0


def _extract_pending_offer(assistant_text: str) -> str:
    matches = _QUESTION_OFFER_RE.findall((assistant_text or "").strip())
    return matches[-1].strip() if matches else ""


def _extract_key_result(assistant_text: str) -> str:
    m = _KEY_RESULT_RE.search(assistant_text or "")
    if m:
        return m.group(0).strip()
    first = (assistant_text or "").strip().splitlines()[0] if (assistant_text or "").strip() else ""
    return first[:64].strip()


def _make_turn_card(turn_idx: int, user_text: str, assistant_text: str) -> dict[str, Any]:
    return {
        "t": turn_idx,
        "topic": " ".join((user_text or "").split())[:60],
        "res": _extract_key_result(assistant_text),
        "offer": _extract_pending_offer(assistant_text),
    }


def _pairs(messages: list[dict[str, str]]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(messages):
        u = messages[i].get("content", "") if messages[i].get("role") == "user" else ""
        a = ""
        if i + 1 < len(messages) and messages[i + 1].get("role") == "assistant":
            a = messages[i + 1].get("content", "")
            i += 2
        else:
            i += 1
        if u or a:
            out.append((u, a))
    return out


# ---------------- Strategy 0: Current baseline ----------------
def strat_a0_baseline(messages: list[dict[str, str]], query: str) -> str:
    if len(messages) < 2:
        return ""
    prev_user = messages[-2].get("content", "")
    if not should_include_history(query, prev_user):
        return ""
    clipped = clip_history_messages(messages, max_messages=6, max_total_chars=1400, max_assistant_chars=180)
    return "\n".join(f"{m['role']}: {m['content']}" for m in clipped)


# ---------------- Strategy 1: Always last 1 + compact turn cards ----------------
def strat_a1_cards(messages: list[dict[str, str]], query: str) -> str:
    turns = _pairs(messages)
    if not turns:
        return ""
    parts: list[str] = []
    older = turns[:-1]
    if older:
        cards = [_make_turn_card(idx + 1, u, a) for idx, (u, a) in enumerate(older[-10:])]
        card_lines = []
        for c in cards:
            bits = [f"T{c['t']} {c['topic']} -> {c['res']}"]
            if c["offer"]:
                bits.append(f"[offer: {c['offer']}]")
            card_lines.append(" ".join(bits))
        parts.append("Cards:\n" + "\n".join(card_lines))
    last_u, last_a = turns[-1]
    offer = _extract_pending_offer(last_a)
    parts.append(f"Last:\nU: {last_u}\nA: {last_a[:260]}")
    if offer:
        parts.append(f"PendingOffer: {offer}")
    return "\n".join(parts)


# ---------------- Strategy 2: Git-diff / State-delta ledger ----------------
def strat_a2_git_delta(messages: list[dict[str, str]], query: str) -> str:
    turns = _pairs(messages)
    if not turns:
        return ""
    seen_topics: set[str] = set()
    active_offer = ""
    head_topic = ""
    deltas: list[str] = []
    for idx, (u, a) in enumerate(turns, 1):
        u_toks = _toks(u)
        topic_key = " ".join(u_toks[:3]) or u[:28]
        res = _extract_key_result(a)
        offer = _extract_pending_offer(a)
        if topic_key not in seen_topics:
            seen_topics.add(topic_key)
            deltas.append(f"+T{idx} {u[:48]} => {res}")
            head_topic = u[:48]
        else:
            deltas.append(f"~T{idx} {topic_key}: {res}")
        if active_offer and not offer:
            deltas.append(f"-T{idx} closed_offer")
        active_offer = offer or active_offer
    last_u, last_a = turns[-1]
    # Keep HEAD + last 6 deltas + last exchange
    out = [f"HEAD: {head_topic}"]
    if active_offer:
        out.append(f"OPEN: {active_offer}")
    out.extend(deltas[-6:])
    out.append(f"LAST: U={last_u} | A={last_a[:200]}")
    return "\n".join(out)


# ---------------- Strategy 3: BM25 + recency decay + open-Q boost ----------------
def strat_a3_bm25_graph(messages: list[dict[str, str]], query: str) -> str:
    turns = _pairs(messages)
    if not turns:
        return ""
    n = len(turns)
    q_toks = _toks(query)
    doc_toks = [_toks(u + " " + a) for u, a in turns]
    df: Counter[str] = Counter()
    for dt in doc_toks:
        for t in set(dt):
            df[t] += 1
    avgdl = sum(len(d) for d in doc_toks) / max(1, n)
    scored: list[tuple[float, int]] = []
    for idx, (u, a) in enumerate(turns):
        dt = doc_toks[idx]
        tf = Counter(dt)
        bm25 = 0.0
        for t in q_toks:
            if t in tf:
                idf = math.log((n - df[t] + 0.5) / (df[t] + 0.5) + 1.0)
                k1, b = 1.2, 0.75
                denom = tf[t] + k1 * (1 - b + b * len(dt) / max(1.0, avgdl))
                bm25 += idf * (tf[t] * (k1 + 1)) / max(1e-6, denom)
        age = (n - 1) - idx
        recency = math.exp(-age / 2.5) * 1.5
        offer_boost = 0.8 if (age == 0 and _extract_pending_offer(a)) else 0.0
        scored.append((bm25 + recency + offer_boost, idx))
    # Always pin the last turn + top 2 relevant older turns
    picked_idxs = {n - 1}
    for _score, idx in sorted(scored, reverse=True):
        if len(picked_idxs) >= min(3, n):
            break
        picked_idxs.add(idx)
    lines = []
    for idx in sorted(picked_idxs):
        u, a = turns[idx]
        clip_a = 240 if idx == n - 1 else 140
        lines.append(f"T{idx + 1} U: {u}\nT{idx + 1} A: {a[:clip_a]}")
    return "\n".join(lines)


# ---------------- Strategy 4: Video Codec I-Frame / P-Frame ----------------
def strat_a4_ip_frames(messages: list[dict[str, str]], query: str) -> str:
    turns = _pairs(messages)
    if not turns:
        return ""
    frames: list[tuple[str, str]] = []  # (type I/P, text)
    prev_toks: set[str] = set()
    for idx, (u, a) in enumerate(turns, 1):
        cur_toks = set(_toks(u))
        overlap = (len(cur_toks & prev_toks) / max(1, min(len(cur_toks), len(prev_toks)))) if (cur_toks and prev_toks) else 0.0
        is_iframe = (idx == 1) or (len(cur_toks) >= 4 and overlap < 0.25)
        res = _extract_key_result(a)
        offer = _extract_pending_offer(a)
        if is_iframe:
            frames.append(("I", f"[I{idx}] {u[:55]} -> {res}" + (f" | ? {offer}" if offer else "")))
        else:
            frames.append(("P", f"[P{idx}] {u[:32]} -> {res}" + (f" | ? {offer}" if offer else "")))
        if cur_toks:
            prev_toks = cur_toks
    # Keep latest I-frame + P-frames in its GOP + raw tail of last turn
    last_i = max((i for i, (ft, _) in enumerate(frames) if ft == "I"), default=0)
    gop = [txt for _, txt in frames[last_i:]]
    # Include brief index of earlier I-frames so long-range recall works
    prior_is = [txt.split(" | ")[0] for i, (ft, txt) in enumerate(frames[:last_i]) if ft == "I"][-3:]
    last_u, last_a = turns[-1]
    out = []
    if prior_is:
        out.append("PrevI: " + " ; ".join(prior_is))
    out.append("GOP:\n" + "\n".join(gop[-6:]))
    out.append(f"TAIL: U={last_u} | A={last_a[:200]}")
    return "\n".join(out)


# ---------------- Test Suite (10 Realistic Multi-Turn Cases) ----------------
def build_cases() -> list[dict[str, Any]]:
    # Case 1: The user's exact real bug (chat_1798720912785_4f77)
    integral_chat = [
        {"role": "user", "content": "Integrate x^2 from 0 to 3"},
        {"role": "assistant", "content": "∫(x**2) dx from 0 to 3 = 9"},
        {"role": "user", "content": "Show me step by step"},
        {"role": "assistant", "content": "Antiderivative is x^3/3. Evaluate from 0 to 3: 27/3 - 0 = 9."},
        {"role": "user", "content": "How did u do it?what do i need to know to do like this"},
        {"role": "assistant", "content": "Use power rule ∫x^n dx = x^(n+1)/(n+1) then plug upper minus lower limits. Would you like practice with another integral or any other math concept?"},
    ]
    # Case 2: Deep 12-turn chain recalling turn 1 fact
    deep_12 = [
        {"role": "user", "content": "Configure bwrap sandbox with --unshare-net on port 18432"},
        {"role": "assistant", "content": "Done. Configured bwrap sandbox on port 18432 with --unshare-net."},
        {"role": "user", "content": "What language is best for embedded firmware?"},
        {"role": "assistant", "content": "Rust or C are top choices for embedded firmware safety."},
        {"role": "user", "content": "Compare SQLite WAL vs rollback journal"},
        {"role": "assistant", "content": "WAL allows concurrent readers with a writer."},
        {"role": "user", "content": "Explain Python generators briefly"},
        {"role": "assistant", "content": "Generators yield values lazily using constant memory."},
        {"role": "user", "content": "What is a Docker multi-stage build?"},
        {"role": "assistant", "content": "It keeps final container images small by separating build tools."},
        {"role": "user", "content": "Give one git rebase tip"},
        {"role": "assistant", "content": "Never rebase shared public branches."},
        {"role": "user", "content": "Explain HTTP 429 status code"},
        {"role": "assistant", "content": "429 Too Many Requests means rate limiting kicked in."},
        {"role": "user", "content": "What is cosine similarity?"},
        {"role": "assistant", "content": "Measures angle between two vectors regardless of magnitude."},
        {"role": "user", "content": "Name one advantage of GGUF Q4_K_M"},
        {"role": "assistant", "content": "Fits 7B models comfortably in 4 GB VRAM."},
        {"role": "user", "content": "Quick tip for systemd timers"},
        {"role": "assistant", "content": "Prefer OnCalendar= over cron for journald integration."},
        {"role": "user", "content": "What is a Bloom filter?"},
        {"role": "assistant", "content": "Space-efficient probabilistic set with zero false negatives."},
        {"role": "user", "content": "Summarize our latest check"},
        {"role": "assistant", "content": "All 11 checks passed. Want to revisit the sandbox settings?"},
    ]
    return [
        {
            "id": "T01_real_yes_offer",
            "messages": integral_chat,
            "query": "Yes",
            "must_contain": ["practice with another integral"],
            "must_not_contain": [],
            "kind": "short_reply",
        },
        {
            "id": "T02_casual_ok",
            "messages": integral_chat,
            "query": "sure, go ahead",
            "must_contain": ["integral"],
            "must_not_contain": [],
            "kind": "short_reply",
        },
        {
            "id": "T03_terse_number_choice",
            "messages": [
                {"role": "user", "content": "How should I deploy this?"},
                {"role": "assistant", "content": "Option 1: Docker Compose. Option 2: systemd service. Which one do you prefer?"},
            ],
            "query": "1",
            "must_contain": ["Docker Compose"],
            "must_not_contain": [],
            "kind": "short_reply",
        },
        {
            "id": "T04_no_thanks",
            "messages": integral_chat,
            "query": "nope",
            "must_contain": ["integral"],
            "must_not_contain": [],
            "kind": "short_reply",
        },
        {
            "id": "T05_mid_followup_no_pronoun",
            "messages": integral_chat,
            "query": "give me a slightly harder one please",
            "must_contain": ["integral"],
            "must_not_contain": [],
            "kind": "mid_followup",
        },
        {
            "id": "T06_12turn_deep_recall",
            "messages": deep_12,
            "query": "what port did we set for the bwrap sandbox earlier?",
            "must_contain": ["18432"],
            "must_not_contain": [],
            "kind": "deep_12_recall",
        },
        {
            "id": "T07_12turn_offer_yes",
            "messages": deep_12,
            "query": "yes please",
            "must_contain": ["sandbox"],
            "must_not_contain": [],
            "kind": "deep_12_offer",
        },
        {
            "id": "T08_typo_short_reply",
            "messages": integral_chat,
            "query": "yess",
            "must_contain": ["integral"],
            "must_not_contain": [],
            "kind": "short_reply_typo",
        },
        {
            "id": "T09_mid_math_result_recall",
            "messages": integral_chat,
            "query": "what was the final numeric answer again?",
            "must_contain": ["9"],
            "must_not_contain": [],
            "kind": "fact_recall",
        },
        {
            "id": "T10_non_english_yes",
            "messages": integral_chat,
            "query": "ha",
            "must_contain": ["integral"],
            "must_not_contain": [],
            "kind": "short_reply_multilang",
        },
    ]


def main() -> None:
    strategies = [
        ("A0_current_regex", strat_a0_baseline),
        ("A1_last1_plus_cards", strat_a1_cards),
        ("A2_git_diff_delta", strat_a2_git_delta),
        ("A3_bm25_recency_graph", strat_a3_bm25_graph),
        ("A4_video_ip_frames", strat_a4_ip_frames),
    ]
    cases = build_cases()
    print(f"Running {len(strategies)} strategies x {len(cases)} multi-turn cases...\n")
    summary: list[tuple[str, int, int, float, float, list[str]]] = []
    for name, fn in strategies:
        passed = 0
        total_tokens = 0
        total_ms = 0.0
        fails: list[str] = []
        for c in cases:
            t0 = time.perf_counter()
            ctx = fn(c["messages"], c["query"])
            total_ms += (time.perf_counter() - t0) * 1000.0
            total_tokens += _est_tokens(ctx)
            low = ctx.lower()
            ok = all(m.lower() in low for m in c["must_contain"]) and all(
                m.lower() not in low for m in c["must_not_contain"]
            )
            if ok:
                passed += 1
            else:
                fails.append(c["id"])
        summary.append((name, passed, len(cases), total_tokens / len(cases), total_ms / len(cases), fails))

    print(f"{'Strategy':<24} {'PASS':>8} {'Avg Tok':>9} {'Avg ms':>9}  Failed")
    print("-" * 82)
    for name, p, n, avg_tok, avg_ms, fails in summary:
        print(f"{name:<24} {p:>3}/{n:<4} {avg_tok:>9.1f} {avg_ms:>9.3f}  {', '.join(fails) if fails else '-'}")


if __name__ == "__main__":
    main()
