"""Resumable checkpointed task state machine & retrieval-only artifact store.

Designed for single-slot local hardware (`slots: 1`, `n_ctx: 6144`, ~9.6 tok/s):
  - Checkpoints progress atomically after every step (`task_state.json`).
  - Keeps raw logs/blobs out of prompts via `ArtifactStore` (state stores ONLY
    `id` + 1-line tag; slices are pulled on demand via `read_slice()`).
  - Enforces bounded retries per leaf AND duplicate-error escalation so a failing
    step can never loop forever burning GPU cycles.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

VALID_STATUSES = ("pending", "running", "done", "failed", "blocked")


@dataclass
class TaskStep:
    step_id: str
    description: str
    status: str = "pending"
    retries: int = 0
    max_retries: int = 2
    last_error: str = ""
    last_error_hash: str = ""
    artifact_ids: list[str] = field(default_factory=list)
    updated_at: float = 0.0


@dataclass(frozen=True)
class ArtifactRef:
    artifact_id: str
    tag: str
    line_count: int
    byte_size: int


class ArtifactStore:
    """Disk-backed artifact store with a strict retrieval-only contract."""

    def __init__(self, root_dir: str | Path) -> None:
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self._refs: dict[str, ArtifactRef] = {}

    def put(self, artifact_id: str, content: str, *, tag: str) -> ArtifactRef:
        clean_id = "".join(c for c in artifact_id if c.isalnum() or c in ("_", "-", "."))
        if not clean_id:
            raise ValueError(f"Invalid artifact_id: {artifact_id!r}")
        data = str(content or "")
        path = self.root_dir / f"{clean_id}.txt"
        tmp = self.root_dir / f".{clean_id}.tmp"
        tmp.write_text(data, encoding="utf-8")
        os.replace(tmp, path)
        one_line_tag = " ".join((tag or "").split())[:100]
        ref = ArtifactRef(
            artifact_id=clean_id,
            tag=one_line_tag,
            line_count=data.count("\n") + (1 if data else 0),
            byte_size=len(data.encode("utf-8")),
        )
        self._refs[clean_id] = ref
        return ref

    def read_slice(self, artifact_id: str, *, start_line: int = 1, end_line: int = 80) -> str:
        clean_id = "".join(c for c in artifact_id if c.isalnum() or c in ("_", "-", "."))
        path = self.root_dir / f"{clean_id}.txt"
        if not path.is_file():
            raise FileNotFoundError(f"Artifact not found: {artifact_id!r}")
        s = max(1, int(start_line))
        e = max(s, int(end_line))
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        picked = lines[s - 1 : e]
        return "\n".join(f"{s + i}: {line}" for i, line in enumerate(picked))

    def list_refs(self, *, max_items: int = 12) -> list[ArtifactRef]:
        items = list(self._refs.values())
        return items[-max(1, int(max_items)) :]


def _error_hash(err: str) -> str:
    norm = " ".join((err or "").lower().split())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


class TaskStateScopeError(ValueError):
    """Raised when resuming a TaskState checkpoint from an incompatible scope."""


class TaskState:
    """Atomic, resumable task queue with verifier-gated bounded retries."""

    def __init__(
        self,
        state_path: str | Path,
        *,
        goal: str = "",
        steps: list[TaskStep] | None = None,
        artifacts_dir: str | Path | None = None,
        scope: dict[str, str] | None = None,
    ) -> None:
        self.state_path = Path(state_path)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.goal = goal
        self.steps: list[TaskStep] = list(steps or [])
        self.artifacts = ArtifactStore(artifacts_dir or (self.state_path.parent / "artifacts"))
        self.cursor: int = 0
        self.artifact_index: list[dict[str, Any]] = []
        self.scope: dict[str, str] = dict(scope or {})

    def add_step(self, step_id: str, description: str, *, max_retries: int = 2) -> TaskStep:
        step = TaskStep(step_id=step_id, description=description, max_retries=max(0, int(max_retries)))
        self.steps.append(step)
        return step

    def record_artifact(self, artifact_id: str, content: str, *, tag: str) -> ArtifactRef:
        ref = self.artifacts.put(artifact_id, content, tag=tag)
        # Keep only ID + 1-line tag in checkpoint index (never raw content).
        self.artifact_index = [a for a in self.artifact_index if a.get("id") != ref.artifact_id]
        self.artifact_index.append({"id": ref.artifact_id, "tag": ref.tag, "lines": ref.line_count})
        return ref

    def next_pending(self) -> TaskStep | None:
        for idx, step in enumerate(self.steps):
            if step.status == "pending":
                self.cursor = idx
                return step
        return None

    def save(self) -> None:
        payload = {
            "goal": self.goal,
            "scope": self.scope,
            "cursor": self.cursor,
            "steps": [asdict(s) for s in self.steps],
            "artifact_index": self.artifact_index,
            "saved_at": time.time(),
        }
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    @classmethod
    def load(
        cls,
        state_path: str | Path,
        *,
        artifacts_dir: str | Path | None = None,
        expected_scope: dict[str, str] | None = None,
        allow_workspace_rebind: bool = False,
    ) -> "TaskState":
        p = Path(state_path)
        data = json.loads(p.read_text(encoding="utf-8"))
        saved_scope = data.get("scope") if isinstance(data.get("scope"), dict) else {}
        if expected_scope:
            for key in ("account_id", "privacy_level"):
                exp_val = expected_scope.get(key)
                sav_val = saved_scope.get(key)
                if exp_val is not None and sav_val is not None and str(exp_val) != str(sav_val):
                    raise TaskStateScopeError(
                        f"TaskState scope mismatch on {key}: saved={sav_val!r} != expected={exp_val!r}"
                    )
            exp_ws = expected_scope.get("workspace_root")
            sav_ws = saved_scope.get("workspace_root")
            if (
                not allow_workspace_rebind
                and exp_ws is not None
                and sav_ws is not None
                and str(exp_ws) != str(sav_ws)
            ):
                raise TaskStateScopeError(
                    f"TaskState workspace_root mismatch: saved={sav_ws!r} != expected={exp_ws!r} "
                    "(pass allow_workspace_rebind=True to rebind)"
                )
        st = cls(
            p,
            goal=str(data.get("goal") or ""),
            artifacts_dir=artifacts_dir,
            scope=saved_scope,
        )
        st.cursor = int(data.get("cursor") or 0)
        st.artifact_index = list(data.get("artifact_index") or [])
        st.steps = [TaskStep(**row) for row in (data.get("steps") or [])]
        return st

    def compact_view(self, *, max_artifacts: int = 8) -> dict[str, Any]:
        """Minimal O(1) snapshot safe to inject into a single-step prompt."""
        return {
            "goal": self.goal,
            "scope": self.scope,
            "done": [s.step_id for s in self.steps if s.status == "done"],
            "blocked": [s.step_id for s in self.steps if s.status == "blocked"],
            "pending": [s.step_id for s in self.steps if s.status == "pending"],
            "artifacts": self.artifact_index[-max(1, int(max_artifacts)) :],
        }

    def run_next_step(
        self,
        executor: Callable[[TaskStep, dict[str, Any]], str],
        verifier: Callable[[TaskStep, str], tuple[bool, str]],
        *,
        store_output_as_artifact: bool = True,
    ) -> tuple[TaskStep | None, bool, str]:
        """Execute & verify the next pending leaf with bounded retry + duplicate-error block."""
        step = self.next_pending()
        if step is None:
            return None, True, "all_done"

        step.status = "running"
        step.updated_at = time.time()
        self.save()

        try:
            output = executor(step, self.compact_view())
        except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
            output = ""
        else:
            ok, detail = verifier(step, output)

        if ok:
            step.status = "done"
            step.last_error = ""
            step.last_error_hash = ""
            if store_output_as_artifact and output:
                ref = self.record_artifact(f"{step.step_id}_out", output, tag=f"output of {step.step_id}")
                if ref.artifact_id not in step.artifact_ids:
                    step.artifact_ids.append(ref.artifact_id)
            step.updated_at = time.time()
            self.save()
            return step, True, detail or "verified"

        err_hash = _error_hash(detail)
        duplicate_error = bool(step.last_error_hash and err_hash == step.last_error_hash)
        step.last_error = str(detail)[:400]
        step.last_error_hash = err_hash
        step.updated_at = time.time()

        if duplicate_error or step.retries >= step.max_retries:
            step.status = "blocked"
            reason = "duplicate_error_escalated" if duplicate_error else "max_retries_exceeded"
            self.save()
            return step, False, f"{reason}: {step.last_error}"

        step.retries += 1
        step.status = "pending"
        self.save()
        return step, False, f"retry_scheduled({step.retries}/{step.max_retries}): {step.last_error}"
