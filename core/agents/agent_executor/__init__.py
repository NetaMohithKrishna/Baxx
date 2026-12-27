"""Agent executor package (backward-compatible facade over focused mixins)."""

from __future__ import annotations

from .cloud_reports import _CloudReportsMixin
from .execution import _ExecutionMixin
from .models import DEFAULT_TEST_COMMAND, ExecutionResult, _MAX_USER_RETRIES
from .verification import _VerificationMixin
from .waves import _WavesMixin


class AgentExecutor(_WavesMixin, _CloudReportsMixin, _ExecutionMixin, _VerificationMixin):
    """Walks a TodoList and executes each item with checkpointing and bounded retries."""


__all__ = [
    "AgentExecutor",
    "DEFAULT_TEST_COMMAND",
    "ExecutionResult",
    "_MAX_USER_RETRIES",
]
