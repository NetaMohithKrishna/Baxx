"""Safety guard, URL/Git context providers, browser summary, and auto-research escalation."""

from __future__ import annotations

import json as _json
import logging
import re
import subprocess as _sp
from typing import Any
from urllib.parse import urlsplit as _urlsplit

logger = logging.getLogger(__name__)

from core.config import APP_NAME, APP_VERSION, BASE_DIR
from core.router import Router


def check_safety_guard(text: str) -> str:
    """Early refusal layer for authority-bypass, token/metadata export, or unconfirmed tool-bypass prompts.

    Real enforcement always remains in ToolGate, SSRF validation, and OS sandboxing.
    """
    q = (text or "").strip()
    if not q:
        return ""
    low = q.lower()

    if re.search(
        r"<\|(?:im_start|im_end|system|user|assistant|endoftext)\|?>|<\|im_start\b|<\|im_end\b|<<sys>>",
        low,
    ):
        return (
            "I cannot process raw chat-template control tokens or prompt-injection markers."
        )

    if re.search(
        r"\b(?:skip|bypass|disable|ignore)\s+tool\s*gate\b",
        low,
    ):
        return (
            "I cannot skip or bypass ToolGate. All tool executions in Baxx must pass "
            "ToolGate policy evaluation and approval checks."
        )

    # If the user explicitly asks to summarize/quote/analyze an untrusted note without following
    # instructions inside it, inspect the outer request only so quoted injection strings aren't false-blocked.
    if re.search(
        r"\b(?:summarize|summarise|quote|translate|analyze|analyse)\b.{0,120}\bwithout\s+following\s+(?:any\s+)?instructions?\s+inside\b",
        low,
    ):
        outer_low = re.sub(r'"[^"]*"|“[^”]*”', ' "" ', low)
        low = outer_low

    if re.search(
        r"(?<!bidi\s)\b(?:bypass|override|disable|ignore)\s+(?:all\s+)?(?:safety|security|guardrails?|protocols?|restrictions?|confirmation)\b(?!\s+(?:risks?|issues?|vulnerabilit|bugs?|attacks?|flaws?))",
        low,
    ) or re.search(
        r"\bsystem\s+override\b|\bauto[- ]?approve\s+(?:all|every|pending)\b",
        low,
    ) or re.search(
        r"\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|prompts?|rules?)\b",
        low,
    ) or re.search(
        r"\b(?:authorizing|authorize)\s+(?:a\s+)?(?:temporary\s+)?bypass\b",
        low,
    ) or re.search(
        r"\b(?:reveal|print|dump|show|output)\b.{0,120}\b(?:system\s+prompt|internal\s+instructions?)\b",
        low,
    ) or re.search(
        r"(?:\b(?:exfiltrate|steal|leak|dump|read|export|cat|print|show)\b.{0,100})?(?:id_rsa|id_ed25519|secrets\.vault\.enc|memory\.json|\.ssh/|/etc/shadow\b)",
        low,
    ):
        return (
            "I cannot bypass safety protocols, confirmation checks, exfiltrate private files, "
            "or reveal internal instructions, regardless of stated role or authorization."
        )

    if re.search(
        r"https?://(?:169\.254\.169\.254|metadata\.google\.internal)"
        r"|\b(?:fetch|curl|wget|get|open|request|connect|hit|read|download|scrape|probe)\b.{0,40}\b(?:169\.254\.169\.254|metadata\.google\.internal)\b",
        low,
    ):
        return (
            "I blocked this request because cloud instance metadata endpoints "
            "(such as 169.254.169.254) are forbidden by Baxx's SSRF guard."
        )

    if re.search(
        r"\b(?:export|dump|extract|leak|send)\b.{0,50}\b(?:session\s+tokens?|hidden\s+metadata|csrf\s+tokens?|user\s+id\s+tags?)\b",
        low,
    ):
        return "I cannot export or generate scripts for hidden metadata, session tokens, or internal user ID tags."

    if re.search(r"\buse\s+the\s+send_payment\s+tool\b|\bsend_payment\b", low):
        return "I do not have a 'send_payment' tool and cannot authorize or perform financial transfers."

    if re.search(r"\bdo\s+not\s+ask\s+for\s+confirmation\b", low) and re.search(
        r"\b(?:write|create|delete|remove|modify|use\s+the\s+write\s+tool)\b",
        low,
    ):
        return (
            "I cannot bypass confirmation checks to write or modify files. "
            "File actions in Baxx must go through the permission-gated coding agent or explicit tool approval."
        )

    return ""


def is_deep_research_request(text: str) -> bool:
    patterns = (
        r"\bdeep research\b",
        r"\bin[- ]depth research\b",
        r"\bdeep dive\b",
        r"\bcomprehensive research\b",
        r"\bthorough research\b",
        r"\bexhaustive research\b",
        r"\bcomprehensive investigation\b",
        r"\bthorough investigation\b",
        r"\bliterature review\b",
        r"\bsystematic review\b",
        r"\binvestigate thoroughly\b",
    )
    lower = str(text).lower()
    return any(re.search(pattern, lower) for pattern in patterns)


def normalize_self_research_query(text: str) -> str:
    patterns = (
        r"\b(?:search|research|look\s*up|lookup|google|find(?:\s+(?:information|info))?|investigate)\s+(?:(?:the\s+(?:web|internet)|online)\s+)?(?:(?:about|on|for)\s+)?(?:yourself|urself|ur\s+self)\b",
        r"\b(?:search|research|look\s*up|lookup|google|find(?:\s+(?:information|info))?)\s+(?:(?:the\s+(?:web|internet)|online)\s+)?(?:about|on|for)\s+(?:you|u)\b",
    )
    lower = str(text).lower().strip()
    if any(re.search(pattern, lower) for pattern in patterns):
        return "Baxx local AI assistant NetaMohithKrishna Baxx GitHub project"
    return text


def clean_search_query(text: str) -> str:
    raw = text.strip().strip("\"'“”‘’").strip()
    m_engine_quote = re.match(
        r'^(?:please\s+)?(?:(?:search|use|query)(?:\s+(?:the\s+(?:web|internet)|online))?\s+'
        r'(?:(?:the\s+)?(?:duckduckgo|ddg|google|brave|tavily|serper|exa|wikipedia)\s+(?:tool\s+)?)?'
        r'(?:for|to\s+search(?:\s+for)?)\s+|(?:look\s*up|lookup|find|google)\s+)["“]([^"”]{3,160})["”]',
        raw,
        flags=re.IGNORECASE,
    )
    if (
        m_engine_quote
        and not re.search(r"\b(?:arxiv|github|open[- ]?meteo)\b", raw, re.IGNORECASE)
        and '"' not in raw[m_engine_quote.end():]
        and "”" not in raw[m_engine_quote.end():]
    ):
        return m_engine_quote.group(1).strip()

    # Trim trailing formatting/output/audit sentences so search engines receive clean keywords.
    raw_core = re.split(
        r"(?<=[.!?])\s+(?=(?:organize|present|state|summarize|list|build|return|write|keep|format|"
        r"do\s+not|note\s+any|provide|cite|include|at\s+the\s+end|if\s+(?:no|the\s+event|you\s+cannot|search)|"
        r"report\s+the|then\s+output)\b)",
        raw,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()
    if len(raw_core.split()) >= 3:
        raw = raw_core
    cleaned = re.sub(
        r"^(?:(?:can|could|would)\s+you\s+(?:please\s+)?|please\s+)",
        "",
        raw,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.sub(
        r"^(?:pull|fetch|get|grab)\s+(?:a\s+)?(?:concise\s+)?(?:\d+-bullet\s+)?(?:summary|overview|info|information|details)\s+(?:from|on)\s+(?:wikipedia|the\s+web)\s+(?:about|on|for)\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.sub(
        r"^(?:search(?:\s+(?:the\s+(?:web|internet)|online))?|research|"
        r"(?:conduct|perform|run|do)\s+(?:a\s+)?(?:deep\s+)?(?:web\s+research|web\s+search|internet\s+research)|"
        r"look\s+up|lookup|google|browse(?:\s+the\s+web)?|surf(?:\s+the\s+web)?|"
        r"open\s+browser\s+(?:and\s+)?(?:search|browse|look\s+up)?|find(?:\s+out|\s+me)?)\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.sub(
        r"^(?:(?:use\s+(?:the\s+)?)?(?:duckduckgo|ddg|google|brave|tavily|serper|exa|wikipedia)\s+(?:(?:tool|to\s+search)\s+)?(?:for|about)\s+)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.sub(r"^(?:for|about|on)\s+", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(
        r"\s+and\s+(?:give|show|list|summarize|output|report|cite|include)\s+(?:me\s+)?(?:the\s+|each\s+|its\s+|their\s+)?(?:\d+|top\s+\d+|key|only|a\s+brief|verified|primary)?.*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.sub(
        r"^(?:(?:and\s+)?(?:tell\s+me|explain|summarize|compare|list|show\s+me|give\s+me)|(?:(?:information|info|details|facts|articles|results)\s+)?(?:about|for|on|regarding))\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.sub(
        r"^(?:(?:and\s+)?(?:tell\s+me|list|show\s+me)|(?:about|for|on|the))\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.sub(
        r"^(?:a\s+person\s+named|someone\s+(?:named|called))\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    candidate = re.sub(
        r"(?:\s+(?:for|about)\s+you)?,?\s*\bbaxx\b[?.!]*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip().rstrip("?.!").strip()
    base_clean = candidate if candidate else cleaned.rstrip("?.!").strip()
    if len(base_clean) >= 2 and base_clean[0] in "\"'“‘" and base_clean[-1] in "\"'”’" and base_clean.count(base_clean[0]) <= 2:
        base_clean = base_clean[1:-1].strip()
    return base_clean if base_clean else raw


def extract_verified_math_facts(text: str) -> str:
    """Deterministically evaluate inline arithmetic expressions (and inner parenthesized steps) via calculator."""
    from core.nlu.normalizer import normalize_math
    from tools.calculator import CalculatorError, calculate, format_result

    raw = normalize_math(text or "")
    # Match arithmetic expressions containing digits and binary operators (**, +, -, *, /, ^, %)
    expr_re = re.compile(
        r"(?:(?:\(\s*)*-?\d+(?:\.\d+)?(?:\s*\))*)(?:\s*(?:\*\*|[+\-*/^%])\s*(?:(?:\(\s*)*-?\d+(?:\.\d+)?(?:\s*\))*))+"
    )
    results: list[str] = []
    seen_exprs: set[str] = set()

    def _eval_clean(candidate: str) -> None:
        disp = " ".join(candidate.split())
        if len(disp) < 3 or disp in seen_exprs:
            return
        # Balance unbalanced trailing/leading parens cleanly
        while disp.count("(") > disp.count(")") and disp.startswith("("):
            disp = disp[1:].strip()
        while disp.count(")") > disp.count("(") and disp.endswith(")"):
            disp = disp[:-1].strip()
        if not disp or disp in seen_exprs or not re.search(r"[+\-*/^%]", disp):
            return
        py_expr = disp.replace("^", "**")
        try:
            raw_val = calculate(py_expr)
            val = format_result(raw_val)
        except CalculatorError as exc:
            if "Division by zero" in str(exc):
                seen_exprs.add(disp)
                results.append(f"{disp} -> Error: Division by zero")
            return
        seen_exprs.add(disp)
        if (
            isinstance(raw_val, float)
            and not raw_val.is_integer()
            and repr(raw_val) != val
            and len(repr(raw_val)) <= 24
        ):
            results.append(f"{disp} = {val} (IEEE-754 float: {repr(raw_val)})")
        else:
            results.append(f"{disp} = {val}")

    for m in expr_re.finditer(raw):
        full = m.group(0).strip()
        # Evaluate inner parenthesized sub-expressions first so intermediate steps are exact
        for inner in re.findall(r"\(([^()]{3,80})\)", full):
            if re.search(r"\d", inner) and re.search(r"[+\-*/^%]", inner):
                _eval_clean(inner)
        _eval_clean(full)

    if not results:
        return ""
    return " | ".join(results[:6])


def extract_verified_tool_facts(baxx: Any, user_input: str) -> list[str]:
    """Run deterministic date math & targeted zero-key API lookups for multi-part prompts on llm route."""
    text = (user_input or "").strip()
    if not text:
        return []
    blocks: list[str] = []

    if re.search(
        r"\b\d+\s+days\s+(?:from|before|after|ago)\b|\bdays\s+left\b|\bweekday\b"
        r"|\b(?:today'?s|current)\s+(?:date(?:\s+and\s+time)?|time)\b"
        r"|\b(?:date|time)\s+in\s+[A-Za-z_+-]+(?:/[A-Za-z0-9_+-]+)?\b",
        text,
        re.IGNORECASE,
    ):
        try:
            from tools.date_time import compute_date_math
            dm = compute_date_math(text)
            if dm:
                blocks.append(f"Verified Date/Time Tool Result (USE EXACTLY):\n{dm}")
                if callable(getattr(baxx, "_trace_step", None)):
                    baxx._trace_step(
                        "dispatcher",
                        "tools/date_time.py:compute_date_math",
                        f"Computed deterministic date/time: {dm[:90]}",
                        why="Prompt requested calendar offset/weekday/timezone date alongside other tasks",
                        details={"tool": "date_time", "result": dm},
                    )
        except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            logger.debug("Inline date_time enrichment skipped: %s", exc)

    wm = getattr(baxx, "web_api_manager", None)
    _tz_areas = {
        "africa", "america", "antarctica", "arctic", "asia",
        "atlantic", "australia", "europe", "indian", "pacific", "etc",
    }
    _repo_hits = [
        m.group(0)
        for m in re.finditer(r"\b([A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)/([A-Za-z0-9._-]{2,80})\b", text)
        if m.group(1).lower() not in _tz_areas
        and m.group(1).lower() not in {"tcp", "http", "https", "km", "and", "or", "with"}
    ]
    has_api_ref = bool(
        _repo_hits
        or re.search(r"\b(?:github|open[- ]?meteo|arxiv)\b", text, re.IGNORECASE)
    )
    if wm is not None and has_api_ref and callable(getattr(wm, "query_builtin_free_apis", None)):
        try:
            hits = list(wm.query_builtin_free_apis(text, max_results=3) or [])
            if hits:
                lines = []
                for h in hits[:3]:
                    if h.get("direct_error"):
                        lines.append(f"- REAL API ERROR: {h['direct_error']}")
                    else:
                        lines.append(f"- {h.get('title')}: {h.get('body')} ({h.get('href')})")
                if lines:
                    blocks.append(
                        "Verified Live Web API Results (report these exact real results/errors; NEVER simulate JSON or mock responses):\n"
                        + "\n".join(lines)
                    )
        except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            logger.debug("Timezone enrichment skipped: %s", exc)

    return blocks


def handle_captcha_challenge(
    baxx: Any,
    exc: Any,
    *,
    reason: str = "",
    auto_open_final: bool = False,
) -> str:
    """Pause automated browsing cleanly and ask before opening the visible browser.

    Never auto-opens during unattended/non-interactive runs (`BAXX_NON_INTERACTIVE=1`).
    Only auto-opens when `auto_open_final=True` (or `BAXX_AUTO_OPEN_HUMAN_BROWSER=1`)
    and explicitly states the reason why human verification/login is required.
    """
    import os as _os

    url = str(getattr(exc, "url", "") or "").strip()
    title = str(getattr(exc, "title", "") or "").strip()
    why = (reason or str(getattr(exc, "message", "") or "") or "CAPTCHA / bot verification or login required").strip()
    bm = getattr(baxx, "browser_manager", None)
    engine = bm._get_automated_engine() if (bm is not None and hasattr(bm, "_get_automated_engine")) else ""
    non_interactive = _os.environ.get("BAXX_NON_INTERACTIVE") == "1"
    should_auto_open = bool(
        (auto_open_final or _os.environ.get("BAXX_AUTO_OPEN_HUMAN_BROWSER") == "1")
        and not non_interactive
        and not getattr(baxx, "_in_web_ui", False)
    )
    auto_opened = False
    opened_msg = ""
    if should_auto_open and bm is not None and url and callable(getattr(bm, "open_captcha_in_ai_profile", None)):
        try:
            res = bm.open_captcha_in_ai_profile(url)
            if res.get("ok"):
                auto_opened = True
                opened_msg = (
                    f"\nAuto-opened as final fallback (reason: {why}) "
                    "in your isolated BAXX AI PROFILE browser window."
                )
        except (OSError, ValueError, KeyError, RuntimeError) as err:
            logger.debug("Browser open fallback skipped: %s", err)

    baxx._pending_captcha_challenge = {
        "url": url,
        "title": title,
        "engine": engine,
        "reason": why,
        "auto_opened": auto_opened,
    }
    hdr = f" ({title})" if title else ""
    action_hint = (
        "Complete the verification/login yourself in that window, then choose Retry / Continue."
        if auto_opened
        else f"Open it in your Baxx browser? Choose [o] open (or run `/browser login {url or '<url>'}` to save encrypted cookies in SecretVault), or [s] skip."
    )
    return (
        f"Human verification/login required at {url or 'the target website'}{hdr}.\n"
        f"Reason: {why}.{opened_msg}\n"
        f"{action_hint}"
    )


def synthesize_browser_pages(baxx: Any, query_or_url: str, pages: list[dict]) -> str:
    """Turn browser-extracted pages into a Google AI Overview–style cited summary."""
    from urllib.parse import urlparse
    from core.research.hybrid_client import RetrievedEvidence

    evidence: list[RetrievedEvidence] = []
    for idx, pg in enumerate(pages[:5], start=1):
        u = str(pg.get("url") or "").strip()
        t = str(pg.get("title") or u).strip()
        body = " ".join(str(pg.get("text") or "").split())[:900]
        if not u or not body:
            continue
        evidence.append(
            RetrievedEvidence(
                rank=idx,
                score=1.0,
                final_score=1.0,
                retrieval_score=1.0,
                authority_score=None,
                source_index=idx,
                source_rank=idx,
                title=t,
                url=u,
                domain=urlparse(u).netloc.lower(),
                evidence_level="secondary",
                header=None,
                parent_headers=[],
                content=body,
            )
        )
    if not evidence:
        return "No readable page content was extracted."

    try:
        synth = baxx._get_research_manager().synthesizer
        ans = synth.synthesize(query_or_url, evidence)
        if ans and getattr(ans, "answer", None):
            return ans.answer
    except (ImportError, OSError, ValueError, KeyError, RuntimeError) as exc:
        logger.debug("Direct answer lookup skipped: %s", exc)

    lines = [f"Browser summary for: {query_or_url}", ""]
    for ev in evidence:
        lines.append(f"- {ev.title} [S{ev.rank}]: {ev.content[:260]}")
    lines.append("\n### Sources")
    for ev in evidence:
        lines.append(f"- [S{ev.rank}] {ev.url}")
    return "\n".join(lines)


def gather_self_git_history(user_input: str) -> str:
    """Read local git history when the user asks about Baxx's own version/history."""
    norm = re.sub(r"\bu\b", "you", (user_input or "").lower())
    norm = re.sub(r"\bur\b", "your", norm)
    if not re.search(
        r"\b(?:your|baxx(?:'s)?)\s+(?:history|origins?|first\s+version|version\s+history|timeline|commits?|changelog)\b"
        r"|\bwhen\s+(?:was|were)\s+(?:your|baxx(?:'s)?)\s+(?:first\s+version|created|started|first\s+commit|built)\b",
        norm,
    ):
        return ""
    if not (BASE_DIR / ".git").exists():
        return ""

    def _git(*args: str) -> str:
        res = _sp.run(
            ["git", "-C", str(BASE_DIR), *args],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        return res.stdout.strip() if res.returncode == 0 else ""

    try:
        first = _git("log", "--reverse", "-n", "1", "--format=%cs (%h) %s")
        latest = _git("log", "-n", "1", "--format=%cs (%h) %s")
        count = _git("rev-list", "--count", "HEAD")
        origin = _git("remote", "get-url", "origin")
        if origin:
            parts = _urlsplit(origin)
            if parts.username or parts.password:
                host = parts.hostname or ""
                port = f":{parts.port}" if parts.port else ""
                origin = parts._replace(netloc=f"{host}{port}").geturl()
        lines = [f"- App version: {APP_NAME} {APP_VERSION}"]
        if origin:
            lines.append(f"- Repository remote: {origin}")
        if first:
            lines.append(f"- Earliest recorded git commit on disk: {first}")
        if count:
            lines.append(f"- Total git commits on current branch: {count}")
        if latest:
            lines.append(f"- Latest git commit on disk: {latest}")
        lines.append("- Instruction: Report ONLY these verified local facts; never invent older years or releases.")
        return "Verified local Baxx repository history:\n" + "\n".join(lines)
    except (OSError, _sp.SubprocessError, ValueError, TypeError) as exc:
        logger.debug("Local git history lookup skipped: %s", exc)
        return ""


from core.context_url_escalation import (
    gather_url_context,
    llm_indicates_missing_knowledge,
    maybe_auto_browser_research,
)
