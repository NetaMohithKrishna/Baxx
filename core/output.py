"""Pure output-capture boundary for decoupling core/ from direct print().

Library modules call `emit(...)` instead of `print(...)`:
  - Callers wanting pure return values (Web UI, APIs, tests) use
    `with capture_output() as buf:` or the `run_*()` wrappers.
  - CLI callers with no active capture context stream straight to stdout
    with zero behavior change.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator


class OutputBuffer:
    """Collects emitted text lines for a single command or turn."""

    def __init__(self) -> None:
        self._lines: list[str] = []

    def emit(self, *args: object, sep: str = " ") -> None:
        self._lines.append(sep.join(str(a) for a in args))

    def text(self) -> str:
        return "\n".join(self._lines)

    @property
    def lines(self) -> list[str]:
        return list(self._lines)


_ACTIVE_BUFFER: ContextVar[OutputBuffer | None] = ContextVar(
    "baxx_active_output_buffer",
    default=None,
)


def emit(*args: object, sep: str = " ") -> None:
    """Emit user-facing output to the active capture buffer, or stdout if none."""
    buf = _ACTIVE_BUFFER.get()
    if buf is not None:
        buf.emit(*args, sep=sep)
        return
    print(*args, sep=sep)


@contextmanager
def capture_output() -> Iterator[OutputBuffer]:
    """Capture all `emit()` calls in the current context into an `OutputBuffer`."""
    buf = OutputBuffer()
    token = _ACTIVE_BUFFER.set(buf)
    try:
        yield buf
    finally:
        _ACTIVE_BUFFER.reset(token)
