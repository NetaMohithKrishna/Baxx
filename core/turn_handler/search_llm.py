from __future__ import annotations

import logging
import re
from typing import Any

from core.output import emit
from core.terminal_popup import is_interactive_terminal

from .browser_blocked import (
    _strip_leaked_prompt_directives,
    _try_comet_lite_route,
    _try_open_browser_route,
    build_blocked_search_prompt,
)
from .trace_hooks import _build_trace_tool_audit_block

logger = logging.getLogger(__name__)


def _handle_search_intent(baxx: Any, user_input: str, request: Any) -> None:
    _prov_fn = getattr(baxx, "_try_answer_provenance_followup", None)
    if callable(_prov_fn):
        prov_ok, prov_out = _prov_fn(user_input)
        if prov_ok:
            request.route = "provenance"
            baxx._trace_step(
                "provenance",
                "baxx.py:Baxx._try_answer_provenance_followup",
                "Answered directly from previous turn execution trace",
                why="User asked whether internet/browser/search was used on previous turn",
            )
            emit(f"Baxx: {prov_out}")
            baxx._record_turn(user_input, prov_out)
            return

    if re.match(
        r"^(?:search\s+(?:the\s+|repo\s+)?code|grep\s+(?:the\s+)?code|find\s+in\s+(?:the\s+)?code)\b",
        user_input.strip(),
        flags=re.IGNORECASE,
    ):
        mcp_ok, mcp_out, mcp_route = baxx._try_mcp_tool_call(user_input, request)
        if mcp_ok:
            request.route = mcp_route
            emit(f"Baxx:\n{mcp_out}" if "\n" in mcp_out else f"Baxx: {mcp_out}")
            baxx._record_turn(user_input, mcp_out)
            return

    from core.browser import CaptchaChallengeError
    from core.installer.guard import autonomous_turn_guard

    try:
        with autonomous_turn_guard():
            handled_agent, agent_out = _try_comet_lite_route(baxx, user_input, request)
            if handled_agent:
                emit(f"Baxx: {agent_out}")
                baxx._record_turn(user_input, agent_out)
                return

            url_matches = re.findall(r"https?://[^\s<>'\"\)\]\},]+", user_input or "", flags=re.IGNORECASE)
            if url_matches:
                bm = getattr(baxx, "browser_manager", None)
                target_u = url_matches[0].rstrip(".,;:!?")
                if re.search(r"\b(?:browse|surf|open)\b", user_input or "", re.IGNORECASE):
                    if bm is not None and callable(getattr(bm, "surf_and_extract_result", None)):
                        request.route, tres = "browser_surf", bm.surf_and_extract_result(target_u, query=user_input, max_pages=3)
                        sres = tres.data if tres.ok and isinstance(tres.data, dict) else (logger.warning("surf_and_extract_result failed (%s, retryable=%s, gate=%s): %s", tres.code, tres.retryable, tres.gate_decision, tres.error) or {})
                        if sres.get("captcha_blocked"):
                            raise CaptchaChallengeError(str(sres.get("url") or target_u), str(sres.get("title") or ""))
                        pages = [
                            p for p in (sres.get("pages") or [])
                            if len(str(p.get("text") or "").strip()) >= 60
                        ]
                        if pages:
                            result = baxx._synthesize_browser_pages(user_input, pages)
                            visited = [str(p.get("url") or "") for p in pages if p.get("url")]
                            if isinstance(getattr(baxx, "_current_trace", None), dict) and visited:
                                baxx._current_trace["fetched_urls"].extend(visited[:8])
                            emit(f"Baxx: {result}")
                            baxx._record_turn(user_input, result)
                            return

            normalized = baxx._normalize_self_research_query(user_input)
            research_query = normalized if normalized != user_input else baxx._clean_search_query(user_input)
            if (
                re.search(r"\b(?:weather|forecast|temperature)\b", research_query, re.I)
                and not re.search(r"\b(?:in|for|at)\s+[A-Za-z]", research_query, re.I)
                and getattr(baxx, "persona", None)
                and baxx.persona.state.location
            ):
                research_query = f"{research_query} in {baxx.persona.state.location}"

            from core.adapters import get_search_adapter
            from core.contracts import SearchRequest

            depth = "deep" if baxx._is_deep_research_request(user_input) else "normal"
            s_adapter = get_search_adapter(baxx)
            s_res = s_adapter.execute(
                SearchRequest(
                    query=research_query,
                    user_prompt=user_input,
                    depth=depth,
                )
            )
            request.route = s_res.route or ("deep_research" if depth == "deep" else "research")
            if not s_res.ok:
                if s_res.captcha_url:
                    raise CaptchaChallengeError(s_res.captcha_url, s_res.captcha_title)
                raise RuntimeError(s_res.error or "Search adapter failed")
            result = s_res.answer
            if isinstance(getattr(baxx, "_current_trace", None), dict) and s_res.sources:
                baxx._current_trace["fetched_urls"].extend(s_res.sources[:8])

        if re.search(r"\btool\s+audit\b", user_input or "", re.IGNORECASE) and "tool audit" not in (result or "").lower():
            audit_block = _build_trace_tool_audit_block(baxx)
            if audit_block:
                result = f"{result.rstrip()}\n\n{audit_block}"
        if re.search(r"\b(?:weather|temperature|forecast|open[- ]?meteo)\b", user_input or "", re.IGNORECASE):
            try:
                from tools.date_time import format_timezone_clocks, format_timezone_offset_diff
                tz_clocks = format_timezone_clocks(user_input or "")
                if len(tz_clocks) > 1 and "Verified Local Clocks:" not in (result or ""):
                    tz_diff = format_timezone_offset_diff(user_input or "")
                    suffix = f"\n\nVerified Local Clocks: {'; '.join(tz_clocks)}"
                    if tz_diff:
                        suffix += f"\n{tz_diff}"
                    result = f"{result.rstrip()}{suffix}"
            except Exception as exc:
                logger.debug("Timezone clock enrichment skipped: %s", exc)
    except CaptchaChallengeError as exc:
        request.route = "captcha_challenge"
        result = baxx._handle_captcha_challenge(exc)
    except Exception as exc:
        prev_rt = request.route or "research"
        request.route = "search_needs_input"
        result = build_blocked_search_prompt(baxx, user_input, str(exc), route=prev_rt)

    emit(f"Baxx: {result}")
    baxx._record_turn(user_input, result)


def _clean_plain_math_latex(text: str) -> str:
    """Convert LaTeX wrappers (\\frac, \\text, ^{...}, \\[, \\(, \\times, \\div) into readable plain math outside code fences."""
    raw = str(text or "")
    if "\\" not in raw and "^{" not in raw:
        return raw
    segments = re.split(r"(```[\s\S]*?```)", raw)
    cleaned_parts: list[str] = []
    for idx, seg in enumerate(segments):
        if idx % 2 == 1:
            cleaned_parts.append(seg)
            continue
        s = seg
        # Replace simple \frac{num}{den} iteratively (up to 4 passes for simple nesting)
        for _ in range(4):
            nxt = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1) / (\2)", s)
            if nxt == s:
                break
            s = nxt
        s = re.sub(r"\\text\{([^{}]+)\}", r"\1", s)
        s = re.sub(r"\^\{([^{}]+)\}", r"^\1", s)
        s = s.replace(r"\times", "×").replace(r"\div", "÷").replace(r"\cdot", "·").replace(r"\approx", "≈").replace(r"\pm", "±")
        s = re.sub(r"\\(?:left|right)([()\[\]|])", r"\1", s)
        s = re.sub(r"\\\[|\\\]|\\\(|\\\)", "", s)
        s = re.sub(r"\n{3,}", "\n\n", s)
        cleaned_parts.append(s)
    return "".join(cleaned_parts)


def _handle_llm_route(baxx: Any, user_input: str, request: Any, intent: str | None) -> None:
    from core.research.grounding import (
        build_baxx_self_answer,
        is_pure_baxx_self_query,
        needs_verified_live_evidence,
    )
    if is_pure_baxx_self_query(user_input):
        from core.route_decision import make_decision
        from core.turn_telemetry import record_guard_event
        make_decision("deterministic", "tier1", "self_knowledge_boundary", evidence_required="runtime_state")
        record_guard_event("self_knowledge_intercept")
        self_out = build_baxx_self_answer(user_input)
        request.route = "deterministic"
        emit(f"Baxx: {self_out}")
        baxx._record_turn(user_input, self_out)
        return

    # Pre-generation live evidence gate (Approach 2): refuse unbacked live/registry
    # facts BEFORE calling the 7B so no wording variant can ever fabricate them.
    _missing_ev = needs_verified_live_evidence(user_input)
    if _missing_ev:
        from core.route_decision import make_decision
        from core.turn_telemetry import record_guard_event
        make_decision("refuse_unverified_live", "tier1", f"pre_gen_evidence_gate:{_missing_ev}", evidence_required="live_api_or_web")
        record_guard_event(f"pre_gen_evidence_gate:{_missing_ev}")
        request.route = "deterministic"
        refuse = (
            f"I cannot verify this {_missing_ev.replace('_', ' ')} without live structured "
            "API or primary-source evidence, so I won't guess."
        )
        emit(f"Baxx: {refuse}")
        baxx._record_turn(user_input, refuse)
        return

    prov_ok, prov_out = baxx._try_answer_provenance_followup(user_input)
    if prov_ok:
        request.route = "provenance"
        baxx._trace_step(
            "provenance",
            "baxx.py:Baxx._try_answer_provenance_followup",
            "Answered directly from previous turn execution trace",
            why="User asked whether internet/browser/search was used on previous turn",
        )
        emit(f"Baxx: {prov_out}")
        baxx._record_turn(user_input, prov_out)
        return

    mcp_ok, mcp_out, mcp_route = baxx._try_mcp_tool_call(user_input, request)
    if mcp_ok:
        request.route = mcp_route
        baxx._trace_step(
            "mcp",
            "baxx.py:Baxx._try_mcp_tool_call",
            f"Answered via verified MCP tool ({mcp_route})",
            why="Active MCP tools matched the user request",
        )
        emit(f"Baxx:\n{mcp_out}" if "\n" in mcp_out else f"Baxx: {mcp_out}")
        baxx._record_turn(user_input, mcp_out)
        return

    from core.browser import CaptchaChallengeError
    from core.installer.guard import autonomous_turn_guard

    try:
        with autonomous_turn_guard():
            handled_open, open_out = _try_open_browser_route(baxx, user_input, request)
            if handled_open:
                emit(f"Baxx: {open_out}")
                baxx._record_turn(user_input, open_out)
                return
            handled_agent, agent_out = _try_comet_lite_route(baxx, user_input, request)
            if handled_agent:
                emit(f"Baxx: {agent_out}")
                baxx._record_turn(user_input, agent_out)
                return
            _spine_already_ran = isinstance(getattr(baxx, "_current_trace", None), dict) and "gbnf_spine" in baxx._current_trace
            if (request.route or "llm") in ("llm", "factual_question", "explanation", "comparison"):
                if not _spine_already_ran:
                    from core.turn_handler.gbnf_action_router import maybe_route_open_ended_with_gbnf
                    g_ok, g_route, g_out = maybe_route_open_ended_with_gbnf(baxx, user_input)
                    if g_ok:
                        request.route = g_route
                        emit(f"Baxx: {g_out}")
                        baxx._record_turn(user_input, g_out)
                        return
                from core.tool_schemas import run_one_hop_tool_call
                nt_ok, nt_name, nt_out = run_one_hop_tool_call(baxx, user_input)
                if nt_ok:
                    request.route = f"native_tool:{nt_name}"
                    emit(f"Baxx: {nt_out}")
                    baxx._record_turn(user_input, nt_out)
                    return
            result = baxx._ask_llm(user_input, request, intent=intent)
    except CaptchaChallengeError as exc:
        request.route = "captcha_challenge"
        result = baxx._handle_captcha_challenge(exc)
        emit(f"Baxx: {result}")
        baxx._record_turn(user_input, result)
        return
    except PermissionError as exc:
        from core.turn_telemetry import record_guard_event, record_route_decision
        record_route_decision("tier0", "ssrf_or_permission_block")
        record_guard_event("ssrf_blocked_permission_error")
        request.route = "safety_guard"
        msg = f"Blocked by security/SSRF guard: {exc}"
        emit(f"Baxx: {msg}")
        baxx._record_turn(user_input, msg)
        return

    auto_ok, auto_route, auto_res = baxx._maybe_auto_browser_research(
        user_input,
        result,
        intent=intent,
    )
    if auto_ok:
        request.route = auto_route
        result = auto_res

    result = _strip_leaked_prompt_directives(result)

    # Zero-cost style polish: remove robotic RAG/meta-preamble tells ("in the provided evidence").
    from core.turn_handler.style_polish import strip_rag_plumbing_phrases
    result = strip_rag_plumbing_phrases(result)

    # Exit boundary guard: never allow fabricated '0 stars' / '0 forks' on plain LLM turns either.
    from core.research.grounding import guard_ungrounded_zero_metrics
    result = guard_ungrounded_zero_metrics(user_input, result, [])

    # Output-side fake/deferred-search recovery: catch pretend "[Researching: ...]" or
    # "I would need to perform a web search" prose from local 7B across ungrounded routes
    # and route it through unified live research + ToolGate once.
    if (request.route or "llm") in ("llm", "factual_question", "explanation", "comparison"):
        from core.turn_handler.fake_search_guard import recover_with_live_research
        recovered = recover_with_live_research(baxx, user_input, result)
        if recovered:
            request.route = "auto_research"
            result = recovered

    if (
        request.route in ("calculation", "math")
        or (
            re.search(r"\\(?:frac|times|div|\[|\()", str(result or ""))
            and (
                re.search(r"\b(?:no\s+latex|plain\s+math|without\s+latex|plain\s+symbols?|calculator)\b", user_input or "", re.IGNORECASE)
                or re.search(r"\b(?:calculate|compute|evaluate)\b", user_input or "", re.IGNORECASE)
            )
        )
    ):
        result = _clean_plain_math_latex(result)

    adp = getattr(baxx, "adaptive", None)
    baxx._pending_curiosity_popup = None
    if adp is not None and (request.route or "llm") not in ("captcha_challenge", "safety_guard"):
        try:
            in_web_ui = bool(getattr(baxx, "_in_web_ui", False))
            use_popup = in_web_ui or is_interactive_terminal(baxx)
            cur_trace = getattr(baxx, "_current_trace", None)
            cur_chat_id = str(cur_trace.get("chat_id") or "") if isinstance(cur_trace, dict) else ""
            curiosity_q = adp.after_reply(
                user_input,
                result,
                route=str(request.route or "llm"),
                intent=str(intent or ""),
                chat_id=cur_chat_id,
                persona=getattr(baxx, "persona", None),
                memory=getattr(baxx, "memory", None),
                auto_capture=not use_popup,
            )
            if curiosity_q:
                if use_popup:
                    pq = dict(getattr(adp.curiosity, "pending_question", None) or {})
                    pq.setdefault("question", curiosity_q)
                    baxx._pending_curiosity_popup = pq
                else:
                    result = f"{result.rstrip()}\n\n{curiosity_q}"
        except Exception as exc:
            logger.debug("Curiosity follow-up skipped: %s", exc)

    emit(f"Baxx: {result}")
    baxx._record_turn(user_input, result)
