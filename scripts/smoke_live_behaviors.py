#!/usr/bin/env python3
"""Reusable live 7B smoke check for Baxx's newest behaviors.

Usage (from repo root, with port 8080 free):
    .venv-trial/bin/python scripts/smoke_live_behaviors.py

Tests:
  1. Bulk-list paging ("give 100 more tools") -> pauses at ~15-20 items,
     then typing "continue" resumes in-place at N + 1 without a new prompt.
  2. 3-tier sliding window history on a 6+ turn conversation.
  3. Tier 3 GrammarRouter trigger when Tier 2 lands in the "clarify" band.
  4. Verified coding recipe injection (top-2 from data/recipes/verified_recipes.json).
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _check_bulk_list_and_continuation(baxx) -> tuple[bool, str, float]:
    t0 = time.perf_counter()
    baxx.handle("give 100 more tools")
    pending = getattr(baxx, "_pending_continuation", None)
    first_reply = str((pending or {}).get("reply") or "")
    nums_before = [int(n) for n in re.findall(r"(?m)^\s*(\d+)[.)]\s+", first_reply)]
    if pending is None:
        return False, "expected _pending_continuation to be armed after bulk list", (time.perf_counter() - t0) * 1000

    msg_count_before = len(baxx.conversation.get_messages())
    baxx.handle("continue")
    msg_count_after = len(baxx.conversation.get_messages())
    elapsed = (time.perf_counter() - t0) * 1000
    if msg_count_after != msg_count_before:
        return False, f"expected in-place continuation ({msg_count_before} msgs), got {msg_count_after}", elapsed
    last_reply = str(
        baxx.conversation.get_messages()[-1].get("content", "")
        if isinstance(baxx.conversation.get_messages()[-1], dict)
        else getattr(baxx.conversation.get_messages()[-1], "content", "")
    )
    if len(last_reply) <= len(first_reply):
        return False, f"history was not updated in place (len={len(first_reply)}->{len(last_reply)})", elapsed
    if nums_before and f"{nums_before[-1] + 1}." not in last_reply:
        return False, f"did not continue past item {nums_before[-1]}", elapsed
    return True, f"armed=True, in_place=True, len={len(first_reply)}->{len(last_reply)}", elapsed


def _check_three_tier_history() -> tuple[bool, str, float]:
    from core.prompt_builder import build_three_tier_history

    t0 = time.perf_counter()
    msgs = [
        {"role": "user", "content": "Configure bwrap sandbox without network access"},
        {"role": "assistant", "content": "Use --unshare-net on bwrap."},
        {"role": "user", "content": "My preferred language is Zig"},
        {"role": "assistant", "content": "Noted Zig."},
        {"role": "user", "content": "List MCP servers"},
        {"role": "assistant", "content": "6 offline."},
        {"role": "user", "content": "Check privacy level"},
        {"role": "assistant", "content": "local_only"},
    ]
    w = build_three_tier_history(msgs, "remind me about that bwrap sandbox network rule")
    elapsed = (time.perf_counter() - t0) * 1000
    ok = bool(w["summary"]) and bool(w["recalled"]) and "bwrap" in w["recalled"][0]["user"].lower()
    return ok, f"recent={len(w['recent'])}, recalled={len(w['recalled'])}, summary_chars={len(w['summary'])}", elapsed


def _check_tier3_grammar_router(baxx) -> tuple[bool, str, float]:
    from core.grammar_router import GrammarRouter

    t0 = time.perf_counter()
    gr = GrammarRouter(llm=baxx.llm)
    dec = gr.route("give me a rundown of installed protocol tool servers")
    elapsed = (time.perf_counter() - t0) * 1000
    ok = dec.valid and dec.route == "mcp_status"
    return ok, f"route={dec.route}, valid={dec.valid}", elapsed


def _check_recipe_injection() -> tuple[bool, str, float]:
    from core.recipes import format_recipes_context, search_recipes

    t0 = time.perf_counter()
    hits = search_recipes("write python atomic json file safely", top_k=2)
    ctx = format_recipes_context(hits)
    elapsed = (time.perf_counter() - t0) * 1000
    ok = bool(hits) and hits[0].id == "py-01" and len(ctx) <= 1100
    return ok, f"top={[h.id for h in hits]}, chars={len(ctx)}", elapsed


def main() -> int:
    from baxx import Baxx

    results: list[tuple[str, bool, str, float]] = []
    for label, fn in (
        ("3-tier history window (offline)", _check_three_tier_history),
        ("70-recipe injection (offline)", _check_recipe_injection),
    ):
        ok, detail, ms = fn()
        results.append((label, ok, detail, ms))

    with Baxx() as baxx:
        baxx.runtime.start()
        for label, fn in (
            ("Tier 3 GrammarRouter (live 7B)", _check_tier3_grammar_router),
            ("Bulk list + in-place continue (live 7B)", _check_bulk_list_and_continuation),
        ):
            ok, detail, ms = fn(baxx)
            results.append((label, ok, detail, ms))

    print("\n=== BAXX LIVE BEHAVIOR SMOKE ===")
    passed = 0
    for label, ok, detail, ms in results:
        tag = "PASS" if ok else "FAIL"
        passed += int(ok)
        print(f"[{tag}] {label:<40} {ms:7.1f}ms | {detail}")
    print(f"Summary: {passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
