"""Unit tests for core/task_state.py (checkpointing, retrieval-only artifacts, bounded retries)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.task_state import ArtifactStore, TaskState


def test_artifact_store_retrieval_only_and_slices(tmp_path: Path):
    store = ArtifactStore(tmp_path / "arts")
    body = "\n".join(f"line-{i}" for i in range(1, 201))
    ref = store.put("pytest_log", body, tag="500-line pytest failure log")
    assert ref.line_count == 200
    assert len(ref.tag) <= 100
    sl = store.read_slice("pytest_log", start_line=10, end_line=12)
    assert sl == "10: line-10\n11: line-11\n12: line-12"


def test_task_state_checkpoint_resume_and_bounded_retries(tmp_path: Path):
    sp = tmp_path / "task_state.json"
    st = TaskState(sp, goal="build and verify")
    st.add_step("s1", "parse input", max_retries=2)
    st.add_step("s2", "run verifier", max_retries=2)
    st.save()

    # Reload from disk (simulates crash/restart resume).
    resumed = TaskState.load(sp)
    step, ok, _ = resumed.run_next_step(
        executor=lambda s, _v: f"done {s.step_id}",
        verifier=lambda _s, out: ("done" in out, "ok"),
    )
    assert step is not None and step.step_id == "s1" and ok is True
    assert resumed.compact_view()["done"] == ["s1"]
    assert resumed.compact_view()["pending"] == ["s2"]

    # Duplicate error escalates immediately to blocked (does not spin forever).
    s2, ok1, msg1 = resumed.run_next_step(
        executor=lambda _s, _v: "bad",
        verifier=lambda _s, _out: (False, "same error"),
    )
    assert s2 is not None and ok1 is False and "retry_scheduled" in msg1

    s2b, ok2, msg2 = resumed.run_next_step(
        executor=lambda _s, _v: "bad",
        verifier=lambda _s, _out: (False, "same error"),
    )
    assert s2b is not None and ok2 is False and s2b.status == "blocked"
    assert "duplicate_error_escalated" in msg2


def test_task_state_max_retries_exceeded_on_changing_errors(tmp_path: Path):
    st = TaskState(tmp_path / "t.json", goal="retry cap")
    st.add_step("s1", "flaky", max_retries=1)
    st.run_next_step(lambda _s, _v: "x", lambda _s, _o: (False, "err A"))
    s, ok, msg = st.run_next_step(lambda _s, _v: "x", lambda _s, _o: (False, "err B"))
    assert s is not None and ok is False and s.status == "blocked"
    assert "max_retries_exceeded" in msg


def test_task_state_scope_mismatch_refused_and_workspace_rebind(tmp_path: Path):
    import pytest
    from core.task_state import TaskStateScopeError

    sp = tmp_path / "scoped.json"
    st = TaskState(
        sp,
        goal="scoped",
        scope={"account_id": "account_1", "privacy_level": "local_only", "workspace_root": "/ws/a"},
    )
    st.save()

    with pytest.raises(TaskStateScopeError, match="account_id"):
        TaskState.load(sp, expected_scope={"account_id": "account_2", "privacy_level": "local_only", "workspace_root": "/ws/a"})

    with pytest.raises(TaskStateScopeError, match="privacy_level"):
        TaskState.load(sp, expected_scope={"account_id": "account_1", "privacy_level": "any", "workspace_root": "/ws/a"})

    with pytest.raises(TaskStateScopeError, match="workspace_root"):
        TaskState.load(sp, expected_scope={"account_id": "account_1", "privacy_level": "local_only", "workspace_root": "/ws/b"})

    rebound = TaskState.load(
        sp,
        expected_scope={"account_id": "account_1", "privacy_level": "local_only", "workspace_root": "/ws/b"},
        allow_workspace_rebind=True,
    )
    assert rebound.goal == "scoped"
