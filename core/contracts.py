"""Typed Pydantic v2 contracts for Baxx's routing, MCP tool calls, and browser action plans."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TurnDecision(BaseModel):
    """Typed routing decision returned by `_resolve_route_and_prechecks()`."""

    model_config = ConfigDict(extra="ignore")

    handled_early: bool = False
    route: str = "llm"
    intent: str | None = None
    source: str = "hard"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    expression: str | None = None
    memory_text: str | None = None
    memory_query: str | None = None
    direct_text: str | None = None
    raw_data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("route", mode="before")
    @classmethod
    def _clean_route(cls, v: Any) -> str:
        s = str(v or "").strip()
        return s or "llm"

    @field_validator("confidence", mode="before")
    @classmethod
    def _clamp_conf(cls, v: Any) -> float:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, f))

    def to_dispatch_data(self) -> dict[str, Any]:
        """Return normalized dict view for CapabilityDispatcher."""
        out = dict(self.raw_data or {})
        if self.intent is not None:
            out["intent"] = self.intent
        if self.expression is not None:
            out["expression"] = self.expression
        if self.memory_text is not None:
            out["memory_text"] = self.memory_text
        if self.memory_query is not None:
            out["memory_query"] = self.memory_query
        if self.direct_text is not None:
            out["text"] = self.direct_text
        out.setdefault("source", self.source)
        out.setdefault("confidence", self.confidence)
        return out


class MCPToolCallContract(BaseModel):
    """Validated MCP tool invocation parsed from local LLM output."""

    model_config = ConfigDict(extra="ignore")

    server: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)

    @field_validator("server", "tool")
    @classmethod
    def _non_empty_ident(cls, v: str) -> str:
        clean = str(v or "").strip()
        if not clean or any(ord(ch) < 32 for ch in clean):
            raise ValueError("Invalid MCP identifier")
        return clean


AllowedBrowserAction = Literal[
    "fill",
    "click",
    "press_enter",
    "select",
    "check",
    "scroll",
    "goto",
    "submit",
]


class BrowserActionContract(BaseModel):
    """Validated single DOM action for Comet-Lite."""

    model_config = ConfigDict(extra="ignore")

    action: AllowedBrowserAction
    ref: str | None = None
    selector: str | None = None
    label: str | None = None
    name: str | None = None
    text: str | None = None
    value: str | None = None
    url: str | None = None
    direction: str | None = None

    @field_validator("action", mode="before")
    @classmethod
    def _norm_action(cls, v: Any) -> str:
        return str(v or "").strip().lower()

    @field_validator("ref", "selector", "label", "name", "text", "value", "url", "direction", mode="before")
    @classmethod
    def _bound_str(cls, v: Any) -> str | None:
        if v in (None, ""):
            return None
        return str(v)[:300]

    def to_action_dict(self) -> dict[str, str]:
        return self.model_dump(exclude_none=True)


class BrowserPlanContract(BaseModel):
    """Validated Comet-Lite step plan returned by the local action planner."""

    model_config = ConfigDict(extra="ignore")

    done: bool = False
    reason: str = ""
    actions: list[BrowserActionContract] = Field(default_factory=list)

    @field_validator("reason", mode="before")
    @classmethod
    def _clip_reason(cls, v: Any) -> str:
        return str(v or "")[:160]


class RouterResult(BaseModel):
    """Typed classification contract returned by `Router.route_structured()`."""

    model_config = ConfigDict(extra="allow")

    route: str = "llm"
    intent: str | None = None
    source: str = "hard"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    expression: str | None = None
    text: str | None = None

    @field_validator("route", mode="before")
    @classmethod
    def _clean_route(cls, v: Any) -> str:
        return str(v or "").strip() or "llm"

    @field_validator("intent", mode="before")
    @classmethod
    def _clean_intent(cls, v: Any) -> str | None:
        if v is None:
            return None
        s = str(v).strip()
        return s or None

    @field_validator("confidence", mode="before")
    @classmethod
    def _clamp_conf(cls, v: Any) -> float:
        try:
            return max(0.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return 0.0


class DispatchResult(BaseModel):
    """Typed execution outcome returned by `CapabilityDispatcher.dispatch_structured()`."""

    model_config = ConfigDict(extra="ignore")

    dispatched: bool = False
    output: str | None = None
    capability: str | None = None
    tool_name: str | None = None
    blocked: bool = False
    reason: str = ""


class SearchRequest(BaseModel):
    """Narrow typed contract passed to any pluggable SearchAdapter."""

    model_config = ConfigDict(extra="ignore")

    query: str
    user_prompt: str = ""
    depth: Literal["normal", "deep"] = "normal"
    max_results: int = Field(default=5, ge=1, le=20)

    @field_validator("query", mode="before")
    @classmethod
    def _clean_query(cls, v: Any) -> str:
        s = str(v or "").strip()
        if not s:
            raise ValueError("Search query must not be empty")
        return s[:500]


class SearchResultContract(BaseModel):
    """Narrow typed outcome returned by any pluggable SearchAdapter."""

    model_config = ConfigDict(extra="ignore")

    ok: bool = True
    answer: str = ""
    sources: list[str] = Field(default_factory=list)
    route: str = "research"
    error: str = ""
    captcha_url: str = ""
    captcha_title: str = ""


class CodingRequest(BaseModel):
    """Narrow typed contract passed to any pluggable CodingAdapter."""

    model_config = ConfigDict(extra="ignore")

    task: str
    workspace: str
    backend: str = "direct"

    @field_validator("task", mode="before")
    @classmethod
    def _clean_task(cls, v: Any) -> str:
        s = str(v or "").strip()
        if not s:
            raise ValueError("Coding task must not be empty")
        return s


class CodingResultContract(BaseModel):
    """Narrow typed outcome returned by any pluggable CodingAdapter."""

    model_config = ConfigDict(extra="ignore")

    ok: bool = True
    output: str = ""
    workspace: str = ""
    route: str = "coding_agent"
    blocked: bool = False
    error: str = ""


