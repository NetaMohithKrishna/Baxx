"""Narrow, lazy-loaded SearchAdapter contract decoupling web research from the skeleton core."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from core.contracts import SearchRequest, SearchResultContract


@runtime_checkable
class SearchAdapter(Protocol):
    """Any swappable search provider (built-in research, SearXNG, MCP search server, etc.)."""

    def execute(self, request: SearchRequest) -> SearchResultContract: ...


class DefaultSearchAdapter:
    """Lazy wrapper around Baxx's existing research managers (zero heavy imports at startup)."""

    def __init__(self, baxx: Any) -> None:
        self.baxx = baxx

    def execute(self, request: SearchRequest) -> SearchResultContract:
        # Import lazily so idle Baxx startup never loads HTTP/scraping/trafilatura stacks.
        from core.browser import CaptchaChallengeError
        from core.turn_handler.followup_query import resolve_followup_query

        resolved_query = resolve_followup_query(request.query, self.baxx)
        user_prompt = request.user_prompt or resolved_query
        try:
            if request.depth == "deep":
                dm = self.baxx._get_deep_research_manager()
                dm._synthesis_user_prompt = user_prompt
                try:
                    deep_result = dm.research(resolved_query)
                finally:
                    dm._synthesis_user_prompt = None
                urls = [
                    str(getattr(ev, "url", "") or "")
                    for ev in (getattr(deep_result, "evidence", None) or ())
                    if getattr(ev, "url", None)
                ]
                return SearchResultContract(
                    ok=True,
                    answer=str(deep_result.answer.answer or ""),
                    sources=urls[:8],
                    route="deep_research",
                )

            rm = self.baxx._get_research_manager()
            rm._synthesis_user_prompt = user_prompt
            try:
                research_result = rm.research(resolved_query)
            finally:
                rm._synthesis_user_prompt = None
            urls = [
                str(getattr(s, "url", "") or "")
                for s in (getattr(research_result, "sources", None) or ())
                if getattr(s, "url", None)
            ]
            return SearchResultContract(
                ok=True,
                answer=str(research_result.answer or ""),
                sources=urls[:8],
                route="research",
            )
        except CaptchaChallengeError as exc:
            return SearchResultContract(
                ok=False,
                route="captcha_challenge",
                error=str(exc),
                captcha_url=str(getattr(exc, "url", "") or ""),
                captcha_title=str(getattr(exc, "title", "") or ""),
            )
        except Exception as exc:
            return SearchResultContract(
                ok=False,
                route="deep_research" if request.depth == "deep" else "research",
                error=str(exc),
            )
