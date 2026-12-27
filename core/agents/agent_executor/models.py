"""Shared constants and ExecutionResult dataclass for AgentExecutor."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Any

from ..todo import TodoItem, TodoStatus

DEFAULT_TEST_COMMAND = f"{sys.executable} -m pytest -v"
_MAX_USER_RETRIES = 3


@dataclass
class ExecutionResult:
    source_prompt: str
    items: list[TodoItem]
    success: bool
    elapsed_seconds: float
    summary: str
    aborted: bool = False
    report_id: str | None = None
    report_path: str | None = None

    def to_dict(self) -> dict:
        return {
            "source_prompt": self.source_prompt,
            "success": self.success,
            "aborted": self.aborted,
            "elapsed_seconds": self.elapsed_seconds,
            "summary": self.summary,
            "items": [i.to_dict() for i in self.items],
            "report_id": self.report_id,
            "report_path": self.report_path,
        }

    def format_human(self) -> str:
        icons = {
            TodoStatus.DONE: "✓",
            TodoStatus.SKIPPED: "-",
            TodoStatus.FAILED: "✗",
            TodoStatus.NEEDS_USER: "?",
            TodoStatus.ESCALATED: "!",
            TodoStatus.PENDING: " ",
            TodoStatus.IN_PROGRESS: "…",
        }
        lines = [
            f"Plan: {self.source_prompt}",
            f"Result: {'SUCCESS' if self.success else 'FAILED'}"
            + (" (aborted)" if self.aborted else ""),
            f"Elapsed: {self.elapsed_seconds:.1f}s",
            f"Summary: {self.summary}",
        ]
        if self.report_id:
            lines.append(f"Report: {self.report_id} ({self.report_path})")
        lines.append("")
        for item in self.items:
            icon = icons.get(item.status, "?")
            lines.append(
                f"  [{icon}] {item.id}. {item.description}  "
                f"({item.status.value})"
            )
            if item.error:
                err_txt = item.error.strip()
                snippet = err_txt if len(err_txt) <= 280 else ("…" + err_txt[-280:])
                lines.append(f"      error: {snippet}")
        return "\n".join(lines)
