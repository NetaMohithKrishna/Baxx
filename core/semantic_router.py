"""Approach 5: MiniLM Embedding / Vector Similarity Router (Tier 2).

Sits immediately after Tier 1 (`core/deterministic_handlers.py`) to catch
paraphrased state/status/tool/contract queries without touching the 7B LLM
and without loading a second model into VRAM (reuses `tools.rag`'s shared
`all-MiniLM-L6-v2` singleton lazily).

Calibrated gating:
  - top1 >= HIGH_THRESHOLD (0.72) and (top1 - top2) >= MIN_MARGIN (0.08) -> "dispatch"
  - top1 >= CLARIFY_THRESHOLD (0.50)                                      -> "clarify"
  - otherwise                                                             -> "none"

Note: Embeddings are weak on negation and exact symbols, so safety guards,
exact math, and explicit side-effect blocks always stay in Tier 1 Python.
"""

from __future__ import annotations

import logging
import math
import os
import threading
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)

HIGH_THRESHOLD = 0.55
CLARIFY_THRESHOLD = 0.45
MIN_MARGIN = 0.15

EmbedFn = Callable[[list[str]], list[list[float]]]

# Derived dynamically from the central declarative handler registry.
# Kept as a module attribute for backwards compatibility with scripts/tests.
def get_canonical_examples() -> dict[str, tuple[str, ...]]:
    from core.handler_registry import get_registry

    return get_registry().semantic_examples()


CANONICAL_EXAMPLES: dict[str, tuple[str, ...]] = get_canonical_examples()


@dataclass(frozen=True)
class SemanticRouteMatch:
    category: str
    score: float
    second_score: float
    margin: float
    decision: str  # "dispatch" | "clarify" | "none"


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    denom = math.sqrt(na) * math.sqrt(nb)
    return (dot / denom) if denom > 0.0 else 0.0


def _default_embed(texts: list[str]) -> list[list[float]]:
    """Reuse `tools.rag`'s shared MiniLM singleton without loading a duplicate model."""
    import tools.rag as rag_mod

    with rag_mod._RAG_MODEL_LOCK:
        if rag_mod._SHARED_RAG_MODEL is None:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            from sentence_transformers import SentenceTransformer

            rag_mod._SHARED_RAG_MODEL = SentenceTransformer(
                "all-MiniLM-L6-v2",
                device="cpu",
                model_kwargs={"low_cpu_mem_usage": False},
            )
        model = rag_mod._SHARED_RAG_MODEL
    vecs = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [list(map(float, v)) for v in vecs]


class SemanticRouter:
    """Lazy MiniLM cosine-similarity router over canonical deterministic intents."""

    def __init__(
        self,
        examples: dict[str, tuple[str, ...]] | None = None,
        *,
        embed_fn: EmbedFn | None = None,
        high_threshold: float = HIGH_THRESHOLD,
        clarify_threshold: float = CLARIFY_THRESHOLD,
        min_margin: float = MIN_MARGIN,
        registry: Any = None,
    ) -> None:
        self._explicit_examples = examples
        self._registry = registry
        self.examples = examples if examples is not None else get_canonical_examples()
        self._embed_fn: EmbedFn = embed_fn or _default_embed
        self.high_threshold = float(high_threshold)
        self.clarify_threshold = float(clarify_threshold)
        self.min_margin = float(min_margin)
        self._lock = threading.Lock()
        self._index: list[tuple[str, list[float]]] | None = None
        self._index_revision: int = -1
        self._unavailable = False

    def _active_registry(self) -> Any:
        if self._registry is not None:
            return self._registry
        from core.handler_registry import get_registry

        return get_registry()

    def rebuild_index(self) -> bool:
        """Force a fresh index rebuild against the current registry snapshot."""
        with self._lock:
            self._index = None
            self._index_revision = -1
            self._unavailable = False
        return self._ensure_index()

    def _ensure_index(self) -> bool:
        current_rev = -1
        if self._explicit_examples is None:
            reg = self._active_registry()
            reg.ensure_builtins_loaded()
            current_rev = reg.revision
            if self._index is not None and self._index_revision == current_rev:
                return True
        elif self._index is not None:
            return True

        if self._unavailable and self._index_revision == current_rev:
            return False
        with self._lock:
            if self._explicit_examples is None:
                reg = self._active_registry()
                current_rev = reg.revision
                if self._index is not None and self._index_revision == current_rev:
                    return True
                self.examples = reg.semantic_examples()
            elif self._index is not None:
                return True
            if self._unavailable and self._index_revision == current_rev:
                return False

            labels: list[str] = []
            phrases: list[str] = []
            for cat, exs in self.examples.items():
                for ph in exs:
                    labels.append(cat)
                    phrases.append(ph)
            if not phrases:
                self._index = []
                self._index_revision = current_rev
                return True
            try:
                vecs = self._embed_fn(phrases)
                self._index = list(zip(labels, vecs))
                self._index_revision = current_rev
                self._unavailable = False
                return True
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                logger.debug("SemanticRouter unavailable (graceful fallback): %s", exc)
                self._unavailable = True
                self._index_revision = current_rev
                return False

    def rank_categories(self, text: str, top_k: int = 8) -> list[tuple[str, float]]:
        """Return top-K (category, cosine_score) pairs for Tier 3 GBNF pruning."""
        q = (text or "").strip()
        if not q or top_k <= 0 or not self._ensure_index() or not self._index:
            return []
        try:
            q_vec = self._embed_fn([q])[0]
        except (ImportError, OSError, RuntimeError, ValueError, IndexError) as exc:
            logger.debug("SemanticRouter rank encode failed: %s", exc)
            return []
        best_per_cat: dict[str, float] = {}
        for cat, vec in self._index:
            sim = _cosine(q_vec, vec)
            if cat not in best_per_cat or sim > best_per_cat[cat]:
                best_per_cat[cat] = sim
        ranked = sorted(best_per_cat.items(), key=lambda kv: kv[1], reverse=True)
        return [(cat, round(score, 4)) for cat, score in ranked[:top_k]]

    def route(self, text: str) -> SemanticRouteMatch:
        q = (text or "").strip()
        if not q or not self._ensure_index() or not self._index:
            return SemanticRouteMatch("", 0.0, 0.0, 0.0, "none")

        try:
            q_vec = self._embed_fn([q])[0]
        except (ImportError, OSError, RuntimeError, ValueError, IndexError) as exc:
            logger.debug("SemanticRouter encode failed: %s", exc)
            return SemanticRouteMatch("", 0.0, 0.0, 0.0, "none")

        best_per_cat: dict[str, float] = {}
        for cat, vec in self._index:
            sim = _cosine(q_vec, vec)
            if cat not in best_per_cat or sim > best_per_cat[cat]:
                best_per_cat[cat] = sim

        ranked = sorted(best_per_cat.items(), key=lambda kv: kv[1], reverse=True)
        top_cat, top_score = ranked[0]
        second_score = ranked[1][1] if len(ranked) > 1 else 0.0
        margin = round(top_score - second_score, 4)

        if top_score >= self.high_threshold and margin >= self.min_margin:
            decision = "dispatch"
        elif top_score >= self.clarify_threshold:
            decision = "clarify"
        else:
            decision = "none"

        return SemanticRouteMatch(
            category=top_cat,
            score=round(top_score, 4),
            second_score=round(second_score, 4),
            margin=margin,
            decision=decision,
        )


_DEFAULT_ROUTER: SemanticRouter | None = None
_DEFAULT_LOCK = threading.Lock()


def get_semantic_router() -> SemanticRouter:
    global _DEFAULT_ROUTER
    if _DEFAULT_ROUTER is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_ROUTER is None:
                _DEFAULT_ROUTER = SemanticRouter()
    return _DEFAULT_ROUTER
