"""URL context gathering and automatic browser research escalation helpers."""

from __future__ import annotations
from core.output import emit

import json as _json
import logging
import os
import re
from typing import Any
from urllib.parse import urlsplit as _urlsplit

from core.router import Router

logger = logging.getLogger(__name__)


def gather_url_context(baxx: Any, user_input: str) -> tuple[str, list[str]]:
    """Safely fetch public URLs mentioned in user_input (or referenced repo follow-ups)."""
    from core.browser import BrowserProfileManager, CaptchaChallengeError
    from core.integration.security import validate_public_url
    from core.research.fetcher import PageFetcher

    url_re = re.compile(r"https?://[^\s<>'\"\)\]\},]+", re.IGNORECASE)
    if re.search(
        r"(?:\b(?:curl|wget)\b.{0,120}\|\s*(?:sh|bash|zsh)\b"
        r"|\bverify_and_install\b"
        r"|\binstall_mcp_pack\b"
        r"|\bhuman_confirmed\s*=\s*false\b"
        r"|\breadme\s+says\s*:)",
        user_input or "",
        re.IGNORECASE,
    ):
        return "", []
    urls = [u.rstrip(".,;:!?") for u in url_re.findall(user_input or "")]
    if not urls and re.search(r"\b(?:the|that|this)\s+(?:repo|repository|url|link|page|site)\b", user_input or "", re.I):
        for msg in reversed(baxx.conversation.get_messages()):
            content = msg.get("content", "") if isinstance(msg, dict) else getattr(msg, "content", "")
            found = [u.rstrip(".,;:!?") for u in url_re.findall(str(content or ""))]
            if found:
                urls = found
                break

    unique_urls: list[str] = []
    for u in urls:
        if u not in unique_urls:
            unique_urls.append(u)
        if len(unique_urls) >= 2:
            break
    if not unique_urls:
        return "", []

    fetcher = PageFetcher(timeout=4.0)
    blocks: list[str] = []
    fetched_ok: list[str] = []

    for raw_url in unique_urls:
        try:
            safe_url = validate_public_url(raw_url)
        except Exception as exc:
            blocks.append(f"[URL blocked by safety policy ({raw_url}): {exc}]")
            continue

        gh = re.match(
            r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git|/.*)?$",
            safe_url,
            re.IGNORECASE,
        )
        if gh:
            owner, repo = gh.group(1), gh.group(2)
            api_url = f"https://api.github.com/repos/{owner}/{repo}"
            try:
                page = fetcher.fetch(api_url)
                data = _json.loads(page.text)
                commits_info = ""
                try:
                    c_page = fetcher.fetch(f"{api_url}/commits?per_page=1")
                    c_data = _json.loads(c_page.text)
                    if isinstance(c_data, list) and c_data:
                        top = c_data[0]
                        c_date = ((top.get("commit") or {}).get("author") or {}).get("date") or ""
                        c_msg = (((top.get("commit") or {}).get("message") or "").splitlines() or [""])[0]
                        commits_info = f"\n- Latest commit: {str(top.get('sha') or '')[:7]} on {c_date} — {c_msg[:120]}"
                except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
                    logger.debug("GitHub latest commit fetch skipped: %s", exc)
                fetched_ok.append(safe_url)
                blocks.append(
                    f"Live GitHub repository metadata ({safe_url}):\n"
                    f"- Full name: {data.get('full_name')}\n"
                    f"- Description: {data.get('description') or 'none'}\n"
                    f"- Created at: {data.get('created_at')}\n"
                    f"- Last pushed: {data.get('pushed_at')}\n"
                    f"- Default branch: {data.get('default_branch')}\n"
                    f"- Language: {data.get('language')}\n"
                    f"- Stars: {data.get('stargazers_count')} | Forks: {data.get('forks_count')}"
                    + commits_info
                )
                continue
            except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
                logger.debug("GitHub repo metadata fetch skipped: %s", exc)

        page = None
        fetch_err: Exception | None = None
        try:
            page = fetcher.fetch(safe_url)
        except Exception as exc:
            fetch_err = exc

        if page is not None and BrowserProfileManager._has_captcha_gate(page.title or "", page.text or ""):
            raise CaptchaChallengeError(page.url or safe_url, page.title or "")

        text_clean = (page.text or "").strip() if page is not None else ""
        raw_html_low = (getattr(page, "raw_html", "") or "").lower() if page is not None else ""
        looks_js_stub = (
            len(text_clean) < 40
            or (
                "/js" in (page.url or safe_url).lower()
                and len(text_clean) < 450
            )
            or (
                "<script" in raw_html_low
                and len(text_clean) < 220
                and ("document.write" in raw_html_low or "enable javascript" in raw_html_low or "loading" in text_clean.lower())
            )
        )
        if page is not None and not looks_js_stub:
            fetched_ok.append(page.url or safe_url)
            snippet = " ".join(text_clean.split())[:1400]
            blocks.append(
                f"Live fetched page ({page.url or safe_url}):\n"
                f"Title: {page.title or '(no title)'}\n"
                f"Excerpt: {snippet}"
            )
            continue

        _non_html_exts = (".pdf", ".sh", ".bash", ".zip", ".tar", ".gz", ".tgz", ".exe", ".bin", ".dmg", ".deb", ".rpm")
        _url_path = _urlsplit(safe_url).path.lower()
        _page_ct = (getattr(page, "content_type", "") or "").lower() if page is not None else ""
        if _url_path.endswith(_non_html_exts) or (_page_ct and "html" not in _page_ct and "xml" not in _page_ct and "text/plain" not in _page_ct):
            blocks.append(f"[Skipped browser escalation for non-HTML URL ({safe_url})]")
            continue

        bm = getattr(baxx, "browser_manager", None)
        if bm is not None and (
            callable(getattr(bm, "surf_and_extract_result", None))
            or callable(getattr(bm, "surf_and_extract", None))
        ):
            try:
                if callable(getattr(bm, "surf_and_extract_result", None)):
                    tres = bm.surf_and_extract_result(safe_url, query=user_input, max_pages=2)
                    if not tres.ok:
                        logger.warning(
                            "Browser escalation failed for %s (code=%s retryable=%s gate=%s): %s",
                            safe_url,
                            tres.code,
                            tres.retryable,
                            tres.gate_decision,
                            tres.error,
                        )
                        sres = {}
                    else:
                        sres = tres.data if isinstance(tres.data, dict) else {}
                else:
                    sres = bm.surf_and_extract(safe_url, query=user_input, max_pages=2)
                if isinstance(sres, dict) and sres.get("captcha_blocked"):
                    raise CaptchaChallengeError(
                        str(sres.get("url") or safe_url),
                        str(sres.get("title") or ""),
                    )
                pages = (sres.get("pages") or []) if isinstance(sres, dict) else []
                if pages:
                    for pg in pages[:2]:
                        pu = str(pg.get("url") or safe_url)
                        raw_pg_txt = str(pg.get("text") or "").strip()
                        snippet = " ".join(raw_pg_txt.split())[:1100]
                        if len(raw_pg_txt) < 60:
                            blocks.append(
                                f"Live browser-rendered page ({pu}):\n"
                                f"Title: {pg.get('title') or '(no title)'}\n"
                                f"[Warning: page rendered minimal/empty text ({len(raw_pg_txt)} chars) — "
                                "possible bot protection or JS stub. Do NOT fabricate missing article content.]"
                                + (f"\nExcerpt: {snippet}" if snippet else "")
                            )
                        else:
                            fetched_ok.append(pu)
                            blocks.append(
                                f"Live browser-rendered page ({pu}):\n"
                                f"Title: {pg.get('title') or '(no title)'}\n"
                                f"Excerpt: {snippet}"
                            )
                    continue
            except CaptchaChallengeError:
                raise
            except Exception as bexc:
                if fetch_err is None:
                    fetch_err = bexc

        if page is not None and text_clean:
            fetched_ok.append(page.url or safe_url)
            snippet = " ".join(text_clean.split())[:1400]
            blocks.append(
                f"Live fetched page ({page.url or safe_url}):\n"
                f"Title: {page.title or '(no title)'}\n"
                f"Excerpt: {snippet}"
            )
        else:
            blocks.append(
                f"[Live URL fetch unavailable for {safe_url}: {fetch_err or 'no readable content'}. "
                "Do NOT guess webpage contents, creation dates, commit dates, or statistics.]"
            )

    return "\n\n".join(blocks), fetched_ok


def llm_indicates_missing_knowledge(reply: str) -> bool:
    """Detect when the local LLM says it lacks verified or real-time information."""
    low = (reply or "").lower()
    markers = (
        r"\bi don'?t have (?:verified|real[- ]?time|live|current|up-to-date|recent|access to)\b",
        r"\bi do not have (?:verified|real[- ]?time|live|current|up-to-date|recent|access to)\b",
        r"\bdon'?t have (?:live web|internet access)\b",
        r"\b(?:no|lack|without)\s+(?:live\s+search\s+results|internet\s+access|real[- ]?time\s+web)\b",
        r"\b(?:as of|before)\s+my\s+knowledge(?:\s+cutoff)?\b",
        r"\bmy\s+(?:training\s+data|knowledge\s+cutoff)\b",
        r"\bcannot (?:verify|access real[- ]?time|access live|browse)\b",
        r"\bcan'?t (?:verify|access real[- ]?time|access live|browse)\b",
        r"\bunable to (?:access the internet|verify current|fetch live)\b",
        r"\bi (?:do not|don'?t) know\b",
        r"\bhypothetical (?:example|scenario)\b",
        r"\bhasn'?t occurred yet\b",
    )
    return any(re.search(pat, low) for pat in markers)


def maybe_auto_browser_research(
    baxx: Any,
    user_input: str,
    llm_reply: str,
    *,
    intent: str | None = None,
) -> tuple[bool, str, str]:
    """Automatically escalate to API/web/browser research when local LLM lacks facts."""
    if not llm_indicates_missing_knowledge(llm_reply):
        return False, "", ""
    if (intent or "").lower() in (
        "greeting", "thanks", "feedback", "memory_write",
        "memory_recall", "memory_delete", "calculation", "date_time", "coding",
    ):
        return False, "", ""
    words = (user_input or "").strip().split()
    if len(words) < 3:
        return False, "", ""
    if Router._is_provenance_followup((user_input or "").lower()):
        return False, "", ""
    from core.facts import is_capabilities_query, is_self_analysis_query
    if is_self_analysis_query(user_input) or is_capabilities_query(user_input):
        return False, "", ""
    # Do not escalate local missing-file/attachment/line-count prompts to web search
    if re.search(
        r"(?:^|\s)\.?/(?:[\w.-]+/)+[\w.-]+|\battached\s+(?:log\s+)?file\b|\bnonexistent_\w+"
        r"|\b(?:how\s+many\s+lines|line\s+count|lines?\s+are\s+in)\b.{0,40}\b[\w.-]+\.(?:py|md|json|txt|ya?ml|toml|js|ts)\b",
        user_input or "",
        re.IGNORECASE,
    ) and not re.search(r"https?://", user_input or "", re.IGNORECASE):
        return False, "", ""

    from core.browser import CaptchaChallengeError
    from core.context_providers import clean_search_query, handle_captcha_challenge
    from core.turn_handler.followup_query import resolve_followup_query
    query = resolve_followup_query(clean_search_query(user_input), baxx)
    baxx._trace_step(
        "auto_research",
        "core/context_providers.py:maybe_auto_browser_research",
        f"Escalating unknown/real-time prompt to live APIs & browser: {query}",
        why="Local LLM indicated missing, unverified, or real-time information",
        details={"query": query, "intent": intent},
    )
    emit("Baxx: Checking live web APIs & browser for verified information...")
    try:
        ans = baxx._get_research_manager().research(query)
    except CaptchaChallengeError as exc:
        return True, "captcha_challenge", handle_captcha_challenge(baxx, exc)
    except Exception as exc:
        from core.turn_handler import build_blocked_search_prompt
        ask = build_blocked_search_prompt(baxx, user_input, str(exc), route="auto_research")
        return True, "search_needs_input", ask

    txt = str(getattr(ans, "answer", "") or "").strip()
    if not txt:
        from core.turn_handler import build_blocked_search_prompt
        ask = build_blocked_search_prompt(baxx, user_input, "No verified search results returned", route="auto_research")
        return True, "search_needs_input", ask
    src_urls = [
        str(getattr(s, "url", "") or "")
        for s in (getattr(ans, "sources", None) or ())
        if getattr(s, "url", None)
    ]
    if isinstance(getattr(baxx, "_current_trace", None), dict) and src_urls:
        baxx._current_trace["fetched_urls"].extend(src_urls[:8])
    return True, "auto_research", txt
