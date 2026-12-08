"""Todo list data structures for Baxx's coding agent.

A user prompt is decomposed into a TodoList. Each TodoItem is one unit
of work with a kind that determines how it's handled:

  - code     → Aider edits + test
  - test     → same
  - fix      → repair of existing code
  - info     → plain LLM answer, no file changes
  - ask_user → block until user responds

Pure data. No I/O, no LLM calls.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class TodoKind(str, Enum):
    CODE = "code"
    COMPLEX = "complex"   # multi-file or substantial task — use handoff
    TEST = "test"
    FIX = "fix"
    INFO = "info"
    ASK_USER = "ask_user"


class TodoStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    ESCALATED = "escalated"
    NEEDS_USER = "needs_user"
    SKIPPED = "skipped"


_CODING_KINDS = {
    TodoKind.CODE,
    TodoKind.COMPLEX,
    TodoKind.TEST,
    TodoKind.FIX,
}


@dataclass
class TodoItem:
    id: int
    description: str
    kind: TodoKind
    status: TodoStatus = TodoStatus.PENDING

    depends_on: list[int] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    contract: str = ""
    attempts: list[dict[str, Any]] = field(default_factory=list)
    final_output: str | None = None
    error: str | None = None

    @property
    def is_coding(self) -> bool:
        return self.kind in _CODING_KINDS

    def start(self) -> None:
        self.status = TodoStatus.IN_PROGRESS

    def done(self, output: str | None = None) -> None:
        self.status = TodoStatus.DONE
        self.final_output = output

    def fail(self, error: str) -> None:
        self.status = TodoStatus.FAILED
        self.error = error

    def escalate(self, reason: str) -> None:
        self.status = TodoStatus.ESCALATED
        self.error = reason

    def needs_user(self, question: str) -> None:
        self.status = TodoStatus.NEEDS_USER
        self.error = question

    def record_attempt(
        self,
        stage: str,
        result: Any,
        notes: str = "",
    ) -> None:
        self.attempts.append({
            "stage": stage,
            "notes": notes,
            "result": str(result)[:500] if result is not None else None,
            "ts": time.time(),
        })

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "description": self.description,
            "kind": self.kind.value,
            "status": self.status.value,
            "depends_on": list(self.depends_on),
            "files": list(self.files),
            "contract": self.contract,
            "attempts": self.attempts,
            "final_output": self.final_output,
            "error": self.error,
        }


@dataclass
class TodoList:
    source_prompt: str
    items: list[TodoItem]
    created_at: float = field(default_factory=time.time)

    def pending(self) -> list[TodoItem]:
        return [i for i in self.items if i.status == TodoStatus.PENDING]

    def in_progress(self) -> TodoItem | None:
        for i in self.items:
            if i.status == TodoStatus.IN_PROGRESS:
                return i
        return None

    def failed(self) -> list[TodoItem]:
        return [
            i for i in self.items
            if i.status in (TodoStatus.FAILED, TodoStatus.ESCALATED)
        ]

    def needs_user(self) -> list[TodoItem]:
        return [i for i in self.items if i.status == TodoStatus.NEEDS_USER]

    def next_item(self) -> TodoItem | None:
        for i in self.items:
            if i.status == TodoStatus.PENDING:
                return i
        return None

    @property
    def is_complete(self) -> bool:
        return all(
            i.status in (
                TodoStatus.DONE,
                TodoStatus.SKIPPED,
                TodoStatus.FAILED,
                TodoStatus.ESCALATED,
                TodoStatus.NEEDS_USER,
            )
            for i in self.items
        )

    @property
    def all_done(self) -> bool:
        return all(i.status == TodoStatus.DONE for i in self.items)

    def summary(self) -> str:
        counts: dict[str, int] = {}
        for i in self.items:
            counts[i.status.value] = counts.get(i.status.value, 0) + 1
        return ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
