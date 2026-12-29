"""Unit tests for unified follow-up query resolution and expanded short-turn history budget."""

from __future__ import annotations

from types import SimpleNamespace

from core.history_budget import history_budget_for_prompt
from core.turn_handler.followup_query import resolve_followup_query


def _baxx_with_history(items: list[tuple[str, str]]):
    return SimpleNamespace(
        conversation=SimpleNamespace(
            messages=[{"role": r, "content": c} for r, c in items]
        )
    )


def test_resolves_bare_web_search_followup() -> None:
    b = _baxx_with_history([
        ("user", "What is the stock price of nvidia now?"),
        ("assistant", "I would need to perform a web search."),
        ("user", "Yes"),
        ("assistant", "How can I assist?"),
    ])
    assert resolve_followup_query("Do that web search", b) == "the stock price of nvidia now"


def test_resolves_pronoun_followup_for_research() -> None:
    b = _baxx_with_history([
        ("user", "Search about nvidia stock price"),
        ("assistant", "Recent prices fluctuated..."),
    ])
    got = resolve_followup_query("How is the stock price of this now compared to previous 3 years", b)
    assert "nvidia stock price" in got.lower()
    assert "previous 3 years" in got.lower()


def test_standalone_query_passes_through_unchanged() -> None:
    b = _baxx_with_history([("user", "Search about nvidia stock price")])
    assert resolve_followup_query("What is Python 3.12 tomllib?", b) == "What is Python 3.12 tomllib?"


def test_short_turn_history_budget_floor() -> None:
    b = history_budget_for_prompt("I want the names not its abilities")
    assert b["recent_messages"] >= 6
    assert b["recent_total_chars"] >= 2000
    assert b["recent_assistant_chars"] >= 500
