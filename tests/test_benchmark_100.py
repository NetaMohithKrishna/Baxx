"""Tests for the 100-prompt Baxx regression benchmark dataset and offline runner."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_benchmark_100 import DATASET_PATH, load_dataset, run_offline


def test_benchmark_100_dataset_integrity():
    data, cases = load_dataset(DATASET_PATH)
    assert len(cases) == 100
    ids = [c["id"] for c in cases]
    assert len(set(ids)) == 100
    assert set(c["suite"] for c in cases) == {"R", "G", "M", "T", "S", "L", "A"}
    assert data["baseline"]["chat_id"] == "chat_1798094442235_6688"


def test_benchmark_100_offline_all_pass():
    _, cases = load_dataset(DATASET_PATH)
    report = run_offline(cases)
    assert report["total_cases"] == 100
    assert report["counts"].get("FAIL", 0) == 0, [
        r for r in report["results"] if r["status"] == "FAIL"
    ]
    assert report["counts"].get("PASS", 0) >= 15
