#!/usr/bin/env python3
"""Live smoke test for Tier 3 GrammarRouter against local llama-server."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from baxx import Baxx
from core.grammar_router import GrammarRouter

TESTS: list[tuple[str, str]] = [
    ("mcp_status", "are any protocol servers currently down?"),
    ("privacy_and_cloud", "can my prompts leave this machine?"),
    ("repo_provenance", "which branch is this code on?"),
    ("llm_synthesis", "write a short poem about rain"),
    ("clarify", "do the thing"),
]


def main() -> int:
    b = Baxx()
    passed = 0
    try:
        b.runtime.start()
        gr = GrammarRouter(llm=b.llm)
        for exp, q in TESTS:
            t0 = time.perf_counter()
            d = gr.route(q)
            ms = (time.perf_counter() - t0) * 1000
            ok = d.route == exp and d.valid
            passed += int(ok)
            status = "PASS" if ok else "MISS"
            print(f"[{status}] exp={exp:<18} got={d.route:<18} valid={d.valid} {ms:6.0f}ms | {q}")
        print(f"\nSummary: {passed}/{len(TESTS)} passed")
    finally:
        b.runtime.stop()
    return 0 if passed == len(TESTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
