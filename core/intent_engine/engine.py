from __future__ import annotations

from functools import lru_cache
from typing import Optional

from .models import IntentResult, ROUTE_SEEDS, _norm
from .rules_actions import _hard_intent_actions
from .rules_core import _hard_intent_core
from .rules_domain import _hard_intent_domain


def _hard_intent(
    text: str,
    previous_intent: Optional[str] = None,
    previous_text: str = "",
) -> Optional[IntentResult]:
    s = _norm(text)
    for fn in (_hard_intent_core, _hard_intent_domain, _hard_intent_actions):
        res = fn(s, text, previous_intent=previous_intent, previous_text=previous_text)
        if res is not None:
            return res
    return None


# ============================================================
# Semantic Router
# ============================================================

@lru_cache(maxsize=1)
def _build_semantic_router():
    """Build semantic router; return None if unavailable.

    The semantic router is optional. Any ImportError or API
    mismatch (e.g. installed semantic_router 1.x has a
    different class name) degrades gracefully to hard rules
    + reranker + LLM fallback.
    """
    try:
        from semantic_router import Route
        from semantic_router.routers import SemanticRouter
        from semantic_router.encoders import FastEmbedEncoder
    except ImportError:
        return None

    try:
        routes = [
            Route(
                name=name,
                utterances=utterances,
            )
            for name, utterances in ROUTE_SEEDS.items()
        ]
        encoder = FastEmbedEncoder()
        return SemanticRouter(
            encoder=encoder,
            routes=routes,
            auto_sync="local",
        )
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        return None


# ============================================================
# Public engine
# ============================================================

class IntentEngine:
    """
    Baxx production intent engine.

    Classification uses:
      1. deterministic rules
      2. conversation context
      3. local Semantic Router

    It never calls an LLM.
    """

    def __init__(self):
        self._router = None

    def _get_router(self):
        if self._router is None:
            self._router = _build_semantic_router()
        return self._router

    def _should_rerank(
        self,
        text: str,
        semantic_intent: str,
        previous_intent: Optional[str] = None,
    ) -> bool:

        s = _norm(text)

        # Skip cold-loading the MiniLM reranker on tiny or clearly non-routing
        # formatting/writing/meta prompts (e.g. L01, L04, L11, L13).
        _skip_rerank_cues = (
            "strictly valid json",
            "raw json",
            "repair this broken json",
            "write a ",
            "status summary",
            "training_pairs",
            "do not export",
            "more tools",
            "poem",
            "haiku",
            "joke",
            "story",
        )
        if any(cue in s for cue in _skip_rerank_cues):
            return False
        if semantic_intent == "unknown" and len(s.split()) <= 4:
            return False

        # Only load/run the MiniLM reranker when the prompt actually has an
        # ambiguity/comparison cue (stops cold loads on ordinary unknown turns).
        ambiguity_cues = (
            "difference between",
            "difference among",
            "different",
            "versus",
            " vs ",
            "compare ",
            "how does ",
            "how do ",
            "how is ",
            "how are ",
            "in what way",
            "what about ",
            "how about ",
            "tell me more",
            "more details",
            "what do you mean",
            "what exactly",
            "explain ",
        )

        if not any(
            cue in s
            for cue in ambiguity_cues
        ):
            return False

        return semantic_intent in {
            "factual_question",
            "explanation",
            "comparison",
            "follow_up",
            "unknown",
        }

    @staticmethod
    def _reranker_candidates(
        text: str,
        previous_intent: Optional[str] = None,
    ) -> tuple[str, ...]:

        s = _norm(text)

        if (
            "difference between" in s
            or "difference among" in s
            or "compare " in s
            or " versus " in f" {s} "
            or " vs " in f" {s} "
            or "different" in s
        ):
            return (
                "comparison",
                "explanation",
                "factual_question",
            )

        if (
            s.startswith("what about ")
            or s.startswith("how about ")
            or s.startswith("tell me more")
            or s.startswith("explain more")
            or "what do you mean" in s
            or "what exactly" in s
        ):
            return (
                "follow_up",
                "clarification",
                "explanation",
                "factual_question",
                "comparison",
            )

        if (
            s.startswith("how does ")
            or s.startswith("how do ")
            or s.startswith("how is ")
            or s.startswith("how are ")
            or s.startswith("in what way")
            or s.startswith("explain ")
        ):
            return (
                "explanation",
                "factual_question",
                "comparison",
                "coding",
            )

        return (
            "factual_question",
            "explanation",
            "comparison",
            "coding",
            "follow_up",
            "general_chat",
            "clarification",
        )

    def classify(
        self,
        user_input: str,
        previous_user: str = "",
        previous_intent: Optional[str] = None,
    ) -> IntentResult:

        user_input = user_input.strip()

        if not user_input:
            return IntentResult(
                "unknown",
                "hard",
                1.0,
            )

        hard = _hard_intent(
            user_input,
            previous_intent=previous_intent,
            previous_text=previous_user,
        )

        if hard is not None:
            return hard

        router = self._get_router()

        if router is None:
            semantic_intent = "unknown"
        else:
            try:
                result = router(user_input)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                result = None
            semantic_intent = (
                "unknown" if result is None else result.name
            )

        if self._should_rerank(
            user_input,
            semantic_intent,
            previous_intent=previous_intent,
        ):
            try:
                from core.nlu.reranker import rerank

                if router is None and semantic_intent == "unknown":
                    # Only fuzzy-rerank semantic/conversational intents; keep exact
                    # date_time/calculation/device_action deterministic so phrases
                    # like "today is my birthday" never misfire into date/time tools.
                    candidates = tuple(
                        k for k in ROUTE_SEEDS.keys()
                        if k not in ("date_time", "calculation", "device_action", "memory_write", "memory_delete")
                    )
                else:
                    candidates = self._reranker_candidates(
                        user_input,
                        previous_intent=previous_intent,
                    )

                ranked = rerank(
                    user_input,
                    candidates=candidates,
                    top_k=2,
                )

                if ranked:
                    best_intent, best_score = ranked[0]

                    second_score = (
                        ranked[1][1]
                        if len(ranked) > 1
                        else 0.0
                    )

                    margin = (
                        best_score - second_score
                    )

                    min_score = 0.52 if router is None else 0.65
                    min_margin = 0.04 if router is None else 0.08
                    if (
                        best_score >= min_score
                        and margin >= min_margin
                    ):
                        return IntentResult(
                            intent=best_intent,
                            source="reranker",
                            confidence=best_score,
                        )

            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                # Reranker is optional. Fall back to the
                # existing semantic result if unavailable.
                pass

        if semantic_intent == "unknown":
            return IntentResult(
                "unknown",
                "semantic",
                0.0,
            )

        return IntentResult(
            intent=semantic_intent,
            source="semantic",
            confidence=1.0,
        )


intent_engine = IntentEngine()
