"""Comet-Lite local browser agent: 2-tier 1.5B/7B split, DOM-ref batching, and privacy guard."""

from __future__ import annotations

import json
import logging
import os
import re
from contextlib import suppress
from typing import Any
from urllib.parse import quote_plus, urlparse, urlunparse

from core.browser import CaptchaChallengeError, _read_mem_available_mb
from core.integration.security import contains_secret_or_unsafe, redact_secrets

logger = logging.getLogger(__name__)

_INTERACTIVE_INTENT_RE = re.compile(
    r"\b(?:search\s+(?:for\s+|on\s+)?|fill(?:\s+in|\s+out)?|type\s+into|click|press|select|choose|filter|submit|check\s+box|navigate|log\s*in|sign\s*in|fill\s+form|interact|find\s+.+\s+on)\b",
    re.IGNORECASE,
)

_EXPLICIT_BROWSER_CHANNEL_RE = re.compile(
    r"\b(?:through|via|in|using|with|from|on)\s+(?:the\s+|a\s+|your\s+|baxx(?:'s)?\s+)?(?:browser|firefox|chromium|chrome|comet[- ]?lite)\b",
    re.IGNORECASE,
)

_BROWSER_ACTION_HINT_RE = re.compile(
    r"\b(?:search|browse|surf|find|look\s*up|lookup|show|get|fetch|open|check|research|visit|go\s+to|explore|navigate)\b",
    re.IGNORECASE,
)

_OPEN_BROWSER_ONLY_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start|run|show)\s+(?:the\s+|a\s+|your\s+|my\s+|baxx(?:'s)?\s+)?(?:ai\s+)?(?:web\s+)?(?:browser|firefox|chromium|chrome|comet[- ]?lite)(?:\s+window|\s+profile)?\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_BROWSER_QUERY_NOISE_RE = re.compile(
    r"\b(?:please|can\s+you|could\s+you|would\s+you|show\s+me|tell\s+me|find\s+me|give\s+me|"
    r"search\s+for|search|browse|surf|look\s*up|lookup|open\s+(?:the\s+|a\s+)?(?:browser|firefox|chromium|chrome)\s+and|"
    r"from\s+(?:the\s+)?internet|on\s+(?:the\s+)?(?:internet|web)|"
    r"(?:through|via|in|using|with|on)\s+(?:the\s+|a\s+|your\s+|baxx(?:'s)?\s+)?(?:browser|firefox|chromium|chrome|comet[- ]?lite)|"
    r"autonomously|directly|live)\b",
    re.IGNORECASE,
)

_PLANNER_STATIC_PREFIX = (
    "You are Baxx's local browser navigation planner.\n"
    "Given the user goal, current URL, interactive element refs (e1, e2...), and page excerpt,\n"
    "reply ONLY with one JSON object and nothing else.\n"
    'If the page already answers the goal: {"done": true, "reason": "goal satisfied"}\n'
    'Otherwise batch up to 3 next actions: {"done": false, "reason": "...", "actions": ['
    '{"action": "fill", "ref": "e1", "value": "..."}, {"action": "click", "ref": "e2"}]}\n'
    "Allowed actions: fill, click, press_enter, select, check, scroll (direction: down|up), goto (url).\n"
    "Rules: Use ref IDs (eN) directly. Batch fill+click together. Never invent refs not listed. "
    "If you are on a search results page (e.g. DuckDuckGo) and haven't visited a result page yet, click a relevant result link rather than finishing on the search page.\n"
)


def is_low_resource_or_gaming_mode(*, low_ram_mb: int = 2600) -> bool:
    """Return True when CPU-only, explicit low-resource mode, or low free RAM signals gaming/tight budget."""
    if os.environ.get("BAXX_ACCELERATOR", "").strip().lower() == "cpu":
        return True
    if os.environ.get("BAXX_LOW_RESOURCE", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    mem_mb = _read_mem_available_mb()
    return mem_mb is not None and mem_mb < low_ram_mb


def is_open_browser_request(user_input: str) -> bool:
    """Return True when the user simply asks to open/launch the browser (no URL or search query)."""
    text = (user_input or "").strip()
    return bool(text and _OPEN_BROWSER_ONLY_RE.match(text))


def extract_comet_lite_target(user_input: str) -> tuple[str, str] | None:
    """Return (start_url, goal) for interactive Comet-Lite browsing, or None when not requested.

    Matches either:
    - An explicit http(s) URL paired with interactive intent, OR
    - A natural-language request that explicitly asks to search/browse through/via/in/using a browser.
    """
    text = (user_input or "").strip()
    if not text or is_open_browser_request(text):
        return None
    url_matches = re.findall(r"https?://[^\s<>'\"\)\]\},]+", text, flags=re.IGNORECASE)
    if url_matches:
        target_u = url_matches[0].rstrip(".,;:!?")
        if (
            _INTERACTIVE_INTENT_RE.search(text)
            or _EXPLICIT_BROWSER_CHANNEL_RE.search(text)
            or re.search(
                r"\b(?:open|go\s+to|visit)\s+https?://\S+\s+(?:and|then)\s+\w+",
                text,
                flags=re.IGNORECASE,
            )
        ):
            return target_u, text
        return None

    if _EXPLICIT_BROWSER_CHANNEL_RE.search(text) and _BROWSER_ACTION_HINT_RE.search(text):
        cleaned = _BROWSER_QUERY_NOISE_RE.sub(" ", text)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:!?-'\"").strip()
        start_url = (
            f"https://html.duckduckgo.com/html/?q={quote_plus(cleaned)}"
            if len(cleaned) >= 2
            else "https://duckduckgo.com/"
        )
        return start_url, text
    return None


def is_interactive_browser_goal(user_input: str) -> bool:
    """Detect prompts combining a URL with interactive actions, or explicit '... via/in/through browser' requests."""
    return extract_comet_lite_target(user_input) is not None


def _format_refs_compact(refs: list[dict[str, Any]], *, limit: int = 32) -> str:
    lines: list[str] = []
    for item in (refs or [])[:limit]:
        if not isinstance(item, dict):
            continue
        ref = str(item.get("ref") or "").strip()
        if not ref:
            continue
        tag = str(item.get("tag") or "").strip()
        role = str(item.get("role") or "").strip()
        itype = str(item.get("type") or "").strip()
        kind = f"{tag}:{role or itype}".strip(":")
        lbl = str(item.get("label") or "").replace("\n", " ").strip()[:60]
        href = str(item.get("href") or "").strip()[:70]
        val = str(item.get("value_preview") or "").strip()[:30]
        flags: list[str] = []
        if item.get("disabled"):
            flags.append("disabled")
        if item.get("checked") is True:
            flags.append("checked")
        extra = f' val="{val}"' if val else ""
        link = f" -> {href}" if href and tag == "a" else ""
        fstr = f" [{','.join(flags)}]" if flags else ""
        lines.append(f'{ref} [{kind}] "{lbl}"{extra}{link}{fstr}')
    return "\n".join(lines) if lines else "(no visible interactive elements)"


def _parse_planner_json(raw: str) -> dict[str, Any]:
    """Extract balanced JSON object from raw local model output and validate action items."""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()

    obj: dict[str, Any] | None = None
    with suppress(Exception):
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            obj = parsed

    if obj is None:
        start = text.find("{")
        while start != -1:
            depth = 0
            in_str = False
            esc = False
            for idx in range(start, len(text)):
                ch = text[idx]
                if esc:
                    esc = False
                    continue
                if ch == "\\":
                    esc = True
                    continue
                if ch == '"':
                    in_str = not in_str
                    continue
                if in_str:
                    continue
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        cand = text[start: idx + 1]
                        with suppress(Exception):
                            parsed = json.loads(cand)
                            if isinstance(parsed, dict):
                                obj = parsed
                        break
            if obj is not None:
                break
            start = text.find("{", start + 1)

    if not isinstance(obj, dict):
        return {"done": True, "actions": [], "reason": "unparseable_planner_output"}

    from core.contracts import BrowserActionContract, BrowserPlanContract

    valid_actions: list[BrowserActionContract] = []
    for raw_act in (obj.get("actions") or [])[:3]:
        if not isinstance(raw_act, dict):
            continue
        try:
            valid_actions.append(BrowserActionContract.model_validate(raw_act))
        except Exception as exc:
            logger.debug("Skipping invalid browser action from planner: %s", exc)
            continue

    plan = BrowserPlanContract(
        done=bool(obj.get("done")) or not valid_actions,
        reason=str(obj.get("reason") or ""),
        actions=valid_actions,
    )
    return {
        "done": plan.done,
        "actions": [a.to_action_dict() for a in plan.actions],
        "reason": plan.reason,
    }


def _call_strictly_local_planner(baxx: Any, prompt: str) -> str:
    """Invoke Baxx's local llama.cpp LLM ONLY — never route raw browser DOM to any cloud chain."""
    ensure = getattr(baxx, "_ensure_llm", None)
    if callable(ensure):
        ensure()
    llm = getattr(baxx, "llm", None)
    if llm is None or not callable(getattr(llm, "generate", None)):
        raise RuntimeError("Local LLM runtime is not available for browser action planning.")

    has_chain = hasattr(llm, "chain")
    prev_chain = getattr(llm, "chain", None) if has_chain else None
    try:
        if has_chain:
            llm.chain = None
        return str(llm.generate(prompt, max_tokens=220, temperature=0.0) or "")
    finally:
        if has_chain:
            llm.chain = prev_chain


def plan_browser_step_local(
    baxx: Any,
    goal: str,
    step_idx: int,
    snap: dict[str, Any],
    steps_log: list[dict[str, Any]],
) -> dict[str, Any]:
    """Generate the next batched DOM-ref step using ONLY the local LLM."""
    cur_u = str(snap.get("url") or "")
    # On DuckDuckGo search results pages (?q=...), click the first real external result link
    # instead of wasting a step or re-submitting the search button.
    parsed_cur = urlparse(cur_u)
    if (
        step_idx == 1
        and "duckduckgo.com" in (parsed_cur.netloc or "").lower()
        and "q=" in (parsed_cur.query or "")
    ):
        for ref_item in (snap.get("refs") or []):
            if not isinstance(ref_item, dict):
                continue
            if str(ref_item.get("tag") or "").lower() != "a":
                continue
            href = str(ref_item.get("href") or "").strip()
            ref_id = str(ref_item.get("ref") or "").strip()
            if not ref_id or not href.startswith(("http://", "https://")):
                continue
            if "duckduckgo.com" in urlparse(href).netloc.lower():
                continue
            return {
                "done": False,
                "reason": "click_first_search_result",
                "actions": [{"action": "click", "ref": ref_id}],
            }

    title = str(snap.get("title") or "")
    heading = str(snap.get("heading") or "")
    refs_str = _format_refs_compact(snap.get("refs") or [], limit=32)
    excerpt = " ".join(str(snap.get("text") or "").split())[:650]
    prev_summary = "; ".join(
        f"step{s.get('step')}: {len(s.get('actions') or [])} act(s)"
        for s in (steps_log or [])[-3:]
    ) or "none"

    prompt = (
        f"{_PLANNER_STATIC_PREFIX}\n"
        f"Step: {step_idx} | Prior steps: {prev_summary}\n"
        f"Goal: {goal[:240]}\n"
        f"URL: {cur_u}\n"
        f"Title: {title}" + (f" | Heading: {heading}" if heading else "") + "\n"
        f"Interactive elements:\n{refs_str}\n\n"
        f"Page excerpt:\n{excerpt}\n\n"
        "JSON:"
    )
    raw = _call_strictly_local_planner(baxx, prompt)
    return _parse_planner_json(raw)


def _strip_url_query(url: str) -> str:
    try:
        p = urlparse(url)
        return urlunparse((p.scheme, p.netloc, p.path, "", "", ""))
    except Exception as exc:
        logger.debug("URL query strip failed for %s: %s", url, exc)
        return url


def sanitize_pages_for_post_scrape(
    pages: list[dict[str, Any]],
    *,
    authenticated_session: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Redact secrets and evaluate whether cleaned scraped output could ever leave local synthesis."""
    clean_pages: list[dict[str, Any]] = []
    unsafe_detected = False
    for pg in (pages or [])[:6]:
        if not isinstance(pg, dict):
            continue
        raw_u = str(pg.get("url") or "").strip()
        raw_t = str(pg.get("title") or "").strip()
        raw_txt = str(pg.get("text") or "").strip()
        red_t = redact_secrets(raw_t)
        red_txt = redact_secrets(raw_txt)
        if contains_secret_or_unsafe(raw_txt)[0] or contains_secret_or_unsafe(raw_u)[0]:
            unsafe_detected = True
        clean_pages.append({
            "url": _strip_url_query(raw_u) if authenticated_session else redact_secrets(raw_u),
            "title": red_t,
            "text": red_txt,
        })

    priv = os.environ.get("BAXX_PRIVACY_LEVEL", "local_only").strip().lower() or "local_only"
    cloud_flag = os.environ.get("BAXX_CLOUD_POST_SCRAPE", "0").strip().lower() in ("1", "true", "yes", "on")
    post_scrape_cloud_eligible = (
        cloud_flag
        and priv != "local_only"
        and (not authenticated_session)
        and (not unsafe_detected)
    )
    return clean_pages, {
        "authenticated_session": authenticated_session,
        "unsafe_detected": unsafe_detected,
        "privacy_level": priv,
        "post_scrape_cloud_eligible": post_scrape_cloud_eligible,
    }


def _check_submit_permission(baxx: Any, url: str, approved_tools: list[str] | None = None) -> bool:
    if approved_tools and "browser_submit" in approved_tools:
        return True
    tg = getattr(baxx, "tool_gate", None)
    pol = getattr(tg, "policy", None) if tg is not None else None
    if pol is not None and callable(getattr(pol, "resolve", None)):
        try:
            res = str(pol.resolve("browser_submit", capability="browser_submit") or "").lower()
            if res == "allow":
                return True
        except Exception as exc:
            logger.debug("browser_submit policy resolve failed: %s", exc)
    return False


def _synthesize_clean_result(
    baxx: Any,
    goal: str,
    clean_pages: list[dict[str, Any]],
    meta: dict[str, Any],
    *,
    cards: list[str] | tuple[str, ...] | None = None,
    chat_id: str = "",
) -> str:
    """Synthesize clean redacted pages; stay strictly local unless post-scrape cloud eligibility is explicitly enabled."""
    from core.browser_cards import format_cards_for_prompt

    card_block = format_cards_for_prompt(cards)
    effective_goal = f"{goal}\n\n{card_block}" if card_block else goal

    task_ctx = getattr(baxx, "browser_task_context", None)
    if task_ctx is not None and chat_id and callable(getattr(task_ctx, "format_for_prompt", None)):
        prior_block = task_ctx.format_for_prompt(chat_id)
        if prior_block:
            effective_goal = f"{effective_goal}\n\n{prior_block}"

    llm = getattr(baxx, "llm", None)
    has_chain = hasattr(llm, "chain") if llm is not None else False
    prev_chain = getattr(llm, "chain", None) if has_chain else None
    if has_chain and not meta.get("post_scrape_cloud_eligible"):
        llm.chain = None
    try:
        synth_fn = getattr(baxx, "_synthesize_browser_pages", None)
        if callable(synth_fn):
            return str(synth_fn(effective_goal, clean_pages) or "")
        lines = [f"Browser summary for: {goal}", ""]
        if card_block:
            lines.append(card_block)
            lines.append("")
        for idx, pg in enumerate(clean_pages, start=1):
            lines.append(f"- {pg.get('title') or pg.get('url')} [S{idx}]: {str(pg.get('text') or '')[:260]}")
        return "\n".join(lines)
    finally:
        if has_chain:
            llm.chain = prev_chain


def run_comet_lite_browse(
    baxx: Any,
    url: str,
    goal: str,
    *,
    max_steps: int = 5,
    headless: bool | None = None,
    allow_submit: bool | None = None,
    approved_tools: list[str] | None = None,
    cards: list[str] | tuple[str, ...] | None = None,
    chat_id: str = "",
) -> dict[str, Any]:
    """Run Tier-1 Comet-Lite interactive browsing:
    - 100% local LLM during navigation (never leaks raw DOM to cloud)
    - Automatically swaps to Qwen2.5-1.5B only when max_steps >= 3 (stays on 1.5B/CPU if gaming/low-resource)
    - Visible browser window by default, automatically falling back to headless if resource cost is high
    - Halts cleanly on CAPTCHA or unapproved form submission/login/payment gates
    """
    bm = getattr(baxx, "browser_manager", None)
    if bm is None or not callable(getattr(bm, "run_interactive_session", None)):
        raise RuntimeError("Interactive browser session is unavailable in BrowserProfileManager.")

    steps_budget = max(1, min(int(max_steps or 5), 6))
    rt = getattr(baxx, "runtime", None)
    swapped_to_1_5b = False
    low_res_mode = is_low_resource_or_gaming_mode()

    if steps_budget >= 3 and rt is not None and callable(getattr(rt, "switch_to_browser_worker", None)):
        try:
            already_worker = bool(callable(getattr(rt, "is_using_worker_model", None)) and rt.is_using_worker_model())
            if not already_worker:
                swapped_to_1_5b = bool(rt.switch_to_browser_worker(slots=1))
                if swapped_to_1_5b and callable(getattr(baxx, "_trace_step", None)):
                    baxx._trace_step(
                        "browser",
                        "core/browser_agent.py:run_comet_lite_browse",
                        "Swapped local model to Qwen2.5-1.5B-Instruct for multi-step Comet-Lite browsing",
                        why="Using full-VRAM 1.5B action planner for 3+ interactive steps",
                        details={"max_steps": steps_budget, "low_resource_mode": low_res_mode},
                    )
        except Exception as exc:
            logger.debug("Failed switching to 1.5B browser worker: %s", exc)
            swapped_to_1_5b = False

    effective_submit = bool(allow_submit) if allow_submit is not None else _check_submit_permission(
        baxx, url, approved_tools=approved_tools
    )

    try:
        res = bm.run_interactive_session(
            url,
            lambda s_idx, snap, slog: plan_browser_step_local(baxx, goal, s_idx, snap, slog),
            max_steps=steps_budget,
            allow_submit=effective_submit,
            headless=headless,
        )
    finally:
        if swapped_to_1_5b and rt is not None and not is_low_resource_or_gaming_mode():
            restore_fn = getattr(rt, "restore_primary_model", None)
            if callable(restore_fn):
                with suppress(Exception):
                    restore_fn(slots=1)

    if res.get("captcha_blocked"):
        raise CaptchaChallengeError(
            str(res.get("captcha_url") or res.get("url") or url),
            str(res.get("captcha_title") or res.get("title") or ""),
        )

    pages = [p for p in (res.get("pages") or []) if str(p.get("text") or "").strip()]
    clean_pages, privacy_meta = sanitize_pages_for_post_scrape(
        pages,
        authenticated_session=bool(res.get("authenticated_session")),
    )

    if res.get("approval_needed"):
        detail = str(res.get("approval_detail") or "submit action")
        ap_url = str(res.get("approval_url") or res.get("url") or url)
        baxx._pending_browser_approval = {
            "tool": "browser_submit",
            "capability": "browser_submit",
            "detail": f"{detail} @ {ap_url}",
            "url": ap_url,
        }
        partial_note = ""
        if clean_pages:
            partial_note = "\n\nPartial summary before the confirmation gate:\n" + _synthesize_clean_result(
                baxx, goal, clean_pages, privacy_meta
            )
        answer = (
            f"Confirmation required before executing browser action `{detail}` at {ap_url}. "
            "Approve `browser_submit` (Allow Once / Always Allow) to proceed."
            f"{partial_note}"
        )
        return {
            **res,
            "ok": False,
            "answer": answer,
            "clean_pages": clean_pages,
            "privacy_meta": privacy_meta,
        }

    if not clean_pages:
        from core.turn_handler import build_blocked_search_prompt
        ask = build_blocked_search_prompt(
            baxx,
            goal,
            str(res.get("stopped_reason") or "Could not extract readable page content"),
            route="browser_agent",
        )
        return {
            **res,
            "ok": False,
            "answer": ask,
            "clean_pages": clean_pages,
            "privacy_meta": privacy_meta,
        }

    resolved_chat_id = str(chat_id or "").strip()
    if not resolved_chat_id:
        wcm = getattr(baxx, "_web_chat_meta", None)
        if isinstance(wcm, dict):
            resolved_chat_id = str(wcm.get("chat_id") or "").strip()

    answer = _synthesize_clean_result(
        baxx,
        goal,
        clean_pages,
        privacy_meta,
        cards=cards,
        chat_id=resolved_chat_id,
    )
    task_ctx = getattr(baxx, "browser_task_context", None)
    if task_ctx is not None and resolved_chat_id and callable(getattr(task_ctx, "record_pages", None)):
        task_ctx.record_pages(resolved_chat_id, clean_pages)
    return {
        **res,
        "answer": answer,
        "clean_pages": clean_pages,
        "privacy_meta": privacy_meta,
        "cards_applied": list(cards or ()),
        "chat_id": resolved_chat_id,
    }
