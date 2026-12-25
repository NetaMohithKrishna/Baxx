"""Held-out out-of-sample evaluation for Tier 2 SemanticRouter (real MiniLM)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

DATA_PATH = Path(__file__).resolve().parent / "semantic_router_heldout.json"


def _minilm_cached() -> bool:
    hub = Path.home() / ".cache" / "huggingface" / "hub"
    return any(hub.glob("models--sentence-transformers--all-MiniLM-L6-v2*")) if hub.is_dir() else False


@pytest.mark.skipif(not _minilm_cached(), reason="all-MiniLM-L6-v2 not cached locally")
def test_semantic_router_heldout_no_false_positives_and_recall_floor():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from core.semantic_router import SemanticRouter

    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    router = SemanticRouter()

    false_positives: list[tuple[str, str, float, float]] = []
    for item in data["negatives"]:
        q = item["query"]
        m = router.route(q)
        if m.decision == "dispatch":
            false_positives.append((q, m.category, m.score, m.margin))

    hits = 0
    misses: list[tuple[str, str, str, float, float]] = []
    for item in data["positives"]:
        q = item["query"]
        exp = item["expected"]
        m = router.route(q)
        if m.decision == "dispatch" and m.category == exp:
            hits += 1
        else:
            misses.append((exp, m.category, m.decision, m.score, m.margin))

    assert false_positives == [], f"Held-out false positives: {false_positives}"
    # Conservative out-of-sample floor: at least 75% strict dispatch accuracy
    # with zero false positives (never over-tune CANONICAL_EXAMPLES to this file).
    total = len(data["positives"])
    assert hits >= int(total * 0.75), (
        f"Held-out recall {hits}/{total} below 75% floor; misses={misses}"
    )
