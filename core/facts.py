"""Small trusted factual references and live capability manifest."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


FACTS = {
    "esp32": (
        "ESP32 is a family of microcontrollers from Espressif Systems. "
        "Many ESP32 variants provide Wi-Fi and Bluetooth connectivity. "
        "CPU architecture and exact peripherals depend on the specific ESP32 variant."
    ),

    "lora": (
        "LoRa is a long-range, low-power wireless communication technology. "
        "LoRa modules use LoRa radios for communication; LoRa itself is not a microcontroller."
    ),

    "stm32": (
        "STM32 is a family of 32-bit microcontrollers from STMicroelectronics. "
        "Many STM32 variants provide ARM Cortex-M cores with various peripherals. "
        "CPU architecture and exact peripherals depend on the specific STM32 variant."
    ),
}


BAXX_CAPABILITIES_INFO = (
    "Baxx v5.0.0 — a local-first, privacy-focused Python AI assistant created by Neta Mohith Krishna "
    "(repository: https://github.com/NetaMohithKrishna/Baxx, branch: master, started 2026-07-13, MIT License).\n"
    "Built with Python 3.10+, llama.cpp (Qwen2.5-7B / 1.5B GGUF), SQLite FTS5 + MiniLM RAG, Playwright, SymPy, "
    "AES-256-GCM SecretVault, bwrap sandboxing, and a local Web Workbench (/ui & /inspector).\n\n"
    "I have the following built-in capabilities and tools:\n"
    "• Calculator & Math Solver: arithmetic fast-path plus symbolic SymPy algebra (/mcp math_solver)\n"
    "• Date & Time: current local time and calendar date\n"
    "• Persistent Memory & Persona: remember/recall/forget facts plus user tone/name/location preferences\n"
    "• Hardware Facts: trusted reference definitions for ESP32, LoRa, and STM32\n"
    "• Hybrid Local RAG: SQLite FTS5 BM25 + MiniLM vector search with PDF/DOCX/MD/code upload (/rag)\n"
    "• Obsidian Notes: per-account markdown notes & daily journal (/obsidian)\n"
    "• Live Web & Deep Research: multi-source search (SearXNG via BAXX_SEARXNG_URL / APIs / DDGS), trafilatura Markdown extraction, & Playwright Firefox/Chromium Comet-Lite Browser (/research, /browser)\n"
    "• Autonomous Coding Agent: multi-worker planning, code edits, tests, & guardrails (/agents)\n"
    "• MCP & Repo Installer: stdio/HTTP MCP servers & sandboxed GitHub/archive tool imports (/mcp, /integration)\n"
    "• Encrypted SecretVault & Web APIs: AES-256-GCM credential store & managed API connectors (/vault, /api)\n"
    "• Adaptive Learning & LoRA Training: episodic Context.md continuity, SKILL.md workflows, gated curiosity, feedback curation, Eval Gate, & --lora adapters (/curiosity, /skill, /eval, /train)\n"
    "• Web Workbench & Live Trace Inspector: multi-account 5-tab UI & real-time execution traces (/ui, /inspector)\n"
    "Use /tools to view registered capabilities, /status for live system state, and /help for commands."
)


def is_self_analysis_query(text: str) -> bool:
    """Return True when the user asks Baxx to evaluate, describe, or audit its own features/limits."""
    import re as _re

    lower = " ".join((text or "").lower().strip().split())
    if not lower:
        return False
    lower = _re.sub(r"\bu\b", "you", lower)
    lower = _re.sub(r"\bur\b", "your", lower)
    lower = _re.sub(r"\burself\b", "yourself", lower)
    # Do not hijack web search queries about Baxx online ("search the web about yourself")
    if _re.search(r"\b(?:search|google|look\s*up|lookup|browse|surf)\b.{0,30}\b(?:web|internet|online|yourself)\b", lower):
        return False
    patterns = (
        r"\b(?:self[- ]?analysis|analyze\s+yourself|analyse\s+yourself|describe\s+yourself|about\s+yourself)\b",
        r"^\s*what\s+is\s+baxx\b",
        r"\b(?:who|what)\s+(?:made|built|created|owns|developed|maintains)\s+(?:you|baxx|it)\b",
        r"\bhow\s+(?:were|was|are|is)\s+(?:you|baxx|it)\s+(?:made|built|created|designed|developed)\b",
        r"\b(?:which|what)\s+(?:git(?:hub)?(?:\s+repo(?:sitory)?)?|repo(?:sitory)?|source\s+code|license)\s+(?:do\s+you|does\s+(?:baxx|it)|is\s+(?:baxx|it))\b",
        r"\byour\s+(?:git(?:hub)?|repo(?:sitory)?|creator|author|developer|origin|history|background|license)\b",
        r"\byour\s+(?:current\s+|latest\s+)?(?:capabilities|features|tools|limitations|weaknesses|strengths|enhancements|upgrades|architecture|status)\b",
        r"\b(?:missing|lacking)\s+in\s+any\b",
        r"\bwhat\s+(?:can|could)\s+(?:you|baxx)\s+(?:improve|upgrade|add|not\s+do|do\s+right\s+now)\b",
        r"\bwhat\s+(?:features|tools|capabilities|integrations)\s+(?:do\s+you\s+have|are\s+(?:active|installed|enabled|built))\b",
        r"\b(?:is|are|does)\s+[a-z0-9_.-]+(?:\s+(?:is|are))?\s+(?:used|enabled|installed|included|built|supported)\s+(?:in|into|by)\s+(?:you|baxx)\b",
        r"\bare\s+you\s+(?:updated|up\s+to\s+date)\b",
        r"\b(?:privacy[\s_]+level|cloud\s+fallback|mcp\s+servers?|repo\s+provenance|head\s+commit|confirm_interactive|approval\s+gate|tool\s*gate|bwrap)\b",
    )
    return any(_re.search(pat, lower) for pat in patterns)


def _safe_count_dir_md(vault_dir: Any) -> int:
    from pathlib import Path

    if not vault_dir:
        return 0
    try:
        p = Path(vault_dir)
        if not p.is_dir():
            return 0
        return sum(
            1 for f in p.rglob("*.md")
            if not f.is_symlink() and "Credentials" not in f.relative_to(p).parts
        )
    except (OSError, ValueError, TypeError) as exc:
        logger.debug("Obsidian note count skipped: %s", exc)
        return 0


def build_live_capabilities_summary(baxx: Any = None, *, compact: bool = False) -> str:
    """Introspect live Baxx runtime state (tools, MCP, Web APIs, RAG, adaptive, models) cleanly."""
    if baxx is None:
        return BAXX_CAPABILITIES_INFO

    from core.config import APP_NAME, APP_VERSION

    acct = None
    try:
        am = getattr(baxx, "account_manager", None)
        acct = am.get_active() if am is not None else None
    except (AttributeError, OSError, ValueError, RuntimeError) as exc:
        logger.debug("Active account lookup skipped: %s", exc)
        acct = None
    acct_str = f"{acct.name} ({acct.id})" if acct is not None else "Account 1"

    # Compute + installed models + LoRA
    accel_str = "auto"
    model_names: list[str] = []
    active_lora = ""
    try:
        from core.compute import ComputeManager, ComputeRequest, TaskKind
        plan = ComputeManager().plan(ComputeRequest(kind=TaskKind.LLM, preferred_accelerator="auto"))
        accel_str = f"{plan.accelerator.value}" + (f" ({','.join(plan.device_ids)})" if plan.device_ids else "")
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        logger.debug("Compute plan summary skipped: %s", exc)
    try:
        from core.setup_wizard import setup_status
        st = setup_status(runtime=getattr(baxx, "runtime", None))
        model_names = [str(m.get("name") or "") for m in (st.get("models_installed") or []) if m.get("name")]
    except (ImportError, OSError, ValueError, KeyError, RuntimeError) as exc:
        logger.debug("Setup status summary skipped: %s", exc)
    try:
        lm = getattr(baxx, "lora_manager", None)
        if lm is not None:
            active_lora = lm.get_active_adapter() or ""
    except (AttributeError, OSError, ValueError, RuntimeError) as exc:
        logger.debug("LoRA adapter lookup skipped: %s", exc)

    # Integrated tools & policies
    permitted_tools: list[str] = []
    blocked_tools: list[str] = []
    try:
        pol = getattr(baxx, "permission_policy", None)
        mgmt = getattr(baxx, "management", None)
        recs = mgmt.integration.registry.all() if mgmt is not None else []
        for rec in recs:
            p = pol.resolve(rec.name) if pol is not None else "allow"
            (blocked_tools if p == "deny" else permitted_tools).append(f"{rec.name}({p})")
    except (AttributeError, OSError, ValueError, RuntimeError) as exc:
        logger.debug("Tool policy summary skipped: %s", exc)

    # MCP servers
    mcp_summary: list[str] = []
    try:
        mcp = getattr(baxx, "mcp_manager", None)
        if mcp is not None:
            for srv in mcp.list_servers():
                state = "connected" if mcp.is_connected(srv.name) else ("enabled" if srv.enabled else "disabled")
                mcp_summary.append(f"{srv.name}[{state}]")
    except (AttributeError, OSError, ValueError, RuntimeError) as exc:
        logger.debug("MCP summary skipped: %s", exc)

    # Web APIs & SecretVault & Browser
    api_names: list[str] = []
    try:
        wam = getattr(baxx, "web_api_manager", None)
        if wam is not None:
            api_names = [str(a.get("name") or "") for a in wam.list_apis() if a.get("enabled", True) and a.get("name")]
    except (AttributeError, OSError, ValueError, KeyError, RuntimeError) as exc:
        logger.debug("Web API summary skipped: %s", exc)

    vault_state = "unknown"
    try:
        sv = getattr(baxx, "secret_vault", None)
        if sv is not None:
            vst = sv.status()
            vault_state = "unlocked" if vst.get("unlocked") else ("locked" if vst.get("initialized") else "uninitialized")
    except (AttributeError, OSError, ValueError, KeyError, RuntimeError) as exc:
        logger.debug("Vault status summary skipped: %s", exc)

    # RAG + Obsidian
    rag_docs, rag_chunks = 0, 0
    try:
        ap = getattr(baxx, "account_paths", None)
        if ap is not None and ap.rag_db:
            from tools.rag import LocalRAG
            rst = LocalRAG(db_path=ap.rag_db).status()
            rag_docs = int(rst.get("documents", 0))
            rag_chunks = int(rst.get("chunks", 0))
    except (ImportError, AttributeError, OSError, ValueError, KeyError, RuntimeError) as exc:
        logger.debug("RAG status summary skipped: %s", exc)
    notes_count = _safe_count_dir_md(getattr(getattr(baxx, "account_paths", None), "vault_dir", None))

    # Adaptive + Training
    skills_count, pairs_count, curiosity_on = 0, 0, True
    try:
        adp = getattr(baxx, "adaptive", None)
        if adp is not None:
            astat = adp.status()
            skills_count = len(astat.get("skills") or [])
            pairs_count = int((astat.get("dataset") or {}).get("training_pairs") or 0)
            curiosity_on = bool((astat.get("curiosity") or {}).get("enabled", True))
    except (AttributeError, OSError, ValueError, KeyError, RuntimeError) as exc:
        logger.debug("Adaptive status summary skipped: %s", exc)

    lora_label = active_lora.rsplit("/", 1)[-1] if active_lora else "none"
    live_lines = [
        f"• Runtime: {APP_NAME} v{APP_VERSION} | Account: {acct_str} | Compute: {accel_str}",
        f"• Local Models: {', '.join(model_names) if model_names else 'none'} | Active LoRA: {lora_label}",
        f"• Active Tools ({len(permitted_tools)}): {', '.join(permitted_tools) if permitted_tools else 'defaults'}",
        f"• Blocked Tools ({len(blocked_tools)}): {', '.join(blocked_tools) if blocked_tools else 'none'}",
        f"• MCP Servers ({len(mcp_summary)}): {', '.join(mcp_summary) if mcp_summary else 'none'}",
        f"• Enabled Web APIs ({len(api_names)}): {', '.join(api_names) if api_names else 'none'}",
        f"• Knowledge: RAG {rag_docs} doc(s) / {rag_chunks} chunk(s) (FTS5+MiniLM + PDF/DOCX upload) | Obsidian notes: {notes_count}",
        f"• Security & Browser: SecretVault={vault_state} | Comet-Lite Playwright Firefox/Chromium (DOM-ref batching, local 1.5B/7B split, CAPTCHA & submit gates) | ToolGate + bwrap",
        f"• Adaptation: {skills_count} SKILL.md workflow(s) | {pairs_count} curated feedback pair(s) | Curiosity={'on' if curiosity_on else 'off'}",
    ]
    if compact:
        return (
            "[Live Baxx Self-Manifest — Verified Runtime State]\n"
            "• Identity & Repo: Baxx v5.0.0 by Neta Mohith Krishna | GitHub: https://github.com/NetaMohithKrishna/Baxx (branch: master, started 2026-07-13, MIT License)\n"
            "• Stack: Python 3.10+, llama.cpp (Qwen2.5 GGUF), SQLite FTS5 + MiniLM RAG, Playwright, SymPy, trafilatura, AES-256-GCM Vault, bwrap, local HTML/JS Web Workbench\n"
            + "\n".join(live_lines)
            + "\nCore Built-ins: Calculator, Date/Time, Persistent Memory, Persona, Hardware Facts (ESP32/LoRa/STM32 only), "
            "Autonomous Coding Agent, Web/Deep Research, Web UI (/ui) & Live Trace Inspector (/inspector), Offline Eval Gate & 1.5B QLoRA (--lora)."
        )
    return BAXX_CAPABILITIES_INFO + "\n\nLive System State:\n" + "\n".join(live_lines)


def is_capabilities_query(text: str) -> bool:
    """Return True when the user is asking about Baxx's tools, commands, or capabilities."""
    import re as _re

    lower = " ".join((text or "").lower().strip().split())
    if not lower:
        return False
    lower = _re.sub(r"\bu\b", "you", lower)
    lower = _re.sub(r"\bur\b", "your", lower)
    lower = _re.sub(r"\burself\b", "yourself", lower)

    direct_patterns = (
        r"^(?:what|which) tools (?:do you have|have you(?: got)?|do you|can i|can you use|can you|are associated with you|are integrated(?: right now)?|are active|are installed|do you support)\??$",
        r"^what (?:are )?tools (?:are )?(?:associated with|available to) you\??$",
        r"^what are your (?:tools|capabilities|plugins|integrations)\??$",
        r"^(?:list|show me|tell me) (?:your )?(?:tools|capabilities|plugins|integrations)\??$",
        r"^what (?:capabilities|plugins|integrations|commands) do you (?:have|support)\??$",
        r"^what (?:integrations|commands) do you support\??$",
        r"^what can (?:you|baxx) do\??$",
        r"^what are you (?:good at|capable of|best at|most confident in|designed for)\??$",
        r"^what can i ask you to build\??$",
        r"^how do i use your coding agent\??$",
        r"^what hardware do you know about\??$",
        r"^do you (?:have|use) (?:any )?(?:built-in tools|internet access|web search|(?:a )?(?:web )?browser|rag|an autonomous coding agent)\??$",
        r"^do you support multi-step tasks\??$",
        r"^(?:can you|are you able to|could you|would you be able to) (?:"
        r"create games|create a game|write code(?: for me)?|build apps|"
        r"make a desktop app|edit files(?: on my computer)?|run terminal commands|"
        r"browse(?: the web)?|search the (?:internet|web)|use (?:a |the )?browser(?: (?:for|to) (?:web )?search)?|"
        r"access (?:the )?(?:internet|web)|do math|calculate things|"
        r"remember things(?: for me)?|read my obsidian notes|search my documents|"
        r"use aider|run pytest|fix bugs(?: in my code)?|write python scripts|"
        r"generate html pages|help me with coding projects|do deep research|"
        r"access git|clone a repo|run python|tell the time|look up hardware facts|"
        r"help me debug c code|build a tool for me|write a script"
        r")\??$",
    )
    return any(_re.search(pat, lower) for pat in direct_patterns)


def is_live_status_query(text: str) -> bool:
    """Return True when the user asks for live Baxx runtime/health status in plain text."""
    import re as _re

    lower = " ".join((text or "").lower().strip().rstrip("?!.").split())
    return bool(
        _re.fullmatch(
            r"(?:(?:show|check|get|what(?:'s|\s+is))\s+(?:the\s+|your\s+)?)?(?:baxx\s+status|system\s+status|your\s+status|runtime\s+status)",
            lower,
        )
    )


def get_reference(text: str) -> str:
    lowered = text.lower()
    matches = []

    for keyword, fact in FACTS.items():
        if keyword in lowered:
            matches.append(fact)

    return "\n".join(matches)


def get_direct_answer(text: str):
    """Return a deterministic answer for curated hardware facts.

    Strips common query phrasings (what is / tell me about / define / explain)
    and articles (a / an) before looking up in FACTS. Falls back to explicit
    overrides for misspelled entries.
    """

    normalized = " ".join(
        text.lower().strip().rstrip("?!.").split()
    )

    if is_capabilities_query(text) or is_live_status_query(text):
        return BAXX_CAPABILITIES_INFO

    # Explicit overrides for misspellings / idiosyncratic phrasings
    explicit = {
        "what is lo-ra":
            "LoRa is a long-range, low-power wireless communication technology. "
            "LoRa radios are used for long-distance data communication.",
    }
    if normalized in explicit:
        return explicit[normalized]

    # Strip conversational prefixes
    stripped = normalized
    for prefix in (
        "tell me what is ", "do you know about ",
        "what is ", "what's ", "whats ",
        "tell me about ", "define ", "explain ",
        "specifications of ", "specifications for ",
        "specs of ", "specs for ", "info about ", "info on ",
    ):
        if stripped.startswith(prefix):
            stripped = stripped[len(prefix):].strip()
            break

    # Strip leading article
    if stripped.startswith("an "):
        stripped = stripped[3:]
    elif stripped.startswith("a "):
        stripped = stripped[2:]

    stripped = stripped.strip()

    # Strip suffix keywords
    for suffix in (
        " specifications", " specs", " specification",
        " features", " info", " information", " overview", " details",
    ):
        if stripped.endswith(suffix):
            stripped = stripped[:-len(suffix)].strip()
            break

    return FACTS.get(stripped)
