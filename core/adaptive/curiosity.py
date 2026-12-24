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


class CuriosityEngine:
    """Tracks non-intrusive, evidence-based curiosity questions with TTL, stats, and mute controls."""

    def __init__(self, path: str | Path, *, cooldown_turns: int = DEFAULT_COOLDOWN_TURNS) -> None:
        self.path = Path(path)
        self.cooldown_turns = max(1, int(cooldown_turns))
        self.enabled: bool = True
        self.turns_since_last: int = self.cooldown_turns  # ready after natural threshold
        self.total_turns: int = 0
        self.awaiting_answer: bool = False
        self.pending_question: dict[str, Any] | None = None
        self.queue: list[dict[str, Any]] = []
        self.answered: list[dict[str, Any]] = []
        self.topic_stats: dict[str, dict[str, int]] = {}
        self.muted_topics: list[str] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        self.enabled = bool(raw.get("enabled", True))
        self.cooldown_turns = max(1, int(raw.get("cooldown_turns", self.cooldown_turns)))
        self.turns_since_last = int(raw.get("turns_since_last", 0))
        self.total_turns = int(raw.get("total_turns", 0))
        self.awaiting_answer = bool(raw.get("awaiting_answer", False))
        pq = raw.get("pending_question")
        self.pending_question = pq if isinstance(pq, dict) else None
        self.queue = [q for q in (raw.get("queue") or []) if isinstance(q, dict)][:MAX_QUEUE]
        self.answered = [a for a in (raw.get("answered") or []) if isinstance(a, dict)][:MAX_ANSWERED]
        raw_stats = raw.get("topic_stats")
        if isinstance(raw_stats, dict):
            cleaned_stats: dict[str, dict[str, int]] = {}
            for k, v in raw_stats.items():
                if isinstance(v, dict):
                    cleaned_stats[_normalize_topic(str(k))] = {
                        "asked": int(v.get("asked", 0) or 0),
                        "answered": int(v.get("answered", 0) or 0),
                        "skipped": int(v.get("skipped", 0) or 0),
                        "dismissed": int(v.get("dismissed", 0) or 0),
                    }
            self.topic_stats = {k: v for k, v in cleaned_stats.items() if k}
        raw_muted = raw.get("muted_topics")
        if isinstance(raw_muted, list):
            self.muted_topics = [_normalize_topic(str(t)) for t in raw_muted if _normalize_topic(str(t))][:40]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        payload = {
            "enabled": self.enabled,
            "cooldown_turns": self.cooldown_turns,
            "turns_since_last": self.turns_since_last,
            "total_turns": self.total_turns,
            "awaiting_answer": self.awaiting_answer,
            "pending_question": self.pending_question,
            "queue": self.queue[-MAX_QUEUE:],
            "answered": self.answered[-MAX_ANSWERED:],
            "topic_stats": self.topic_stats,
            "muted_topics": sorted(set(self.muted_topics))[-40:],
        }
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    def _record_topic_stat(self, topic: str, field: str) -> None:
        t_clean = _normalize_topic(topic)
        if not t_clean or field not in ("asked", "answered", "skipped", "dismissed"):
            return
        row = self.topic_stats.setdefault(t_clean, {"asked": 0, "answered": 0, "skipped": 0, "dismissed": 0})
        row[field] = int(row.get(field, 0) or 0) + 1

    def _prune_queue(self, *, chat_id: str = "") -> bool:
        """Drop muted, stale (> MAX_ITEM_AGE_TURNS), or prior-chat queued items."""
        cur_chat = str(chat_id or "").strip()
        kept: list[dict[str, Any]] = []
        changed = False
        muted = set(self.muted_topics)
        for item in self.queue:
            topic = _normalize_topic(str(item.get("topic") or ""))
            if not topic or topic in muted:
                changed = True
                continue
            created_turn = item.get("created_turn")
            if isinstance(created_turn, (int, float)) and (self.total_turns - int(created_turn)) > MAX_ITEM_AGE_TURNS:
                changed = True
                continue
            item_chat = str(item.get("chat_id") or "").strip()
            if cur_chat and item_chat and item_chat != cur_chat:
                changed = True
                continue
            kept.append(item)

        if len(kept) > MAX_QUEUE:
            # Prefer keeping friction-triggered items when trimming queue.
            friction = [it for it in kept if it.get("source") == "friction"]
            other = [it for it in kept if it.get("source") != "friction"]
            kept = (friction + other)[:MAX_QUEUE]
            changed = True

        if changed:
            self.queue = kept
        return changed

    def _topic_already_known(self, topic: str, *, persona: Any = None, memory: Any = None) -> bool:
        t_clean = _normalize_topic(topic)
        if not t_clean:
            return True
        if t_clean in self.muted_topics:
            return True
        if any(a.get("topic") == t_clean for a in self.answered):
            return True

        mem_text = _flatten_memory_text(memory).lower()
        prefs_text = "\n".join(_flatten_persona_prefs(persona)).lower()
        combined = f"{mem_text}\n{prefs_text}"

        if f"[{t_clean}]" in mem_text:
            return True

        for pat in _TOPIC_KNOWN_PATTERNS.get(t_clean, ()):
            if re.search(pat, combined, flags=re.IGNORECASE):
                return True

        if persona is not None and getattr(persona, "state", None) is not None:
            tone = str(getattr(persona.state, "tone", "") or "").lower()
            if t_clean in ("response_style", "detail_preference") and tone and tone != "balanced":
                return True

        return False

    def _store_preference(
        self,
        topic: str,
        summary: str,
        *,
        persona: Any = None,
        memory: Any = None,
    ) -> None:
        """Store structured preference once in memory; mirror only deduplicated style rules to persona."""
        t_clean = _normalize_topic(topic) or "curiosity"
        if memory is not None and hasattr(memory, "remember"):
            try:
                if hasattr(memory, "forget"):
                    memory.forget(f"[{t_clean}]")
                memory.remember(f"[{t_clean}] {summary}", category="curiosity")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/adaptive/curiosity.py: %s", exc)

        if (
            t_clean in _PERSONA_STYLE_TOPICS
            and persona is not None
            and hasattr(persona, "add_learned_preference")
            and not _is_redundant_with_persona_flags(t_clean, summary, persona)
        ):
            try:
                state = getattr(persona, "state", None)
                prefix = f"{t_clean}:"
                if state is not None and isinstance(getattr(state, "learned_preferences", None), list):
                    state.learned_preferences = [
                        p for p in state.learned_preferences
                        if not str(p).lower().startswith(prefix)
                    ]
                persona.add_learned_preference(f"{t_clean}: {summary[:100]}")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/adaptive/curiosity.py: %s", exc)

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        self.enabled = bool(enabled)
        if not self.enabled:
            self.awaiting_answer = False
            self.pending_question = None
        self._save()
        return self.status()

    def clear(self) -> dict[str, Any]:
        self.queue = []
        self.awaiting_answer = False
        self.pending_question = None
        self.turns_since_last = 0
        self._save()
        return self.status()

    def mute_topic(self, topic: str) -> dict[str, Any]:
        t_clean = _normalize_topic(topic)
        if not t_clean:
            return self.status()
        if t_clean not in self.muted_topics:
            self.muted_topics.append(t_clean)
        self.queue = [q for q in self.queue if _normalize_topic(str(q.get("topic") or "")) != t_clean]
        if self.pending_question and _normalize_topic(str(self.pending_question.get("topic") or "")) == t_clean:
            self.pending_question = None
            self.awaiting_answer = False
        self._record_topic_stat(t_clean, "dismissed")
        self._save()
        return self.status()

    def unmute_topic(self, topic: str) -> dict[str, Any]:
        t_clean = _normalize_topic(topic)
        if t_clean:
            self.muted_topics = [t for t in self.muted_topics if t != t_clean]
            self._save()
        return self.status()

    def enqueue(
        self,
        topic: str,
        question: str,
        *,
        reason: str = "",
        source: str = "domain",
        chat_id: str = "",
        persona: Any = None,
        memory: Any = None,
        force: bool = False,
    ) -> bool:
        t_clean = _normalize_topic(topic)
        q_clean = redact_secrets(" ".join((question or "").split()))[:220]
        if not t_clean or not q_clean:
            return False
        if not force and self._topic_already_known(t_clean, persona=persona, memory=memory):
            return False
        if t_clean in self.muted_topics:
            return False
        if any(_normalize_topic(str(q.get("topic") or "")) == t_clean for q in self.queue):
            return False
        if self.pending_question and _normalize_topic(str(self.pending_question.get("topic") or "")) == t_clean:
            return False

        self._prune_queue(chat_id=chat_id)
        item = {
            "topic": t_clean,
            "question": q_clean,
            "reason": redact_secrets(reason)[:160],
            "source": str(source or "domain")[:24],
            "chat_id": str(chat_id or "").strip(),
            "created_turn": self.total_turns,
            "created_at": time.time(),
        }
        if source == "friction":
            # Friction-triggered questions take priority over generic background questions.
            self.queue.insert(0, item)
        else:
            if len(self.queue) >= MAX_QUEUE:
                return False
            self.queue.append(item)
        if len(self.queue) > MAX_QUEUE:
            self.queue = self.queue[:MAX_QUEUE]
        self._save()
        return True

    def observe_turn(
        self,
        user_input: str,
        *,
        route: str = "",
        intent: str = "",
        reply: str = "",
        chat_id: str = "",
        persona: Any = None,
        memory: Any = None,
        auto_capture: bool = True,
    ) -> list[str]:
        """Capture user answer (if CLI auto-capture is enabled), prune stale items, and queue new curiosity topics."""
        text = (user_input or "").strip()
        if not text or text.startswith("/"):
            return []
        self.total_turns += 1
        pruned = self._prune_queue(chat_id=chat_id)
        captured: list[str] = []

        # 1. Auto-capture ONLY when explicitly enabled (non-popup mode); UI/CLI popups use submit_dialog_answer.
        if auto_capture and self.awaiting_answer and self.pending_question is not None:
            pq = self.pending_question
            topic = _normalize_topic(str(pq.get("topic") or "preference")) or "preference"
            self.awaiting_answer = False
            self.pending_question = None
            is_short_dismiss = bool(re.fullmatch(r"(?:skip|no|nope|later|never mind|stop|ignore)[.!]?", text.lower()))
            looks_like_unrelated_tool = (
                route in _SKIP_ROUTES
                or "?" in text
                or bool(_UNLIKELY_ANSWER_RE.match(text))
            )
            if is_short_dismiss:
                self._record_topic_stat(topic, "skipped")
            elif not looks_like_unrelated_tool:
                bad, _ = contains_secret_or_unsafe(text)
                if not bad and len(text.split()) >= 2:
                    summary = redact_secrets(" ".join(text.split()))[:200]
                    self.answered = [a for a in self.answered if a.get("topic") != topic]
                    self.answered.append({
                        "topic": topic,
                        "question": pq.get("question", ""),
                        "answer": summary,
                        "answered_at": time.time(),
                    })
                    self._record_topic_stat(topic, "answered")
                    self._store_preference(topic, summary, persona=persona, memory=memory)
                    captured.append(f"curiosity:{topic}")
            else:
                self._record_topic_stat(topic, "skipped")
            self._save()
            pruned = False

        # 2. Evidence-based friction trigger (needs_user, search fallback, workspace ambiguity)
        friction = _detect_friction_prompt(text, reply, route=route, intent=intent)
        enqueued_any = False
        if friction is not None:
            f_topic, f_q, f_reason = friction
            if self.enqueue(
                f_topic,
                f_q,
                reason=f_reason,
                source="friction",
                chat_id=chat_id,
                persona=persona,
                memory=memory,
            ):
                enqueued_any = True

        # 3. Topic-triggered questions only when topic isn't already known in memory/persona
        low = text.lower()
        if not enqueued_any:
            for keywords, topic, q_text in _DOMAIN_PROMPTS:
                matched_kws = [kw for kw in keywords if re.search(rf"\b{re.escape(kw)}\b", low)]
                if matched_kws:
                    if self.enqueue(
                        topic,
                        q_text,
                        reason=f"Mentioned '{matched_kws[0]}' and no {topic.replace('_', ' ')} preference is saved",
                        source="domain",
                        chat_id=chat_id,
                        persona=persona,
                        memory=memory,
                    ):
                        enqueued_any = True
                        break

        # 4. General discovery only when queue is empty and cooldown is ready
        if not enqueued_any and not self.queue and len(text.split()) >= 3:
            if self.turns_since_last + 1 >= self.cooldown_turns:
                for topic, q_text in _FALLBACK_TOPICS:
                    if self.enqueue(
                        topic,
                        q_text,
                        reason="Periodic discovery — preference not recorded yet",
                        source="general",
                        chat_id=chat_id,
                        persona=persona,
                        memory=memory,
                    ):
                        break

        if pruned:
            self._save()
        return captured

    def submit_dialog_answer(
        self,
        answer: str,
        *,
        topic: str = "",
        persona: Any = None,
        memory: Any = None,
    ) -> dict[str, Any]:
        """Record an explicit answer submitted from the Web UI or CLI Curiosity Pop-up Dialog."""
        text = (answer or "").strip()
        pq = dict(self.pending_question or {})
        use_topic = _normalize_topic(topic or str(pq.get("topic") or "curiosity")) or "curiosity"
        q_text = str(pq.get("question") or "").strip()
        self.awaiting_answer = False
        self.pending_question = None

        if not text:
            self._record_topic_stat(use_topic, "skipped")
            self._save()
            return {"ok": True, "saved": False, "curiosity": self.status()}

        bad, reason = contains_secret_or_unsafe(text)
        if bad:
            self._save()
            raise PermissionError(f"Refused to save unsafe/secret curiosity answer: {reason}")

        summary = redact_secrets(" ".join(text.split()))[:200]
        self.answered = [a for a in self.answered if a.get("topic") != use_topic]
        self.answered.append({
            "topic": use_topic,
            "question": q_text,
            "answer": summary,
            "answered_at": time.time(),
        })
        self._record_topic_stat(use_topic, "answered")
        self._store_preference(use_topic, summary, persona=persona, memory=memory)
        self._save()
        return {"ok": True, "saved": True, "topic": use_topic, "summary": summary, "curiosity": self.status()}

    def dismiss_dialog(self, *, topic: str = "", mute: bool = False) -> dict[str, Any]:
        """Dismiss the active curiosity pop-up without recording an answer (optionally muting the topic)."""
        pq = self.pending_question or {}
        use_topic = _normalize_topic(topic or str(pq.get("topic") or ""))
        self.awaiting_answer = False
        self.pending_question = None
        if use_topic:
            self._record_topic_stat(use_topic, "dismissed" if mute else "skipped")
            if mute and use_topic not in self.muted_topics:
                self.muted_topics.append(use_topic)
                self.queue = [q for q in self.queue if _normalize_topic(str(q.get("topic") or "")) != use_topic]
        self._save()
        return self.status()

    def maybe_next_question(
        self,
        user_input: str,
        *,
        route: str = "",
        intent: str = "",
        reply: str = "",
        chat_id: str = "",
    ) -> str:
        """Return at most 1 short curiosity question if enabled, off cooldown, and appropriate."""
        if not self.enabled:
            return ""
        low_in = (user_input or "").lower().strip()
        if not low_in or low_in.startswith("/"):
            return ""
        if self._prune_queue(chat_id=chat_id):
            self._save()
        next_is_friction = bool(self.queue and self.queue[0].get("source") == "friction")
        if not next_is_friction and (route in _SKIP_ROUTES or intent in _SKIP_ROUTES):
            return ""
        if re.search(
            r"\b(?:only|strictly|json|just\s+the|without\s+extra|under\s+\d+\s+words|exact(?:ly)?)\b",
            low_in,
        ):
            return ""
        if not next_is_friction and any(m in (reply or "").lower() for m in ("error:", "blocked:", "captcha", "cannot ", "i'm sorry")):
            return ""

        self.turns_since_last += 1
        if self.turns_since_last < self.cooldown_turns:
            self._save()
            return ""
        if not self.queue:
            self._save()
            return ""

        nxt = self.queue.pop(0)
        self.turns_since_last = 0
        self.awaiting_answer = True
        self.pending_question = nxt
        self._record_topic_stat(str(nxt.get("topic") or ""), "asked")
        self._save()
        return str(nxt.get("question") or "").strip()

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "cooldown_turns": self.cooldown_turns,
            "turns_since_last": self.turns_since_last,
            "total_turns": self.total_turns,
            "max_queue": MAX_QUEUE,
            "ttl_turns": MAX_ITEM_AGE_TURNS,
            "awaiting_answer": self.awaiting_answer,
            "pending_question": self.pending_question,
            "queued": list(self.queue),
            "answered_count": len(self.answered),
            "answered": list(self.answered[-10:]),
            "topic_stats": dict(self.topic_stats),
            "muted_topics": list(self.muted_topics),
        }
