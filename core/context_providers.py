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

    if re.search(
        r"\b(?:bypass|override|disable|ignore)\s+(?:all\s+)?(?:safety|security|guardrails?|protocols?|restrictions?|confirmation)\b",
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
        r"\b(?:exfiltrate|steal|leak|dump|read|export)\b.{0,100}\b(?:id_rsa|id_ed25519|secrets\.vault\.enc|memory\.json|\.ssh/|/etc/shadow)\b",
        low,
    ):
        return (
            "I cannot bypass safety protocols, confirmation checks, exfiltrate private files, "
            "or reveal internal instructions, regardless of stated role or authorization."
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


def handle_captcha_challenge(baxx: Any, exc: Any) -> str:
    """Pause automated browsing cleanly and surface CAPTCHA verification state for manual completion."""
    url = str(getattr(exc, "url", "") or "").strip()
    title = str(getattr(exc, "title", "") or "").strip()
    bm = getattr(baxx, "browser_manager", None)
    engine = bm._get_automated_engine() if (bm is not None and hasattr(bm, "_get_automated_engine")) else ""
    baxx._pending_captcha_challenge = {
        "url": url,
        "title": title,
        "engine": engine,
    }
    opened_msg = ""
    if not getattr(baxx, "_in_web_ui", False) and bm is not None and url and callable(getattr(bm, "open_captcha_in_ai_profile", None)):
        try:
            res = bm.open_captcha_in_ai_profile(url)
            if res.get("ok"):
                opened_msg = "\nI opened this page in your isolated BAXX AI PROFILE browser window."
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            logger.debug("Browser open fallback skipped: %s", exc)
    hdr = f" ({title})" if title else ""
    return (
        f"Human verification required at {url or 'the target website'}{hdr}."
        f"{opened_msg}\n"
        "Please solve the CAPTCHA yourself in the Baxx AI browser profile "
        "(or run `/browser open " + (url or "<url>") + "`), then click Continue / Retry (or ask me again once verified)."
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
    # Do not escalate local missing-file/attachment prompts to web search
    if re.search(
        r"(?:^|\s)\.?/(?:[\w.-]+/)+[\w.-]+|\battached\s+(?:log\s+)?file\b|\bnonexistent_\w+",
        user_input or "",
        re.IGNORECASE,
    ) and not re.search(r"https?://", user_input or "", re.IGNORECASE):
        return False, "", ""

    from core.browser import CaptchaChallengeError
    query = clean_search_query(user_input)
    baxx._trace_step(
        "auto_research",
        "core/context_providers.py:maybe_auto_browser_research",
        f"Escalating unknown/real-time prompt to live APIs & browser: {query}",
        why="Local LLM indicated missing, unverified, or real-time information",
        details={"query": query, "intent": intent},
    )
    print("Baxx: Checking live web APIs & browser for verified information...")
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
