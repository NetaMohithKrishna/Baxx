"""Pure, lazy declarative handler registry for Tier 1 / Tier 2 / Tier 3 routing.

Design invariants:
  - Zero heavy imports at module or decorator time (stdlib only).
  - Explicit `source` ("builtin" | "mcp" | "plugin") and `enabled` kill-switch.
  - Monotonic `revision` counter so Tier 2 (MiniLM) and Tier 3 (GBNF) caches
    automatically invalidate whenever handlers change.
  - Untrusted external (`mcp` / `plugin`) descriptions and examples are
    stripped to plain single-line text and hard-capped in length and count.
  - Explicit `ensure_builtins_loaded()` prevents import-order gaps.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

HandlerFn = Callable[[Any, str], Any]

VALID_TRUST_KINDS: frozenset[str] = frozenset(
    {"runtime_state", "tool_verified", "user", "guard"}
)
VALID_SOURCES: frozenset[str] = frozenset({"builtin", "mcp", "plugin"})

MAX_EXTERNAL_DESC_LEN = 120
MAX_EXTERNAL_EXAMPLE_LEN = 120
MAX_EXTERNAL_EXAMPLES = 5

ESCAPE_HATCH_ROUTES: tuple[str, ...] = ("clarify", "llm_synthesis")

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_HTML_TAG_RE = re.compile(r"<[^>]{0,120}>")
_WS_RE = re.compile(r"\s+")
_NORM_RE = re.compile(r"[^a-z0-9\s]+")


def sanitize_external_text(text: str, max_len: int = MAX_EXTERNAL_DESC_LEN) -> str:
    """Strip control chars, tags, backticks, and newlines; cap length."""
    cleaned = _CTRL_RE.sub(" ", str(text or ""))
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("```", " ").replace("`", "").replace('"', "'")
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def normalize_example(text: str) -> str:
    """Lowercase alphanumeric form used for exact collision checks."""
    return _WS_RE.sub(" ", _NORM_RE.sub(" ", str(text or "").lower())).strip()


@dataclass(frozen=True)
class HandlerSpec:
    name: str
    execute: HandlerFn
    trust_kind: str = "tool_verified"
    description: str = ""
    examples: tuple[str, ...] = ()
    fallback_prompt: str | None = None
    priority: int = 100
    source: str = "builtin"
    enabled: bool = True
    allow_semantic: bool = True
    allow_grammar: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RegistryCollision:
    kind: str  # "duplicate_name" | "duplicate_example"
    detail: str
    handlers: tuple[str, ...]


class HandlerRegistry:
    """Thread-safe declarative registry with revision tracking & validation."""

    def __init__(self, *, autoload_builtins: bool = False) -> None:
        self._lock = threading.RLock()
        self._specs: dict[str, HandlerSpec] = {}
        self._revision: int = 0
        self._autoload_builtins = autoload_builtins
        self._builtins_loaded = False
        self._loading_builtins = False

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    def ensure_builtins_loaded(self) -> None:
        """Lazily import builtin deterministic handlers exactly once."""
        if not self._autoload_builtins:
            return
        with self._lock:
            if self._builtins_loaded or self._loading_builtins:
                return
            self._loading_builtins = True
        try:
            import core.deterministic_handlers  # noqa: F401
        finally:
            with self._lock:
                self._loading_builtins = False
                self._builtins_loaded = True

    def register(
        self,
        spec: HandlerSpec,
        *,
        replace: bool = False,
    ) -> HandlerSpec:
        name = str(spec.name or "").strip()
        if not name:
            raise ValueError("HandlerSpec.name must be non-empty")
        if spec.trust_kind not in VALID_TRUST_KINDS:
            raise ValueError(
                f"Invalid trust_kind {spec.trust_kind!r} for handler {name!r}; "
                f"expected one of {sorted(VALID_TRUST_KINDS)}"
            )
        if spec.source not in VALID_SOURCES:
            raise ValueError(
                f"Invalid source {spec.source!r} for handler {name!r}; "
                f"expected one of {sorted(VALID_SOURCES)}"
            )
        if not callable(spec.execute):
            raise TypeError(f"HandlerSpec.execute must be callable for {name!r}")

        if spec.source in ("mcp", "plugin"):
            desc = sanitize_external_text(spec.description, MAX_EXTERNAL_DESC_LEN)
            exs = tuple(
                s
                for s in (
                    sanitize_external_text(e, MAX_EXTERNAL_EXAMPLE_LEN)
                    for e in spec.examples[:MAX_EXTERNAL_EXAMPLES]
                )
                if s
            )
            normalized_spec = HandlerSpec(
                name=name,
                execute=spec.execute,
                trust_kind=spec.trust_kind,
                description=desc,
                examples=exs,
                fallback_prompt=spec.fallback_prompt,
                priority=int(spec.priority),
                source=spec.source,
                enabled=bool(spec.enabled),
                allow_semantic=bool(spec.allow_semantic),
                allow_grammar=bool(spec.allow_grammar),
                metadata=dict(spec.metadata),
            )
        else:
            normalized_spec = HandlerSpec(
                name=name,
                execute=spec.execute,
                trust_kind=spec.trust_kind,
                description=str(spec.description or "").strip(),
                examples=tuple(str(e).strip() for e in spec.examples if str(e).strip()),
                fallback_prompt=spec.fallback_prompt,
                priority=int(spec.priority),
                source=spec.source,
                enabled=bool(spec.enabled),
                allow_semantic=bool(spec.allow_semantic),
                allow_grammar=bool(spec.allow_grammar),
                metadata=dict(spec.metadata),
            )

        with self._lock:
            if name in self._specs and not replace:
                raise ValueError(f"Duplicate handler registration for name={name!r}")
            self._specs[name] = normalized_spec
            self._revision += 1
        return normalized_spec

    def unregister(self, name: str) -> bool:
        with self._lock:
            removed = self._specs.pop(name, None) is not None
            if removed:
                self._revision += 1
            return removed

    def set_enabled(self, name: str, enabled: bool) -> bool:
        with self._lock:
            spec = self._specs.get(name)
            if spec is None:
                return False
            new_enabled = bool(enabled)
            if spec.enabled == new_enabled:
                return True
            self._specs[name] = HandlerSpec(
                name=spec.name,
                execute=spec.execute,
                trust_kind=spec.trust_kind,
                description=spec.description,
                examples=spec.examples,
                fallback_prompt=spec.fallback_prompt,
                priority=spec.priority,
                source=spec.source,
                enabled=new_enabled,
                allow_semantic=spec.allow_semantic,
                allow_grammar=spec.allow_grammar,
                metadata=dict(spec.metadata),
            )
            self._revision += 1
            return True

    def clear(self, *, source: str | None = None) -> None:
        with self._lock:
            if source is None:
                if self._specs:
                    self._specs.clear()
                    self._revision += 1
                self._builtins_loaded = False
                return
            to_remove = [k for k, v in self._specs.items() if v.source == source]
            for k in to_remove:
                del self._specs[k]
            if to_remove:
                self._revision += 1

    def get(self, name: str, *, include_disabled: bool = False) -> HandlerSpec | None:
        self.ensure_builtins_loaded()
        with self._lock:
            spec = self._specs.get(name)
            if spec is None:
                return None
            if not include_disabled and not spec.enabled:
                return None
            return spec

    def all_specs(self, *, include_disabled: bool = False) -> tuple[HandlerSpec, ...]:
        self.ensure_builtins_loaded()
        with self._lock:
            items = [
                s for s in self._specs.values() if include_disabled or s.enabled
            ]
        items.sort(key=lambda s: (s.priority, s.name))
        return tuple(items)

    def semantic_examples(self) -> dict[str, tuple[str, ...]]:
        return {
            s.name: s.examples
            for s in self.all_specs()
            if s.allow_semantic and s.examples
        }

    def grammar_specs(self) -> tuple[HandlerSpec, ...]:
        return tuple(s for s in self.all_specs() if s.allow_grammar)

    def find_collisions(self) -> list[RegistryCollision]:
        """Detect identical normalized examples across enabled handlers."""
        self.ensure_builtins_loaded()
        collisions: list[RegistryCollision] = []
        seen_examples: dict[str, str] = {}
        for spec in self.all_specs(include_disabled=False):
            for ex in spec.examples:
                norm = normalize_example(ex)
                if not norm:
                    continue
                prev = seen_examples.get(norm)
                if prev is not None and prev != spec.name:
                    collisions.append(
                        RegistryCollision(
                            kind="duplicate_example",
                            detail=f"Normalized example {norm!r} shared by {prev!r} and {spec.name!r}",
                            handlers=(prev, spec.name),
                        )
                    )
                else:
                    seen_examples[norm] = spec.name
        return collisions


REGISTRY = HandlerRegistry(autoload_builtins=True)


def get_registry() -> HandlerRegistry:
    return REGISTRY


# Single source of truth for deterministic capability-alias patterns shared by
# `core/router.py` and Tier 1 handlers (avoids duplicate regex ownership).
_CAP_NOTES_LIST_RE = re.compile(r"^(?:list|show|view) (?:my )?(?:obsidian |markdown )?notes\??$")
_CAP_NOTES_READ_RE = re.compile(
    r"^read (?:my )?(?:obsidian |markdown )?note (?:titled |called )?['\"]?([^'\"]+)['\"]?\??$"
)
_CAP_RAG_SEARCH_RE = re.compile(
    r"^(?:search|query) (?:my )?(?:knowledge base|local database|rag|documents) (?:for |about )?['\"]?([^'\"]+)['\"]?\??$"
)


def match_capability_alias(lower: str) -> tuple[str, dict[str, Any]] | None:
    """Match canonical notes/RAG commands from one central pattern definition."""
    q = (lower or "").strip()
    if _CAP_NOTES_LIST_RE.match(q):
        return "obsidian_list", {"intent": "obsidian_list", "source": "hard", "confidence": 1.0}
    m_read = _CAP_NOTES_READ_RE.match(q)
    if m_read:
        return "obsidian_read", {
            "intent": "obsidian_read",
            "note": m_read.group(1).strip(),
            "source": "hard",
            "confidence": 1.0,
        }
    m_rag = _CAP_RAG_SEARCH_RE.match(q)
    if m_rag:
        return "rag_query", {
            "intent": "rag_query",
            "query": m_rag.group(1).strip(),
            "source": "hard",
            "confidence": 1.0,
        }
    return None


def register_handler(
    *,
    name: str,
    trust_kind: str = "tool_verified",
    description: str = "",
    examples: tuple[str, ...] = (),
    fallback_prompt: str | None = None,
    priority: int = 100,
    source: str = "builtin",
    enabled: bool = True,
    allow_semantic: bool = True,
    allow_grammar: bool = True,
    replace: bool = False,
    registry: HandlerRegistry | None = None,
    metadata: dict[str, Any] | None = None,
) -> Callable[[HandlerFn], HandlerFn]:
    """Decorator registering a handler without importing heavy runtime deps."""
    target = registry or REGISTRY

    def _decorator(fn: HandlerFn) -> HandlerFn:
        target.register(
            HandlerSpec(
                name=name,
                execute=fn,
                trust_kind=trust_kind,
                description=description,
                examples=tuple(examples),
                fallback_prompt=fallback_prompt,
                priority=priority,
                source=source,
                enabled=enabled,
                allow_semantic=allow_semantic,
                allow_grammar=allow_grammar,
                metadata=dict(metadata or {}),
            ),
            replace=replace,
        )
        return fn

    return _decorator
