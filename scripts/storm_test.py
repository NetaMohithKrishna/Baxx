import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.runtime import LLMRuntime
from core.research.deep_research import DeepResearchManager

rt = LLMRuntime()
started_by_us = False
if not rt.is_healthy():
    rt.start()
    started_by_us = True
else:
    print("Reusing already-running llama-server on :8080")

try:
    mgr = DeepResearchManager(
        max_personas=3,
        max_sources_per_question=3,
        max_evidence=6,
    )
    print("=" * 60)
    print("STORM deep research: llama.cpp GPU memory fitting")
    print("=" * 60)
    result = mgr.research("llama.cpp GPU memory fitting")

    print(f"\n--- personas ({len(result.plan.personas)}) ---")
    for p in result.plan.personas:
        print(f"  - {p}")

    print(f"\n--- questions ({len(result.plan.questions)}) ---")
    for q in result.plan.questions:
        print(f"  - {q}")

    print(f"\n--- evidence ({len(result.evidence)}) ---")
    for e in result.evidence:
        print(f"  S{e.source_rank}: {e.url}")

    print(f"\n--- verification checks ({len(result.verification.checks)}) ---")
    if result.verification.checks:
        for c in result.verification.checks[:5]:
            print(f"  S{c.left_source_rank} vs S{c.right_source_rank}: {c.relation}")
    else:
        print("  (none — verifier unavailable)")

    print(f"\n--- synthesis ({len(result.answer.answer)} chars) ---")
    print(result.answer.answer[:1000])
    print("...")

    assert len(result.plan.personas) >= 2
    assert len(result.plan.questions) >= 2
    assert len(result.evidence) >= 2
    assert len(result.answer.answer) >= 100
    assert "[S" in result.answer.answer
    print("\n✓ STORM deep research VERIFIED END-TO-END")
finally:
    if started_by_us:
        rt.stop()
    else:
        print("Leaving pre-existing llama-server running")
