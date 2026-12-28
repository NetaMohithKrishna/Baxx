from __future__ import annotations
from core.output import emit

from functools import lru_cache
import logging
import os
import threading

from core.intent_engine import ROUTE_SEEDS

logger = logging.getLogger(__name__)
_LOAD_LOCK = threading.RLock()
_WARMUP_STARTED = False
_QUIET_WARMUP = False


MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


DEFAULT_CANDIDATES = (
    "factual_question",
    "explanation",
    "comparison",
    "coding",
    "follow_up",
    "general_chat",
    "clarification",
)


# Dedicated semantic anchors.
#
# These are intentionally different from the normal
# Semantic Router seeds. Their job is to give the
# embedding model strong examples of the meaning
# represented by each canonical intent.
RERANK_ANCHORS = {
    "factual_question": [
        "what is UART",
        "what is SPI",
        "what is CAN",
        "what is an ESP32",
        "what does GPIO mean",
        "define this technology",
        "what does this component do",
        "tell me what this is",
    ],

    "explanation": [
        "explain how UART works",
        "how does SPI work",
        "how does CAN work",
        "explain how this technology works",
        "how does this system operate",
        "how is this implemented",
        "walk me through how it works",
        "teach me how this works",
    ],

    "comparison": [
        "compare CAN and UART",
        "compare UART and SPI",
        "what is the difference between CAN and UART",
        "what is the difference between UART and SPI",
        "how are CAN and UART different",
        "how are these two technologies different",
        "CAN versus UART",
        "which is better, CAN or UART",
        "what are the differences between these two",
    ],

    "coding": [
        "write C code for UART",
        "write code for SPI",
        "show me code for this",
        "implement this in C",
        "write Python code for this",
        "generate Verilog for this",
        "how do I implement this in code",
        "give me an example program",
    ],

    "follow_up": [
        "what about SPI",
        "how about CAN",
        "what about that",
        "tell me more about it",
        "explain more",
        "go into more detail",
        "continue from your previous answer",
        "what about the other one",
        "and what about this",
    ],

    "general_chat": [
        "how are you",
        "how are you doing",
        "how is it going",
        "let's talk",
        "I just want to chat",
        "talk with me",
        "say something interesting",
    ],

    "clarification": [
        "what do you mean by that",
        "can you clarify that",
        "what exactly do you mean",
        "which part do you mean",
        "can you explain what you meant",
        "can you rephrase that",
        "I don't understand what you mean",
    ],
}


@lru_cache(maxsize=1)
def _load_model():
    with _LOAD_LOCK:
        import torch
        from sentence_transformers import SentenceTransformer

        _want_cuda = os.environ.get("BAXX_RERANKER_DEVICE", "").strip().lower() == "cuda"
        _force_cpu = os.environ.get("BAXX_ACCELERATOR", "").strip().lower() == "cpu"
        device = (
            "cuda"
            if (_want_cuda and torch.cuda.is_available() and not _force_cpu)
            else "cpu"
        )

        if _QUIET_WARMUP:
            logger.debug("[RERANKER] Background-loading %s on %s", MODEL_NAME, device)
        else:
            emit(f"[RERANKER] Loading {MODEL_NAME} on {device}")

        return SentenceTransformer(
            MODEL_NAME,
            device=device,
        )


@lru_cache(maxsize=1)
def _seed_data():
    intent_names = []
    seed_texts = []
    all_intents = tuple(dict.fromkeys([*DEFAULT_CANDIDATES, *ROUTE_SEEDS.keys()]))

    for intent in all_intents:
        anchors = []
        seen_local = set()
        for phrase in (*RERANK_ANCHORS.get(intent, []), *ROUTE_SEEDS.get(intent, [])):
            low = phrase.strip().lower()
            if low and low not in seen_local:
                seen_local.add(low)
                anchors.append(phrase)

        for seed in anchors:
            intent_names.append(intent)
            seed_texts.append(seed)

    return (
        tuple(intent_names),
        tuple(seed_texts),
    )


@lru_cache(maxsize=1)
def _seed_embeddings():
    with _LOAD_LOCK:
        model = _load_model()

        intent_names, seed_texts = _seed_data()

        embeddings = model.encode(
            list(seed_texts),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

        return (
            intent_names,
            embeddings,
        )


def is_reranker_warm() -> bool:
    """Return True if the reranker model and seed embeddings are already cached."""
    return bool(_seed_embeddings.cache_info().currsize > 0)


def warmup_reranker(*, background: bool = True, quiet: bool = True) -> threading.Thread | None:
    """Preload the NLU reranker model and anchor embeddings so mid-session turns stay instant."""
    global _WARMUP_STARTED
    if is_reranker_warm():
        return None
    if background and (
        os.environ.get("BAXX_SKIP_WARMUP", "").strip() == "1"
        or os.environ.get("PYTEST_CURRENT_TEST")
    ):
        return None

    def _run() -> None:
        global _QUIET_WARMUP
        with _LOAD_LOCK:
            prev_quiet = _QUIET_WARMUP
            _QUIET_WARMUP = bool(quiet)
            try:
                _seed_embeddings()
            except Exception as exc:
                logger.debug("Reranker warmup skipped: %s", exc)
            finally:
                _QUIET_WARMUP = prev_quiet

    if not background:
        _run()
        return None

    with _LOAD_LOCK:
        if _WARMUP_STARTED or is_reranker_warm():
            return None
        _WARMUP_STARTED = True
        th = threading.Thread(target=_run, name="baxx-reranker-warmup", daemon=True)
        th.start()
        return th


def rerank(
    text: str,
    candidates: tuple[str, ...] = DEFAULT_CANDIDATES,
    top_k: int = 3,
) -> list[tuple[str, float]]:

    model = _load_model()

    all_intents, all_embeddings = (
        _seed_embeddings()
    )

    allowed = set(candidates)

    selected = [
        i
        for i, intent in enumerate(all_intents)
        if intent in allowed
    ]

    if not selected:
        return []

    query_embedding = model.encode(
        [text],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )[0]

    scores = (
        all_embeddings[selected]
        @ query_embedding
    )

    best_by_intent = {}

    for index, score in zip(
        selected,
        scores,
    ):

        intent = all_intents[index]
        score = float(score)

        previous = best_by_intent.get(
            intent
        )

        if previous is None or score > previous:
            best_by_intent[intent] = score

    ranked = sorted(
        best_by_intent.items(),
        key=lambda item: item[1],
        reverse=True,
    )

    return ranked[:top_k]


def best_match(
    text: str,
    candidates: tuple[str, ...] = DEFAULT_CANDIDATES,
) -> tuple[str | None, float]:

    ranked = rerank(
        text,
        candidates=candidates,
        top_k=1,
    )

    if not ranked:
        return None, 0.0

    return ranked[0]
