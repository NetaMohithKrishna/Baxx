"""Composable Browser Skill Cards (tiny prompt presets for Comet-Lite synthesis).

Inspired by Opera Neon Skill Cards, capped at 2 active cards per call so prompt
overhead stays tiny (~40-60 tokens) on local 4 GB VRAM models (Qwen2.5-7B).
"""

from __future__ import annotations

from dataclasses import dataclass

MAX_ACTIVE_CARDS = 2


@dataclass(frozen=True)
class BrowserSkillCard:
    slug: str
    title: str
    instruction: str


BUILTIN_BROWSER_CARDS: dict[str, BrowserSkillCard] = {
    "compare_table": BrowserSkillCard(
        slug="compare_table",
        title="Comparison Table",
        instruction=(
            "Format the answer as a concise Markdown comparison table with clear columns "
            "for each option and a 1-line recommendation grounded only in the sources."
        ),
    ),
    "pull_specs": BrowserSkillCard(
        slug="pull_specs",
        title="Pull Specs",
        instruction=(
            "Extract only concrete specifications, numbers, versions, prices, and limits "
            "as compact bullet points; mark missing fields as 'Not stated'."
        ),
    ),
    "fact_check": BrowserSkillCard(
        slug="fact_check",
        title="Fact Check",
        instruction=(
            "Separate verified claims (with [S#] citation) from unverified or conflicting claims. "
            "Never infer facts that are not explicitly present in the fetched excerpts."
        ),
    ),
    "extract_links": BrowserSkillCard(
        slug="extract_links",
        title="Extract Links",
        instruction=(
            "List the most relevant source links as `[Title](URL) — 1-line takeaway`, "
            "keeping only URLs actually seen in the fetched pages."
        ),
    ),
}


def list_browser_cards() -> list[BrowserSkillCard]:
    return list(BUILTIN_BROWSER_CARDS.values())


def resolve_browser_cards(names: list[str] | tuple[str, ...] | None) -> list[BrowserSkillCard]:
    """Resolve up to MAX_ACTIVE_CARDS known card slugs, ignoring duplicates/unknowns."""
    if not names:
        return []
    out: list[BrowserSkillCard] = []
    seen: set[str] = set()
    for raw in names:
        slug = str(raw or "").strip().lower().replace("-", "_")
        if not slug or slug in seen:
            continue
        card = BUILTIN_BROWSER_CARDS.get(slug)
        if card is None:
            continue
        seen.add(slug)
        out.append(card)
        if len(out) >= MAX_ACTIVE_CARDS:
            break
    return out


def format_cards_for_prompt(names: list[str] | tuple[str, ...] | None) -> str:
    """Return a compact 2-3 line prompt block for the active Browser Skill Cards."""
    cards = resolve_browser_cards(names)
    if not cards:
        return ""
    lines = ["Active Browser Skill Cards:"]
    for c in cards:
        lines.append(f"- {c.title}: {c.instruction}")
    return "\n".join(lines)
