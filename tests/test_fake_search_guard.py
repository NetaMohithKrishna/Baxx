"""Unit tests for the output-side fake-search recovery guard."""

from __future__ import annotations

from types import SimpleNamespace

from core.turn_handler.fake_search_guard import (
    looks_like_fake_search,
    recover_with_live_research,
)


def test_detects_pretend_search_prose() -> None:
    assert looks_like_fake_search('[Researching: "Python 3.12 tomllib official documentation"]') is True
    assert looks_like_fake_search("To find sources, let me conduct a search for you.") is True
    assert looks_like_fake_search("I will perform a web search to check the latest version.") is True
    assert looks_like_fake_search(
        "To provide you with the current stock price of NVIDIA, I would need to perform a web search. Would you like me to do that for you?"
    ) is True
    assert looks_like_fake_search("Would you like me to do a web search for that?") is True
    assert looks_like_fake_search("/research Python 3.12 tomllib") is True
    assert looks_like_fake_search("Python 3.11 added tomllib to the standard library.") is False


def test_recover_extracts_research_answer_field_not_repr() -> None:
    from dataclasses import dataclass

    @dataclass
    class _FakeResearchAnswer:
        answer: str

    class _RM:
        def research(self, query: str, max_sources: int = 5):
            return _FakeResearchAnswer(answer="Clean grounded summary with [S1]")

    fake_baxx = SimpleNamespace(_get_research_manager=lambda: _RM())
    out = recover_with_live_research(fake_baxx, "python tomllib", "/research python tomllib")
    assert out == "Clean grounded summary with [S1]"
    assert "ResearchAnswer(" not in out


def test_recover_propagates_toolgate_permission_denial() -> None:
    class _DeniedRM:
        def research(self, query: str, max_sources: int = 5):
            raise PermissionError("policy:deny")

    fake_baxx = SimpleNamespace(_get_research_manager=lambda: _DeniedRM())
    out = recover_with_live_research(
        fake_baxx,
        "What is the stock price of nvidia now?",
        "I would need to perform a web search. Would you like me to do that for you?",
    )
    assert out is not None and "ToolGate" in out and "policy:deny" in out


def test_recover_with_live_research_invokes_manager_and_returns_grounded_text() -> None:
    calls: list[str] = []

    class _FakeRM:
        def research(self, query: str, max_sources: int = 5):
            calls.append(query)
            return SimpleNamespace(text="tomllib was added in Python 3.11 [S1] https://docs.python.org/3/library/tomllib.html")

    fake_baxx = SimpleNamespace(_get_research_manager=lambda: _FakeRM())
    out = recover_with_live_research(
        fake_baxx,
        "Find 2 credible sources on Python 3.12 tomllib with URLs.",
        'To find credible sources, let me conduct a search for you. [Researching: "tomllib"]',
    )
    assert calls == ["Find 2 credible sources on Python 3.12 tomllib with URLs."]
    assert out is not None and "https://docs.python.org/3/library/tomllib.html" in out


def test_recover_skips_normal_answers() -> None:
    fake_baxx = SimpleNamespace(_get_research_manager=lambda: (_ for _ in ()).throw(AssertionError("should not call")))
    assert recover_with_live_research(fake_baxx, "2 + 2", "The answer is 4.") is None
