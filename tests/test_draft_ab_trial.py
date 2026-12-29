"""Unit tests for the randomized 0.5B draft A/B sleep-wake scheduler."""

from __future__ import annotations

import os
import random
from pathlib import Path
from unittest.mock import patch

from core.compute import draft_ab_trial as dat


def test_draft_ab_cycles_off_and_on_randomly_and_logs(tmp_path: Path) -> None:
    state_f = tmp_path / "state.json"
    log_f = tmp_path / "trial.jsonl"
    fake_model = tmp_path / "draft.gguf"
    fake_model.write_bytes(b"gguf")

    with (
        patch.dict(os.environ, {"BAXX_DRAFT_MODEL": "ab"}, clear=False),
        patch.object(dat, "_STATE_FILE", state_f),
        patch.object(dat, "_LOG_FILE", log_f),
        patch.object(dat, "DEFAULT_DRAFT_PATH", fake_model),
    ):
        assert dat.resolve_active_draft_path() is None  # starts sleeping (off)
        rng = random.Random(42)
        flips = 0
        saw_on = False
        for _ in range(25):
            if dat.resolve_active_draft_path() == fake_model:
                saw_on = True
            if dat.record_draft_trial_turn(None, route="llm", latency_ms=1200.0, output_chars=240, rng=rng):
                flips += 1
        assert flips >= 2
        assert saw_on is True
        summary = dat.summarize_draft_trial(log_f)
        assert summary["off"]["turns"] + summary["on"]["turns"] == 25
        assert summary["off"]["turns"] > 0 and summary["on"]["turns"] > 0


def test_draft_ab_respects_explicit_off(tmp_path: Path) -> None:
    fake_model = tmp_path / "draft.gguf"
    fake_model.write_bytes(b"gguf")
    with (
        patch.dict(os.environ, {"BAXX_DRAFT_MODEL": "0"}, clear=False),
        patch.object(dat, "DEFAULT_DRAFT_PATH", fake_model),
    ):
        assert dat.resolve_active_draft_path() is None
        assert dat.record_draft_trial_turn(None, route="llm", latency_ms=500.0, output_chars=100) is False
