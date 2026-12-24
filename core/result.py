"""Unified typed Result / error envelope for Baxx tools, APIs, browser, and subsystems.

Designed for incremental adoption across new and touched code without a risky
big-bang rewrite of existing call sites.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    code: str = "OK"
    retryable: bool = False
    data: Any = None
    error: str = ""
    artifacts: tuple[str, ...] = ()
    gate_decision: str = ""

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["artifacts"] = list(self.artifacts)
        return out

    @classmethod
    def success(
        cls,
        data: Any = None,
        *,
        code: str = "OK",
        artifacts: tuple[str, ...] = (),
        gate_decision: str = "allow",
    ) -> "ToolResult":
        return cls(
            ok=True,
            code=code,
            retryable=False,
            data=data,
            error="",
            artifacts=tuple(artifacts),
            gate_decision=gate_decision,
        )

    @classmethod
    def failure(
        cls,
        code: str,
        error: str,
        *,
        retryable: bool = False,
        data: Any = None,
        gate_decision: str = "",
    ) -> "ToolResult":
        return cls(
            ok=False,
            code=code,
            retryable=bool(retryable),
            data=data,
            error=str(error or ""),
            artifacts=(),
            gate_decision=gate_decision,
        )
