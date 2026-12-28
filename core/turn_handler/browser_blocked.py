from __future__ import annotations

import logging
import re
from typing import Any

from core.output import emit
from core.telemetry import telemetry
from core.terminal_popup import is_interactive_terminal

logger = logging.getLogger(__name__)

_GREET_PAT = r"^\s*(hi+|hlo|helo|hello|hey+|hai)( baxx)?[!.?,]*\s*$"
_THANKS_PAT = r"^\s*(thanks|thank you|much appreciated|i appreciate( it)?)( baxx)?[!.?,]*\s*$"
_LEAKED_RAG_HEADER_RE = re.compile(
    r"\n*\s*\[ATTACHED DOCUMENT CONTENT[^\]]*\](?:\s*\n+\s*(?:The user HAS attached|Answer directly from these excerpts)[^\n]*(?:\n|$))?",
    re.IGNORECASE,
)


def _strip_leaked_prompt_directives(text: str) -> str:
    """Remove accidental echoes of internal RAG/context directive headers from LLM replies."""
    raw = str(text or "")
    if "ATTACHED DOCUMENT CONTENT" not in raw.upper() and "ANSWER DIRECTLY FROM THESE EXCERPTS" not in raw.upper():
        return raw
    cleaned = re.sub(
        r"\n*\s*\[ATTACHED DOCUMENT CONTENT[^\]]*\][\s\S]*?(?:\[/ATTACHED DOCUMENT CONTENT\]|$)",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    cleaned = _LEAKED_RAG_HEADER_RE.sub("", cleaned)
    cleaned = re.sub(r"\n*\s*Answer directly from these excerpts[^\n]*(?:\n|$)", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip()
    return cleaned or raw


def _try_open_browser_route(baxx: Any, user_input: str, request: Any) -> tuple[bool, str]:
    """Open Baxx's isolated AI browser profile directly when user asks to open/launch the browser."""
    from core.browser_agent import is_open_browser_request

    if not is_open_browser_request(user_input):
        return False, ""
    bm = getattr(baxx, "browser_manager", None)
    if bm is None or not callable(getattr(bm, "open_url_in_ai_profile", None)):
        return False, ""
    request.route = "browser_open"
    target_u = "https://duckduckgo.com/"
    try:
        res = bm.open_url_in_ai_profile(target_u)
    except Exception as exc:
        return True, f"Could not open Baxx AI browser profile: {exc}"
    if callable(getattr(baxx, "_trace_step", None)):
        baxx._trace_step(
            "browser",
            "core/browser.py:BrowserProfileManager.open_url_in_ai_profile",
            f"Opened Baxx AI browser at {target_u}" if res.get("ok") else f"Failed to open Baxx AI browser: {res.get('error')}",
            why="User explicitly requested opening the browser",
            details={"url": target_u, "ok": bool(res.get("ok")), "already_open": bool(res.get("already_open"))},
        )
    if res.get("ok"):
        if res.get("note"):
            return True, str(res["note"])
        return True, f"Opened Baxx AI browser window at {target_u}."
    return True, f"Could not open Baxx AI browser: {res.get('error') or 'unknown error'}"


def _try_comet_lite_route(baxx: Any, user_input: str, request: Any) -> tuple[bool, str]:
    """Run Tier-1 Comet-Lite interactive browser loop for explicit URL goals OR NL '... through/in/via browser' requests.
    Returns (handled, output_text)."""
    from core.browser_agent import extract_comet_lite_target, run_comet_lite_browse

    target = extract_comet_lite_target(user_input)
    if target is None:
        return False, ""
    target_u, goal_text = target
    bm = getattr(baxx, "browser_manager", None)
    if bm is None or not callable(getattr(bm, "run_interactive_session", None)):
        return False, ""

    request.route = "browser_agent"
    ares = run_comet_lite_browse(
        baxx,
        target_u,
        goal_text,
        max_steps=5,
        approved_tools=list(getattr(baxx, "_approved_tools_once", None) or []),
    )
    result = str(ares.get("answer") or "")
    visited = [str(p.get("url") or "") for p in (ares.get("clean_pages") or []) if p.get("url")]
    if isinstance(getattr(baxx, "_current_trace", None), dict) and visited:
        baxx._current_trace["fetched_urls"].extend(visited[:8])
    return bool(result), result


_DROP_TASK_RE = re.compile(
    r"^\s*(?:it\s+is\s+|that(?:'s|\s+is)\s+)?(?:not\s+possible|impossible|cannot|can'?t|no\s+key|don'?t\s+have(?:\s+it)?|not\s+available|unavailable|skip(?:\s+it)?|drop(?:\s+it)?|cancel(?:\s+it)?|abort|never\s*mind|leave\s+it)\b",
    re.IGNORECASE,
)

_RETRY_TASK_RE = re.compile(
    r"^\s*(?:retry|try\s+again|re-?run|go\s+ahead|done|ready|unlocked|enabled)\s*[!.]*$",
    re.IGNORECASE,
)


def build_blocked_search_prompt(
    baxx: Any,
    user_input: str,
    err_msg: str,
    *,
    route: str = "search",
) -> str:
    """Pause a failed search/API/browser task cleanly and ask the user what is needed (or allow drop)."""
    err_clean = str(err_msg or "search unavailable").strip()
    low_err = err_clean.lower()
    if any(m in low_err for m in ("requires authentication", "401", "403", "api_key", "vault", "credential")):
        needed = "an API key / token stored in encrypted SecretVault (Vault tab or `/vault add-api`) or an alternative free source"
    elif any(m in low_err for m in ("429", "rate limit", "too many requests")):
        needed = "either a short wait (`retry`), a keyed search API (`Tavily`/`Brave`/`Serper`), a local `SearXNG` URL, or a direct `https://...` URL"
    elif "stall_detected" in low_err or "empty" in low_err or "could not extract" in low_err:
        needed = "a direct working `https://...` URL, login cookies in the Baxx AI Browser, or clearer target instructions"
    else:
        needed = "a direct `https://...` URL, an enabled Web API / local `SearXNG` URL, or narrower search keywords"

    baxx._pending_blocked_task = {
        "original_prompt": str(user_input or "").strip(),
        "reason": err_clean[:240],
        "needed": needed,
        "route": str(route or "search"),
    }
    baxx._pending_api_recovery_popup = dict(baxx._pending_blocked_task)
    if callable(getattr(baxx, "_trace_step", None)):
        baxx._trace_step(
            "search_recovery",
            "core/turn_handler.py:build_blocked_search_prompt",
            "Search/API task needs user input or missing prerequisite",
            why=err_clean[:180],
            details=dict(baxx._pending_blocked_task),
        )
    if getattr(baxx, "_in_web_ui", False) or is_interactive_terminal(baxx):
        return (
            f"Search/API step unavailable ({err_clean}). "
            "Choose Retry, Provide Input, or Drop Task in the popup."
        )
    return (
        f"I couldn't complete that search/API task yet ({err_clean}).\n"
        f"Please provide {needed} (or reply `retry` after configuring it in Vault/APIs), "
        "or reply `not possible` / `drop` to drop this task."
    )


def drop_blocked_task(baxx: Any, *, user_trigger: str = "drop") -> tuple[bool, str]:
    """Drop the currently paused blocked search/API task and record negative feedback."""
    pending = getattr(baxx, "_pending_blocked_task", None)
    baxx._pending_blocked_task = None
    baxx._pending_api_recovery_popup = None
    if not isinstance(pending, dict) or not pending.get("original_prompt"):
        return False, "No paused API/search task to drop."

    orig = str(pending["original_prompt"])
    reason = str(pending.get("reason") or "search/API failed")
    needed = str(pending.get("needed") or "required information")
    orig_route = str(pending.get("route") or "search")

    adp = getattr(baxx, "adaptive", None)
    fb_recorded = False
    if adp is not None and getattr(adp, "feedback", None) is not None:
        try:
            adp.feedback.record_feedback(
                rating="down",
                prompt=orig,
                output=reason,
                note=f"Task dropped by user ({user_trigger}); missing: {needed}",
                route=orig_route,
                persona=None,
            )
            fb_recorded = True
        except Exception as exc:
            logger.debug("Failed recording drop-task feedback: %s", exc)
            fb_recorded = False

    if callable(getattr(baxx, "_trace_step", None)):
        baxx._trace_step(
            "search_recovery",
            "core/turn_handler.py:drop_blocked_task",
            f"Dropped task cleanly: {orig[:80]}",
            why=f"User indicated requirement is not possible ({user_trigger})",
            details={"feedback_recorded": fb_recorded, "needed": needed},
        )
    fb_tail = " Feedback recorded for future runs." if fb_recorded else ""
    msg = (
        f"Task dropped: \"{orig}\"\n"
        f"Reason: {needed} could not be provided ({reason}).{fb_tail}"
    )
    return True, msg


def _handle_pending_blocked_task(baxx: Any, user_input: str, request: Any) -> bool:
    """Resolve user's follow-up to a blocked search/API task (provide input, drop with feedback, or move on)."""
    pending = getattr(baxx, "_pending_blocked_task", None)
    if not isinstance(pending, dict) or not pending.get("original_prompt"):
        return False

    raw = (user_input or "").strip()
    if not raw:
        return False

    orig = str(pending["original_prompt"])

    if _DROP_TASK_RE.search(raw):
        request.route = "task_dropped"
        _, msg = drop_blocked_task(baxx, user_trigger=raw)
        emit(f"Baxx: {msg}")
        baxx._record_turn(user_input, msg)
        return True

    from core.integration.security import contains_secret_or_unsafe
    if contains_secret_or_unsafe(raw)[0]:
        request.route = "safety_guard"
        warn = (
            "For security, do not paste raw API keys or secrets directly into chat. "
            "Store keys inside encrypted SecretVault (Vault tab or `/vault add-api`), then reply `retry` — "
            "or say `not possible` to drop the task."
        )
        emit(f"Baxx: {warn}")
        return True

    # Default-release: only recapture when the user clearly replied to the blocked search
    # (explicit retry, a direct URL, or a tiny non-question clarification <= 4 words).
    is_explicit_retry = bool(_RETRY_TASK_RE.match(raw))
    has_url = bool(re.search(r"https?://\S+", raw, re.IGNORECASE))
    is_short_hint = (
        len(raw.split()) <= 4
        and "?" not in raw
        and not re.fullmatch(_GREET_PAT, raw, re.IGNORECASE)
        and not re.fullmatch(_THANKS_PAT, raw, re.IGNORECASE)
        and not re.fullmatch(r"[0-9+\-*/().%\s]+", raw)
        and not re.match(
            r"^\s*(?:remember|forget|calculate|compute|list|show|check|inspect|verify|status|help|exit|quit)\b",
            raw,
            re.IGNORECASE,
        )
    )
    if not (is_explicit_retry or has_url or is_short_hint):
        baxx._pending_blocked_task = None
        baxx._pending_api_recovery_popup = None
        return False

    baxx._pending_blocked_task = None
    if _RETRY_TASK_RE.match(raw):
        resumed = orig
    elif re.search(r"https?://", raw, re.IGNORECASE):
        resumed = f"{orig} {raw}"
    else:
        resumed = f"{orig} ({raw})"

    if callable(getattr(baxx, "_trace_step", None)):
        baxx._trace_step(
            "search_recovery",
            "core/turn_handler.py:_handle_pending_blocked_task",
            f"Retrying blocked task with user input: {resumed[:90]}",
            why="User provided missing context/URL/API/retry directive",
        )
    from .search_llm import _handle_search_intent

    _handle_search_intent(baxx, resumed, request)
    return True
