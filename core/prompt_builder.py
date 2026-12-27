"""LLM prompt assembly with references, memory, continuity, skills, URL/git context, and grounding guards."""

from __future__ import annotations

from datetime import datetime as _dt
import logging
from pathlib import Path
import re
from typing import Any

logger = logging.getLogger(__name__)

from core.facts import (
    build_live_capabilities_summary,
    get_reference,
    is_capabilities_query,
    is_self_analysis_query,
)

_FOLLOWUP_MARKERS = (
    "tell me more", "explain more", "more details", "continue", "what about",
    "how about", "why is that", "what did you mean", "earlier", "previous",
    "that ", "this ", "it ", "they ", "them ", "those ", "these ",
    "said", "say", "mention", "mentioned", "talk", "talked", "last ",
    "before", "again", "repeat", "what was", "who was", "where was",
)


_FOLLOWUP_ANAPHORA_RE = re.compile(
    r"\b(?:it|that|this|them|those|above|previous|prior|again|instead|continue|expand|elaborate|shorter|longer)\b"
    r"|\bwho\s+am\s+i\b|\bwhat\s+did\s+we\b"
    r"|\bthe\s+same\s+(?:thing|one|file|query|topic|question|output)\b"
    r"|\b(?:explanation|solution|steps?|derivation|formula\s+used|full\s+working|how\s+did\s+you\s+get|walk\s+me\s+through|break\s+down)\b"
    r"|^\s*(?:also|and|now|then|why|what\s+about|how\s+about|more\s+detail)\b",
    re.IGNORECASE,
)

_CODE_QUOTE_EDIT_BYPASS_RE = re.compile(
    r"\b(?:quote|verbatim|exact\s+(?:text|line|json)|fix\s+line|line\s+\d+|patch|refactor|that\s+(?:code|json|snippet|error|output))\b",
    re.IGNORECASE,
)


def should_include_history(
    user_input: str,
    previous_user_text: str = "",
    *,
    intent: str = "",
) -> bool:
    """Regression guard against cross-topic history bleed (L07->L08, M13->M14, R12->R13)."""
    q = (user_input or "").strip()
    if not q:
        return False
    if intent == "follow_up":
        return True
    if _CODE_QUOTE_EDIT_BYPASS_RE.search(q):
        return True
    if _FOLLOWUP_ANAPHORA_RE.search(q):
        return True
    # Lexical overlap fallback for pronoun-free continuations.
    stop = {"the", "and", "for", "with", "that", "this", "from", "are", "was", "your", "about", "what", "how"}
    q_toks = {t for t in re.findall(r"[a-z0-9_]{3,}", q.lower()) if t not in stop}
    p_toks = {t for t in re.findall(r"[a-z0-9_]{3,}", (previous_user_text or "").lower()) if t not in stop}
    if q_toks and p_toks:
        overlap = len(q_toks & p_toks) / min(len(q_toks), len(p_toks))
        if overlap >= 0.4:
            return True
    return False


def clip_history_messages(
    messages: list[Any],
    *,
    max_messages: int = 4,
    max_total_chars: int = 900,
    max_assistant_chars: int = 180,
) -> list[dict[str, str]]:
    """Apply hard turn + char budget and clip verbose assistant prose."""
    tail = list(messages or [])[-max(1, int(max_messages)) :]
    selected: list[dict[str, str]] = []
    used = 0
    for msg in reversed(tail):
        role = str(msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", "user") or "user")
        content = str(msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", "") or "")
        if role == "assistant" and len(content) > max_assistant_chars:
            content = content[:max_assistant_chars].rstrip() + "…"
        cost = len(content)
        if selected and used + cost > max_total_chars:
            break
        selected.append({"role": role, "content": content})
        used += cost
    selected.reverse()
    return selected


_WINDOW_STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "your", "about", "what", "how", "did", "does", "have", "has", "had", "can",
    "could", "would", "should", "will", "just", "you", "our", "earlier", "before",
    "please", "tell", "show", "give", "make", "into", "over", "then", "also",
})


def _msg_role_content(msg: Any) -> tuple[str, str]:
    if isinstance(msg, dict):
        return str(msg.get("role") or "user"), str(msg.get("content") or "")
    return str(getattr(msg, "role", "user") or "user"), str(getattr(msg, "content", "") or "")


def _content_tokens(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9_]{3,}", (text or "").lower())
        if t not in _WINDOW_STOPWORDS
    }


def build_three_tier_history(
    messages: list[Any],
    user_input: str = "",
    *,
    recent_messages: int = 4,
    recent_total_chars: int = 900,
    recent_assistant_chars: int = 180,
    max_summary_chars: int = 360,
    max_recall_turns: int = 2,
    max_recall_chars: int = 420,
) -> dict[str, Any]:
    """Zero-LLM 3-tier sliding window over conversation history.

    Tier 1 (`recent`): Verbatim last `recent_messages` clipped to char budget.
    Tier 2 (`summary`): Compact 1-line topic bullets of older user turns.
    Tier 3 (`recalled`): Relevant older user/assistant pairs matching `user_input`.
    """
    all_msgs = list(messages or [])
    recent = clip_history_messages(
        all_msgs,
        max_messages=recent_messages,
        max_total_chars=recent_total_chars,
        max_assistant_chars=recent_assistant_chars,
    )
    if len(all_msgs) <= recent_messages:
        return {"recent": recent, "summary": "", "recalled": []}

    older = all_msgs[: len(all_msgs) - recent_messages]

    # Tier 2: compact deterministic digest of older user topics (newest-first cap).
    seen_topics: set[str] = set()
    summary_lines: list[str] = []
    used_sum = 0
    for msg in older:
        role, content = _msg_role_content(msg)
        if role != "user":
            continue
        snippet = re.sub(r"\s+", " ", content).strip()
        if not snippet:
            continue
        if len(snippet) > 72:
            snippet = snippet[:72].rstrip() + "…"
        key = snippet.lower()
        if key in seen_topics:
            continue
        seen_topics.add(key)
        bullet = f"- {snippet}"
        if summary_lines and used_sum + len(bullet) + 1 > max_summary_chars:
            break
        summary_lines.append(bullet)
        used_sum += len(bullet) + 1

    # Tier 3: lexical recall of older exchanges relevant to the current query.
    recalled: list[dict[str, str]] = []
    q_toks = _content_tokens(user_input)
    if q_toks and older:
        scored_pairs: list[tuple[float, int, str, str]] = []
        i = 0
        while i < len(older):
            r, c = _msg_role_content(older[i])
            if r == "user":
                a_text = ""
                if i + 1 < len(older):
                    r2, c2 = _msg_role_content(older[i + 1])
                    if r2 == "assistant":
                        a_text = c2
                        i += 1
                p_toks = _content_tokens(c + " " + a_text[:240])
                if p_toks:
                    hit = len(q_toks & p_toks)
                    if hit >= 1:
                        score = hit / max(1, len(q_toks))
                        scored_pairs.append((score, i, c, a_text))
            i += 1
        scored_pairs.sort(key=lambda item: (item[0], item[1]), reverse=True)
        used_rec = 0
        for _score, _idx, u_txt, a_txt in scored_pairs[:max_recall_turns]:
            u_clip = re.sub(r"\s+", " ", u_txt).strip()[:120]
            a_clip = re.sub(r"\s+", " ", a_txt).strip()[:160]
            cost = len(u_clip) + len(a_clip)
            if recalled and used_rec + cost > max_recall_chars:
                break
            recalled.append({"user": u_clip, "assistant": a_clip})
            used_rec += cost

    return {
        "recent": recent,
        "summary": "\n".join(summary_lines),
        "recalled": recalled,
    }


_BULK_LIST_RE = re.compile(
    r"\b(?:give|list|write|generate|show|provide)\s+(?:me\s+)?(?:at\s+least\s+)?"
    r"(?:(?:2[5-9]|[3-9]\d|\d{3,})(?:\s+more)?|dozens\s+of)\b",
    re.IGNORECASE,
)


def is_bulk_list_request(user_input: str) -> bool:
    """True only for explicit bulk-enumeration asks (e.g. 'give 100 more tools')."""
    return bool(_BULK_LIST_RE.search(user_input or ""))


def build_llm_prompt(
    baxx: Any,
    user_input: str,
    memory_context: str = "",
    intent: str | None = None,
) -> str:
    """Build the smallest useful grounded prompt for the active account."""
    reference = get_reference(user_input)
    lowered = " " + user_input.lower().strip() + " "

    has_messages = len(baxx.conversation.get_messages()) >= 2
    is_bare_style_directive = bool(
        re.fullmatch(
            r"(?:please\s+)?(?:reply|respond|answer|write|speak|be|sound|keep\s+replies)\s+"
            r"(?:only\s+)?(?:in|with|using)\s+[^?!]{3,80}[.!]?",
            (user_input or "").strip(),
            re.IGNORECASE,
        )
        and not re.search(r"\b(?:above|previous|that|this|it|question|file|calculate)\b", user_input or "", re.IGNORECASE)
    )
    needs_history = (
        has_messages
        and not is_bare_style_directive
        and (
            any(marker in lowered for marker in _FOLLOWUP_MARKERS)
            or not reference
        )
    )

    if reference and not memory_context and not needs_history:
        return (
            "Answer accurately and concisely using only the reference. "
            "Do not invent specifications.\n"
            f"Reference: {reference}\n"
            f"User: {user_input.strip()}\n"
            "Assistant:"
        )

    base_system = getattr(baxx, "system_prompt", None) or (
        "You are Baxx. "
        "Answer accurately and concisely in English unless the user clearly writes in another natural language "
        "(never switch languages on gibberish, symbols, or emojis). "
        "Use supplied facts and memory when relevant. "
        "If the user's request is ambiguous, missing required details (target file, city, repo, time range, or pronoun reference), "
        "or cannot be verified cleanly, ask a concise clarifying question directly in your reply BEFORE guessing or giving any unverified details. "
        "Do NOT invent hardware specifications, missing attachment/file contents, nonexistent/hypothetical GitHub issues, "
        "placeholder paper titles/authors, webpage quotes, product prices/UPCs, or simulated HTTP/form responses you did not actually run."
    )
    today_str = _dt.now().strftime("%A, %d %B %Y")
    am = getattr(baxx, "account_manager", None)
    active_acct = am.get_active() if am else None
    if active_acct is not None:
        system = f"{base_system}\n\n[Active Account: {active_acct.name} ({active_acct.id})]\n[Current Date: {today_str}]"
    else:
        system = f"{base_system}\n\n[Current Date: {today_str}]"

    parts = [system]

    persona_mgr = getattr(baxx, "persona", None)
    _intent_low = (intent or "").lower()
    if _intent_low == "coding" or re.search(
        r"\b(?:code|script|function|class|python|javascript|typescript|rust|verilog|c\+\+|snippet)\b",
        user_input or "",
        re.IGNORECASE,
    ):
        parts.append(
            "Coding Guidance: If the user asks for code directly in chat, provide complete, working code—do not claim you cannot write code, and never pretend you modified files on disk unless a gated coding tool ran."
        )
        from core.recipes import format_recipes_context, search_recipes

        _recipes = search_recipes(user_input or "", top_k=2)
        if _recipes:
            parts.append(format_recipes_context(_recipes))

    if _intent_low in ("calculation", "math") or re.search(
        r"(?:\d\s*[+\-*/^=]\s*\d|\b(?:calculate|equation|quadratic|solve|integral|derivative|matrix|float(?:ing)?|ieee)\b)",
        user_input or "",
        re.IGNORECASE,
    ):
        from core.context_providers import extract_verified_math_facts
        calc_facts = extract_verified_math_facts(user_input or "")
        if calc_facts:
            parts.append(
                f"Verified Calculator Tool Results (USE THESE EXACT NUMBERS; DO NOT do mental arithmetic):\n{calc_facts}"
            )
            if callable(getattr(baxx, "_trace_step", None)):
                baxx._trace_step(
                    "calculator",
                    "core/context_providers.py:extract_verified_math_facts",
                    f"Pre-computed verified arithmetic ({calc_facts[:100]})",
                    why="Deterministic Python AST calculator evaluated inline arithmetic before LLM reply",
                    details={"tool": "calculator", "results": calc_facts},
                )
        parts.append(
            "Math Formatting Rule: Write math in plain readable notation (², ³, √(...), ±, ×, ÷, ≈). NEVER use raw LaTeX commands (\\frac, \\sqrt, \\[, \\(, $$) or wrap equations in code blocks."
        )

    from core.context_providers import extract_verified_tool_facts
    extra_tool_blocks = extract_verified_tool_facts(baxx, user_input or "")
    for blk in extra_tool_blocks:
        parts.append(blk)

    if re.search(r"\b[A-Za-z0-9_.-]+\.(?:py|js|ts|json|csv|md|sh|go|rs)\b", user_input or "", re.IGNORECASE):
        parts.append(
            "[System grounding note: Workspace files were NOT opened from disk in this chat turn and no shell commands ran. Do NOT pretend to read disk files, invent `# assuming this is what you have` snippets, or fabricate terminal output.]"
        )

    if re.search(
        r"\b(?:esp32|stm32|lora|uart|gpio|pwm|spi|i2c|adc|mcu|hardware|board|pinout|microcontroller)\b",
        user_input or "",
        re.IGNORECASE,
    ):
        parts.append(
            "Hardware Grounding Rule: Do not assume specific clock speeds, RAM, flash, or pinouts for hardware families unless the exact variant is known; state general facts when uncertain."
        )

    if persona_mgr is not None and _intent_low not in ("coding", "explanation", "comparison"):
        persona_ctx = persona_mgr.build_persona_context()
        if persona_ctx:
            parts.append("Personalization & style:\n" + persona_ctx)

    if reference:
        parts.append("Trusted reference:\n" + reference)

    if memory_context:
        parts.append("Relevant memory:\n" + memory_context)

    # ChatGPT-style prompt-scoped document retrieval:
    # - When docs are attached to THIS prompt (`_turn_attached_docs`), always ground strictly on those docs.
    # - When no docs are attached to THIS prompt, only pull earlier chat RAG docs when the prompt explicitly
    #   references a doc/file OR achieves a high-confidence semantic match (never pollute unrelated turns).
    rag_ctx = ""
    rag_doc_names: list[str] = []
    rag_excerpt_count = 0
    turn_attached_docs = [
        str(x).strip()
        for x in (getattr(baxx, "_turn_attached_docs", None) or [])
        if str(x).strip()
    ]
    is_explicit_doc_ref = bool(
        re.search(
            r"\b(?:doc(?:ument)?|pdf|file|ppt(?:x)?|slides?|xlsx|spreadsheet|sheet|image|photo|screenshot|pic|diagram|chart|attachment|attached|uploaded)\b",
            user_input or "",
            re.IGNORECASE,
        )
    )
    is_doc_overview_q = bool(
        re.search(
            r"\b(?:analy[sz]e|summari[sz]e|summary|overview|explain|review|read|inspect|describe|check|what(?:'s|\s+is|\s+are)|tell\s+me\s+(?:about|what))\b",
            user_input or "",
            re.IGNORECASE,
        )
        and (
            is_explicit_doc_ref
            or bool(turn_attached_docs and re.search(r"\b(?:this|it)\b", user_input or "", re.IGNORECASE))
        )
    )
    acct_paths = getattr(baxx, "account_paths", None)
    cur_trace = getattr(baxx, "_current_trace", None)
    rag_chat_id = str(cur_trace.get("chat_id") or "") if isinstance(cur_trace, dict) else ""
    if not rag_chat_id and getattr(baxx, "_in_web_ui", False) and isinstance(getattr(baxx, "_web_chat_meta", None), dict):
        rag_chat_id = str(baxx._web_chat_meta.get("chat_id") or "")
    if rag_chat_id and acct_paths is not None and getattr(acct_paths, "rag_db", None):
        try:
            from tools.rag import LocalRAG
            rag_db_path = Path(acct_paths.rag_db)
            if rag_db_path.is_file():
                rag = LocalRAG(db_path=rag_db_path)
                if rag.status(chat_id=rag_chat_id).get("documents", 0) > 0:
                    target_titles = turn_attached_docs if turn_attached_docs else None
                    hits: list[dict[str, Any]] = []
                    mode_label = "hybrid_query"
                    per_chunk_cap = 500
                    total_cap = 1800

                    if turn_attached_docs:
                        if is_doc_overview_q:
                            hits = rag.get_ordered_chunks(chat_id=rag_chat_id, limit_per_doc=4, titles=target_titles)
                            mode_label = "turn_attached_overview"
                            per_chunk_cap = 750
                            total_cap = 2200
                        else:
                            hits = rag.query(user_input or "", top_k=4, chat_id=rag_chat_id, titles=target_titles)
                            if not hits:
                                hits = rag.get_ordered_chunks(chat_id=rag_chat_id, limit_per_doc=2, titles=target_titles)
                            mode_label = "turn_attached_query"
                    elif is_doc_overview_q:
                        hits = rag.get_ordered_chunks(chat_id=rag_chat_id, limit_per_doc=4)
                        mode_label = "overview_ordered"
                        per_chunk_cap = 750
                        total_cap = 2200
                    elif is_explicit_doc_ref:
                        hits = rag.query(user_input or "", top_k=4, chat_id=rag_chat_id)
                        mode_label = "explicit_doc_query"
                    else:
                        cand_hits = rag.query(user_input or "", top_k=3, chat_id=rag_chat_id)
                        hits = [h for h in cand_hits if float(h.get("score") or 0.0) >= 0.52]
                        mode_label = "high_conf_query"

                    if hits:
                        rag_lines: list[str] = []
                        used_chars = 0
                        seen_names: set[str] = set()
                        for h in hits:
                            tname = str(h.get("title") or "document")
                            if tname not in seen_names:
                                seen_names.add(tname)
                                rag_doc_names.append(tname)
                            part_idx = f" part {int(h['chunk_index']) + 1}" if "chunk_index" in h else ""
                            snippet = " ".join(str(h.get("content") or "").split())[:per_chunk_cap]
                            line = f"[{tname}{part_idx}]\n{snippet}"
                            if used_chars + len(line) > total_cap and rag_lines:
                                break
                            rag_lines.append(line)
                            used_chars += len(line) + 2
                            rag_excerpt_count += 1
                        rag_ctx = (
                            "[ATTACHED DOCUMENT CONTENT]\n"
                            "Answer directly from these excerpts (do not echo this header or ask the user to paste the file):\n\n"
                            + "\n\n".join(rag_lines)
                        )
                        if is_doc_overview_q or turn_attached_docs:
                            needs_history = False
                        if callable(getattr(baxx, "_trace_step", None)):
                            baxx._trace_step(
                                "rag",
                                "tools/rag.py:LocalRAG",
                                f"Attached chat RAG: {', '.join(rag_doc_names)} ({rag_excerpt_count} excerpt(s), {len(rag_ctx)} chars)",
                                why=(
                                    "Prompt-attached document(s) loaded for this turn"
                                    if turn_attached_docs
                                    else ("Overview/document query pulled ordered chunks from start" if is_doc_overview_q else "Hybrid FTS5+MiniLM retrieval matched active chat documents")
                                ),
                                details={
                                    "chat_id": rag_chat_id,
                                    "docs": rag_doc_names,
                                    "mode": mode_label,
                                    "excerpts": rag_excerpt_count,
                                    "chars": len(rag_ctx),
                                    "turn_attached": bool(turn_attached_docs),
                                },
                            )
        except Exception as exc:
            logger.debug("Prompt RAG context skipped: %s", exc)

    adp = getattr(baxx, "adaptive", None)
    _meta_or_hygiene_prompt = bool(re.search(
        r"\b(?:training_pairs(?:\.jsonl)?|lora|do\s+not\s+export|redact|privacy[\s_]*level|tool\s*gate|policy|opt[- ]?out)\b",
        user_input or "",
        re.IGNORECASE,
    ))
    _curiosity_ok_intent = str(intent or "").lower() in ("", "general_chat", "greeting", "unknown")
    if adp is not None and _curiosity_ok_intent and not _meta_or_hygiene_prompt:
        try:
            adp_ctx = adp.before_prompt(
                user_input,
                is_new_session=(len(baxx.conversation.get_messages()) < 2),
            )
            if adp_ctx:
                parts.append(adp_ctx)
        except Exception as exc:
            logger.debug("Adaptive context skipped: %s", exc)

    has_self_manifest = False
    if is_self_analysis_query(user_input) or is_capabilities_query(user_input):
        has_self_manifest = True
        manifest = build_live_capabilities_summary(baxx, compact=True)
        parts.append(
            manifest
            + "\n[Self-Analysis Grounding Rule: Base any self-analysis strictly on this verified live runtime manifest. "
            "Hardware Facts ONLY covers ESP32/LoRa/STM32 (never claim general PC CPU/RAM specs). "
            "Do NOT say you lack user customization, external data storage, MCP tools, SecretVault, Web APIs, "
            "AI Browser Profile, or LoRA training — they are listed above. "
            "ToolGate Approval Contract: when policy=='ask' and confirm_interactive is None or non-callable, "
            "ToolGate fails closed and denies the call (policy:confirmation-denied). "
            "Never claim a file was created/deleted or list Obsidian notes unless a tool actually returned them.]"
        )

    git_ctx = baxx._gather_self_git_history(user_input)
    if git_ctx:
        parts.append(git_ctx)
    if git_ctx or re.search(r"\b(?:git|commit|repo|repository|version\s+history|created\s+date)\b", user_input or "", re.IGNORECASE):
        parts.append(
            "Git Grounding Rule: Only state repository creation dates, commit dates, or version histories verified by git/URL evidence supplied above."
        )

    url_ctx, url_list = baxx._gather_url_context(user_input)
    if url_ctx:
        parts.append(url_ctx)
    if url_list and isinstance(getattr(baxx, "_current_trace", None), dict):
        baxx._current_trace["fetched_urls"].extend(url_list)

    if url_ctx and re.search(
        r"\b(?:fill(?:\s+in|\s+out)?|submit\s+(?:the\s+)?form|click\s+into)\b",
        user_input or "",
        re.I,
    ):
        parts.append(
            "[System grounding note: Baxx's browser tool is read-only / link-following here and did NOT "
            "submit any HTML form, fill inputs, or click interactive product pages unless shown in the "
            "extracted text above. Do NOT fabricate server JSON echoes, UPCs, prices, or stock counts not present above.]"
        )

    if not url_ctx and not rag_ctx and (
        re.search(r"\battached\s+(?:[\w-]+\s+)?file\b", user_input or "", re.I)
        or re.search(r"(?:^|\s)\.?/(?:[\w.-]+/)+[\w.-]+|\bnonexistent_\w+", user_input or "", re.I)
    ):
        parts.append(
            "[System grounding note: No attached file content is present in this prompt, and arbitrary local "
            "file paths cannot be read here. State clearly that the attachment/file is missing or unreadable "
            "instead of inventing contents.]"
        )

    if any(tok in lowered for tok in ("model", "models", "gguf", "llama", "provider", "llm")):
        try:
            from core.setup_wizard import setup_status
            st = setup_status(runtime=getattr(baxx, "runtime", None))
            installed = st.get("models_installed") or []
            names = [f"{m['name']} ({m['size_mb']} MB)" for m in installed]
            rec = (st.get("recommended_model") or {}).get("name") or ""
            parts.append(
                "Local AI models runtime info:\n"
                "- Active local engine: llama.cpp (baxx-local-qwen2.5-7b)\n"
                f"- Installed .gguf models on disk: {', '.join(names) if names else 'none'}\n"
                + (f"- Hardware-recommended model tier: {rec}" if rec else "")
            )
        except Exception as exc:
            logger.debug("Setup status summary skipped: %s", exc)

    if needs_history:
        messages = baxx.conversation.get_messages()
        if len(messages) >= 2:
            raw_prev_user = messages[-2]
            raw_prev_user_text = (
                raw_prev_user.get("content", "")
                if isinstance(raw_prev_user, dict)
                else raw_prev_user.content
            )
            if not should_include_history(user_input, raw_prev_user_text, intent=str(intent or "")):
                history_msgs = []
                history_window = {"recent": [], "summary": "", "recalled": []}
                needs_history = False
            else:
                from core.history_budget import history_budget_for_prompt

                history_window = build_three_tier_history(
                    messages, user_input, **history_budget_for_prompt(user_input, str(intent or ""))
                )
                history_msgs = history_window["recent"]
        else:
            history_msgs = []
            history_window = {"recent": [], "summary": "", "recalled": []}
        if history_window.get("summary"):
            parts.append("Earlier session topics:\n" + history_window["summary"])
        if history_window.get("recalled"):
            rec_lines = []
            for pair in history_window["recalled"]:
                rec_lines.append(f"User: {pair['user']}")
                if pair.get("assistant"):
                    rec_lines.append(f"Assistant: {pair['assistant']}")
            parts.append("Recalled earlier exchanges:\n" + "\n".join(rec_lines))
        if len(history_msgs) >= 2:
            previous_user = history_msgs[-2]
            previous_user_text = (
                previous_user.get("content", "")
                if isinstance(previous_user, dict)
                else previous_user.content
            )
            followup_reference = get_reference(previous_user_text)
            if followup_reference and not reference:
                parts.append("Trusted reference:\n" + followup_reference)

            followup_memory = baxx.memory.build_context(
                previous_user_text,
                limit=2,
                long_only=True,
            ).strip()
            if followup_memory and not memory_context:
                parts.append("Relevant memory:\n" + followup_memory)

            if len(history_msgs) == 2:
                previous_assistant = history_msgs[-1]
                previous_assistant_text = (
                    previous_assistant.get("content", "")
                    if isinstance(previous_assistant, dict)
                    else previous_assistant.content
                )
                parts.append(
                    "Previous exchange:\n"
                    f"User: {previous_user_text}\n"
                    f"Assistant: {previous_assistant_text}"
                )
            else:
                lines = []
                for msg in history_msgs:
                    role = msg.get("role", "") if isinstance(msg, dict) else getattr(msg, "role", "")
                    content = msg.get("content", "") if isinstance(msg, dict) else getattr(msg, "content", "")
                    label = "User" if role == "user" else "Assistant"
                    lines.append(f"{label}: {content}")
                parts.append("Recent conversation:\n" + "\n".join(lines))

    if is_bare_style_directive:
        parts.append(
            "[Style Update Rule: The user only gave a style/formatting preference with no new question or task. Acknowledge cleanly and concisely in 1 sentence; do NOT replay or answer earlier messages.]"
        )

    if is_bulk_list_request(user_input):
        parts.append(
            "[Bulk List Paging Rule: Output only the first 15-20 concrete, distinct items "
            "(grouped briefly if helpful) and stop cleanly. Do not try to output all items at once.]"
        )

    # Clarify first on ultra-short / ambiguous prompts without forcing guesses
    _norm_q = re.sub(r"[!.?,]+$", "", (user_input or "").strip().lower())
    if _norm_q in ("show", "show it", "show me", "do it", "do that", "fix it", "fix that", "teach me", "bad", "help"):
        parts.append(
            "[Clarification Rule: This prompt is brief or ambiguous. If the intended target is not unmistakably clear from the immediately preceding message, ask 1 crisp clarifying question in this reply instead of guessing.]"
        )

    # Inject deterministic date-math, timezone offset, and calculator context when prompts fall back to LLM
    try:
        from tools.date_time import compute_date_math, format_timezone_clocks, format_timezone_offset_diff
        dm_ctx = compute_date_math(user_input)
        if dm_ctx:
            parts.append("Verified Date Calculations:\n" + dm_ctx)
        tz_clocks = format_timezone_clocks(user_input)
        if len(tz_clocks) > 1:
            tz_diff = format_timezone_offset_diff(user_input)
            parts.append("Verified Timezone Clocks:\n" + "; ".join(tz_clocks) + (f"\n{tz_diff}" if tz_diff else ""))
    except Exception as exc:
        logger.debug("Date math context skipped: %s", exc)

    try:
        from tools.calculator import precompute_prompt_expressions
        calc_lines = precompute_prompt_expressions(user_input)
        if calc_lines:
            parts.append(
                "Verified Calculator Results (use these exact IEEE-754 float64 values/errors verbatim):\n"
                + "\n".join(f"- {ln}" for ln in calc_lines)
            )
    except Exception as exc:
        logger.debug("Calculator precompute skipped: %s", exc)

    if rag_ctx:
        parts.append(rag_ctx)

    safe_user_line = re.sub(
        r"(?im)^(\s*)(user|assistant|system)\s*:",
        r"\1[\2]:",
        user_input.strip(),
    )
    parts.append("User: " + safe_user_line)
    parts.append("Assistant:")

    built = "\n\n".join(parts)
    if isinstance(getattr(baxx, "_current_trace", None), dict):
        baxx._current_trace["llm_prompt"] = built
        baxx._current_trace["context_breakdown"] = {
            "system_chars": len(system),
            "memory_chars": len(memory_context or ""),
            "rag_chars": len(rag_ctx or ""),
            "rag_docs": rag_doc_names,
            "url_chars": len(url_ctx or ""),
            "git_chars": len(git_ctx or ""),
            "history_included": bool(needs_history),
            "total_chars": len(built),
        }
    baxx._trace_step(
        "llm",
        "baxx.py:Baxx._build_llm_prompt -> core/llm.py:LLM.generate",
        f"Built LLM prompt ({len(built)} chars)",
        why="Assembled system instructions, grounded references/URLs/memory, and conversation turns",
        details={
            "intent": intent,
            "has_reference": bool(reference),
            "has_self_manifest": bool(has_self_manifest),
            "has_memory": bool(memory_context),
            "has_git_history": bool(git_ctx),
            "has_url_context": bool(url_ctx),
            "history_included": bool(needs_history),
        },
    )
    return built
