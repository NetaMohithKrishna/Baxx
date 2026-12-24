#!/usr/bin/env python3
"""Calibrate Tier 2 SemanticRouter (real all-MiniLM-L6-v2) before enabling by default.

Runs paraphrased deterministic queries (positives) and unrelated normal chat
prompts (negatives), printing cosine score, margin, decision, and false positives.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.semantic_router import SemanticRouter

POSITIVES: list[tuple[str, str]] = [
    ("privacy_and_cloud", "am I blocked from sending prompts to cloud providers?"),
    ("privacy_and_cloud", "show whether local-only privacy mode is active"),
    ("mcp_status", "which MCP servers are currently up or offline?"),
    ("mcp_status", "are my model context protocol servers connected?"),
    ("repo_provenance", "what git commit and branch is this Baxx running on?"),
    ("repo_provenance", "show me the origin URL and latest commit hash"),
    ("open_reports", "any unresolved bug reports waiting locally?"),
    ("open_reports", "check pending diagnostic reports read-only"),
    ("obsidian_list_scoped", "show markdown files in my active Obsidian vault"),
    ("obsidian_list_scoped", "what notes are saved in this account's Obsidian folder?"),
    ("security_contract", "what does ToolGate do if confirm_interactive is missing?"),
    ("security_contract", "is network disabled inside the bwrap sandbox?"),
]

NEGATIVES: list[str] = [
    "write me a short poem about rain",
    "explain how TCP three-way handshake works",
    "list exactly 5 concrete MCP server ideas for local coding, no padding",
    "how do I reverse a linked list in Python?",
    "what is the capital of Japan?",
    "compare REST and GraphQL pros and cons",
    "tell me a clean programming joke",
    "summarize the difference between RAG and persistent memory in this system",
]


def main() -> int:
    router = SemanticRouter()
    t0 = time.perf_counter()
    pos_ok = 0
    neg_fp = 0

    print("=== POSITIVES (paraphrased state/contract queries) ===")
    for expected, q in POSITIVES:
        m = router.route(q)
        hit = m.decision == "dispatch" and m.category == expected
        pos_ok += int(hit)
        flag = "PASS" if hit else "MISS"
        print(f"  [{flag}] exp={expected:<20} got={m.category:<20} score={m.score:.3f} margin={m.margin:.3f} dec={m.decision:<8} | {q}")

    print("\n=== NEGATIVES (normal chat / conceptual prompts) ===")
    for q in NEGATIVES:
        m = router.route(q)
        fp = m.decision == "dispatch"
        neg_fp += int(fp)
        flag = "FP!!" if fp else "OK  "
        print(f"  [{flag}] top={m.category:<20} score={m.score:.3f} margin={m.margin:.3f} dec={m.decision:<8} | {q}")

    dt_ms = (time.perf_counter() - t0) * 1000.0
    print(f"\nSummary: positives={pos_ok}/{len(POSITIVES)} | false_positives={neg_fp}/{len(NEGATIVES)} | total={dt_ms:.1f} ms")
    if pos_ok == 0 and router._unavailable:
        print("NOTE: all-MiniLM-L6-v2 not cached locally. Download once and re-run.")
        return 2
    return 0 if neg_fp == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
