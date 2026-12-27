"""Gated curiosity queue & evidence-based preference-discovery engine (Khoj inspired)."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import re
import time
from pathlib import Path
from typing import Any

from core.integration.security import contains_secret_or_unsafe, redact_secrets

DEFAULT_COOLDOWN_TURNS = 8
MAX_QUEUE = 5
MAX_ANSWERED = 40
MAX_ITEM_AGE_TURNS = 20

_SKIP_ROUTES = frozenset({
    "calculator", "date_time", "time", "date", "command", "safety_guard",
    "greeting", "thanks", "memory_write", "memory_delete", "coding_agent",
    "captcha_challenge", "empty",
})

# Only behavioral/style topics are mirrored as concise deduplicated rules into persona.learned_preferences.
# Factual/context topics stay exclusively in memory (category="curiosity") as the single source of truth.
_PERSONA_STYLE_TOPICS = frozenset({
    "response_style",
    "detail_preference",
    "output_format",
    "web_research_style",
    "local_ai_tuning",
    "coding_default_workspace",
    "coding_retry_depth",
    "search_fallback_preference",
})

_DOMAIN_PROMPTS: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (
        ("esp32", "stm32", "lora", "uart", "gpio", "microcontroller", "firmware"),
        "embedded_hardware",
        "Curious—are you actively building an embedded/IoT hardware project right now, and which board is your main target?",
    ),
    (
        ("rag", "obsidian", "notes", "embeddings", "vault"),
        "knowledge_workflow",
        "By the way, what kinds of documents or notes do you search most often so I can organize your knowledge workflow better?",
    ),
    (
        ("lora", "qlora", "fine-tune", "finetune", "weights", "gguf", "llama.cpp"),
        "local_ai_tuning",
        "Quick question—when tuning local AI on your laptop, do you care more about faster replies or stricter coding/reasoning depth?",
    ),
    (
        ("playwright", "browser", "scrape", "crawl", "web api", "tavily", "brave"),
        "web_research_style",
        "Quick curiosity—when I research the web for you, do you usually prefer a tight summary or full sourced tables?",
    ),
    (
        ("python", "javascript", "typescript", "react", "api", "backend", "frontend", "project", "app", "repo", "bug"),
        "dev_stack",
        "Quick question—what primary tech stack or project are you focusing on this week so I can tailor code examples to it?",
    ),
    (
        ("study", "exam", "learn", "course", "college", "assignment", "paper", "thesis"),
        "learning_goals",
        "By the way, are you studying or preparing for anything specific right now where step-by-step breakdowns would help more?",
    ),
    (
        ("tone", "stiff", "verbose", "long", "short", "format", "bullet", "concise", "explain"),
        "response_style",
        "Just checking—do you prefer crisp bullet takeaways, casual conversation, or deeper walkthroughs when I explain something?",
    ),
)

_FALLBACK_TOPICS: tuple[tuple[str, str], ...] = (
    (
        "active_goals",
        "By the way, what main project or goal are you working on these days so I can keep my suggestions relevant?",
    ),
    (
        "detail_preference",
        "Quick preference check—when we chat, do you usually want quick direct answers or deeper step-by-step context?",
    ),
    (
        "workflow_habits",
        "Random curiosity—which tasks on your computer eat up the most time that you wish an assistant could automate for you?",
    ),
    (
        "output_format",
        "Out of curiosity, when you're skimming answers or code, do you prefer compact bullet summaries, tables, or inline explanations?",
    ),
    (
        "off_topic_interests",
        "Side curiosity (feel free to skip)—outside of coding or work, what topics or hobbies do you enjoy exploring most?",
    ),
)

_TOPIC_KNOWN_PATTERNS: dict[str, tuple[str, ...]] = {
    "dev_stack": (
        r"\bpreferred\s+(?:programming\s+)?language\b",
        r"\bprimary\s+(?:backend\s+)?language\b",
        r"\bfocus\s+areas?\s*:",
        r"\btech\s+stack\b",
        r"\[dev_stack\]",
    ),
    "embedded_hardware": (
        r"\[embedded_hardware\]",
        r"\b(?:my|target|active)\s+(?:board|mcu|microcontroller)\b",
    ),
    "knowledge_workflow": (
        r"\[knowledge_workflow\]",
    ),
    "local_ai_tuning": (
        r"\[local_ai_tuning\]",
    ),
    "web_research_style": (
        r"\[web_research_style\]",
    ),
    "learning_goals": (
        r"\[learning_goals\]",
    ),
    "active_goals": (
        r"\[active_goals\]",
        r"\bactive_goals\s*:",
        r"\bactive\s+(?:project|repository|repo)\b",
    ),
    "response_style": (
        r"\[response_style\]",
        r"\bresponse_style\s*:",
    ),
    "detail_preference": (
        r"\[detail_preference\]",
    ),
    "output_format": (
        r"\[output_format\]",
    ),
    "workflow_habits": (
        r"\[workflow_habits\]",
    ),
    "off_topic_interests": (
        r"\[off_topic_interests\]",
    ),
    "coding_default_workspace": (
        r"\[coding_default_workspace\]",
    ),
    "coding_retry_depth": (
        r"\[coding_retry_depth\]",
    ),
    "search_fallback_preference": (
        r"\[search_fallback_preference\]",
    ),
}

_UNLIKELY_ANSWER_RE = re.compile(
    r"^(?:what|how|why|when|where|who|which|do|did|does|is|are|can|could|would|should|will|"
    r"have|has|show|tell|find|search|use|look|create|update|inspect|build|calculate|ignore|"
    r"run|pull|check|list|forget|remember|conduct|explain|summarize|write|open|browse)\b",
    re.IGNORECASE,
)

_EMOJI_PREF_RE = re.compile(r"\b(?:emoji|emojis|emote|emotes)\b", re.IGNORECASE)
_ASCII_PREF_RE = re.compile(r"\b(?:ascii\s+art|figlet)\b", re.IGNORECASE)


def _flatten_memory_text(memory: Any) -> str:
    if memory is None or not hasattr(memory, "current"):
        return ""
    try:
        cur = memory.current() or {}
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        return ""
    parts: list[str] = []
    for bucket in ("long", "short"):
        for item in cur.get(bucket) or []:
            if isinstance(item, dict):
                txt = item.get("text") or item.get("content") or item.get("value") or ""
                key = item.get("key") or ""
                if key or txt:
                    parts.append(f"{key}: {txt}" if key else str(txt))
            elif item:
                parts.append(str(item))
    return "\n".join(parts)


def _flatten_persona_prefs(persona: Any) -> list[str]:
    state = getattr(persona, "state", None)
    if state is None:
        return []
    prefs = getattr(state, "learned_preferences", None) or []
    return [str(p) for p in prefs if p]


def _normalize_topic(topic: str) -> str:
    return re.sub(r"[^a-z0-9_.-]+", "_", (topic or "").strip().lower()).strip("_")[:48]


def _is_redundant_with_persona_flags(topic: str, summary: str, persona: Any) -> bool:
    """Avoid duplicating structured persona.json flags inside learned_preferences."""
    state = getattr(persona, "state", None)
    if state is None:
        return False
    low = (summary or "").lower()
    if _EMOJI_PREF_RE.search(low) and hasattr(state, "use_emojis"):
        if ("no " in low or "avoid" in low or "without" in low or "don't" in low) and not state.use_emojis:
            return True
        if ("use " in low or "love" in low or "with " in low) and state.use_emojis:
            return True
    if _ASCII_PREF_RE.search(low) and hasattr(state, "use_ascii_art"):
        if ("no " in low or "avoid" in low or "without" in low) and not state.use_ascii_art:
            return True
    tone = str(getattr(state, "tone", "") or "").lower()
    if topic == "response_style" and tone and tone != "balanced":
        if low.strip(" .!") in (tone, f"be {tone}", f"{tone} replies"):
            return True
    return False


def _detect_friction_prompt(
    user_input: str,
    reply: str,
    *,
    route: str = "",
    intent: str = "",
) -> tuple[str, str, str] | None:
    """Detect real friction points (needs_user, search fallback, workspace ambiguity)."""
    r_low = (route or "").lower()
    i_low = (intent or "").lower()
    out_low = (reply or "").lower()
    in_low = (user_input or "").lower()

    if r_low == "search_needs_input" or "couldn't complete that search" in out_low or "hybrid pipeline offline" in out_low:
        return (
            "search_fallback_preference",
            "When live search fails, should I try the browser automatically, ask for a URL, or skip web search?",
            "Triggered by search/API fallback on the previous turn",
        )

    is_coding_friction = (
        (r_low == "coding_agent" or i_low == "coding_task")
        and any(tok in out_low for tok in ("needs_user", "result: failed", "which workspace", "multiple files match"))
    )
    if is_coding_friction:
        if any(w in out_low or w in in_low for w in ("workspace", "agent-sandbox", "workspace/aider", "which directory")):
            return (
                "coding_default_workspace",
                "Should future coding runs default to agent-sandbox or workspace/aider when no folder is specified?",
                "Triggered by coding_agent workspace friction / needs_user",
            )
        return (
            "coding_retry_depth",
            "When a coding step hits failing tests, should I stop and ask right away or try more auto-fixes first?",
            "Triggered by coding_agent stopping with needs_user",
        )

    return None

