"""Zero-VRAM curated recipe retriever injected only on coding/task turns.

Loads `data/recipes/verified_recipes.json` lazily once, scores recipes with
fast lexical token/tag overlap (<1 ms, no embedding model), and returns at
most `top_k=2` compact recipes capped under a strict character budget.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.config import BASE_DIR

RECIPES_PATH: Path = BASE_DIR / "data" / "recipes" / "verified_recipes.json"

_STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "your", "about", "what", "how", "can", "could", "would", "should", "into",
    "write", "give", "show", "make", "code", "python", "script", "function",
    "using", "use", "need", "want", "help", "fix", "add", "run", "one", "all",
})

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_CACHE: list["Recipe"] | None = None
_INDEX_CACHE: list[tuple[frozenset[str], frozenset[str], frozenset[str], "Recipe"]] | None = None


@dataclass(frozen=True)
class Recipe:
    id: str
    title: str
    category: str
    tags: tuple[str, ...]
    when_to_use: str
    snippet: str


def _tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in _TOKEN_RE.findall((text or "").lower())
        if len(tok) >= 2 and tok not in _STOPWORDS
    }


def _build_index(items: list[Recipe]) -> list[tuple[frozenset[str], frozenset[str], frozenset[str], Recipe]]:
    return [
        (
            frozenset(_tokenize(" ".join(rec.tags))),
            frozenset(_tokenize(rec.title)),
            frozenset(_tokenize(rec.when_to_use)),
            rec,
        )
        for rec in items
    ]


def load_recipes(path: Path | None = None) -> list[Recipe]:
    global _CACHE, _INDEX_CACHE
    if path is None and _CACHE is not None:
        return list(_CACHE)
    target = path or RECIPES_PATH
    if not target.is_file():
        return []
    raw: list[dict[str, Any]] = json.loads(target.read_text(encoding="utf-8"))
    items = [
        Recipe(
            id=str(r["id"]),
            title=str(r["title"]),
            category=str(r.get("category") or "general"),
            tags=tuple(str(t).lower() for t in (r.get("tags") or ())),
            when_to_use=str(r.get("when_to_use") or ""),
            snippet=str(r.get("snippet") or ""),
        )
        for r in raw
    ]
    if path is None:
        _CACHE = items
        _INDEX_CACHE = _build_index(items)
    return list(items)


def search_recipes(
    query: str,
    *,
    top_k: int = 2,
    min_score: float = 2.0,
    path: Path | None = None,
) -> list[Recipe]:
    """Return up to `top_k` verified recipes matching `query`."""
    q_toks = _tokenize(query)
    if not q_toks or top_k <= 0:
        return []
    if path is None:
        if _INDEX_CACHE is None:
            load_recipes()
        index = _INDEX_CACHE or []
    else:
        index = _build_index(load_recipes(path))
    scored: list[tuple[float, str, Recipe]] = []
    for tag_toks, title_toks, body_toks, rec in index:
        score = (
            2.5 * len(q_toks & tag_toks)
            + 2.0 * len(q_toks & title_toks)
            + 1.0 * len(q_toks & body_toks)
        )
        if score >= min_score:
            scored.append((score, rec.id, rec))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [r for _s, _id, r in scored[:top_k]]


def format_recipes_context(
    recipes: list[Recipe],
    *,
    max_total_chars: int = 1100,
) -> str:
    """Format top recipes compactly within `max_total_chars` (~250 tokens)."""
    if not recipes:
        return ""
    lines = ["Verified coding/CLI recipes (adapt carefully, do not invent APIs):"]
    used = len(lines[0])
    for rec in recipes:
        block = f"- [{rec.id}] {rec.title}: {rec.when_to_use}\n  {rec.snippet.strip()}"
        if len(lines) > 1 and used + len(block) + 1 > max_total_chars:
            break
        if len(block) > max_total_chars:
            block = block[: max_total_chars - 1].rstrip() + "…"
        lines.append(block)
        used += len(block) + 1
    return "\n".join(lines)
