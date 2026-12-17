"""Gated curiosity queue & conversational preference-discovery engine (Khoj inspired)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from core.integration.security import contains_secret_or_unsafe, redact_secrets

_SKIP_ROUTES = frozenset({
    "calculator", "date_time", "time", "date", "command", "safety_guard",
    "greeting", "thanks", "memory_write", "memory_delete", "coding_agent",
    "captcha_challenge", "empty",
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

_UNLIKELY_ANSWER_RE = re.compile(
    r"^(?:what|how|why|when|where|who|which|do|did|does|is|are|can|could|would|should|will|"
    r"have|has|show|tell|find|search|use|look|create|update|inspect|build|calculate|ignore|"
    r"run|pull|check|list|forget|remember|conduct|explain|summarize|write|open|browse)\b",
    re.IGNORECASE,
)


class CuriosityEngine:
    """Tracks non-intrusive curiosity questions with turn cooldowns and answer capture."""

    def __init__(self, path: str | Path, *, cooldown_turns: int = 5) -> None:
        self.path = Path(path)
        self.cooldown_turns = max(1, int(cooldown_turns))
        self.enabled: bool = True
        self.turns_since_last: int = self.cooldown_turns  # ready after natural threshold
        self.awaiting_answer: bool = False
        self.pending_question: dict[str, Any] | None = None
        self.queue: list[dict[str, Any]] = []
        self.answered: list[dict[str, Any]] = []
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
        self.awaiting_answer = bool(raw.get("awaiting_answer", False))
        pq = raw.get("pending_question")
        self.pending_question = pq if isinstance(pq, dict) else None
        self.queue = [q for q in (raw.get("queue") or []) if isinstance(q, dict)][:25]
        self.answered = [a for a in (raw.get("answered") or []) if isinstance(a, dict)][:40]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        payload = {
            "enabled": self.enabled,
            "cooldown_turns": self.cooldown_turns,
            "turns_since_last": self.turns_since_last,
            "awaiting_answer": self.awaiting_answer,
            "pending_question": self.pending_question,
            "queue": self.queue[-25:],
            "answered": self.answered[-40:],
        }
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.path)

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

    def enqueue(self, topic: str, question: str, *, reason: str = "") -> bool:
        t_clean = re.sub(r"[^a-z0-9_.-]+", "_", (topic or "").strip().lower()).strip("_")[:48]
        q_clean = redact_secrets(" ".join((question or "").split()))[:220]
        if not t_clean or not q_clean:
            return False
        if any(a.get("topic") == t_clean for a in self.answered):
            return False
        if any(q.get("topic") == t_clean for q in self.queue):
            return False
        if self.pending_question and self.pending_question.get("topic") == t_clean:
            return False
        self.queue.append({
            "topic": t_clean,
            "question": q_clean,
            "reason": redact_secrets(reason)[:140],
            "created_at": time.time(),
        })
        self._save()
        return True

    def observe_turn(
        self,
        user_input: str,
        *,
        route: str = "",
        persona: Any = None,
        memory: Any = None,
        auto_capture: bool = True,
    ) -> list[str]:
        """Capture user answer (if CLI auto-capture is enabled) and queue new curiosity topics."""
        text = (user_input or "").strip()
        if not text or text.startswith("/"):
            return []
        captured: list[str] = []

        # 1. Auto-capture ONLY when explicitly enabled (CLI); Web UI answers use the dedicated dialog endpoint.
        if auto_capture and self.awaiting_answer and self.pending_question is not None:
            pq = self.pending_question
            self.awaiting_answer = False
            self.pending_question = None
            is_short_dismiss = bool(re.fullmatch(r"(?:skip|no|nope|later|never mind|stop|ignore)[.!]?", text.lower()))
            looks_like_unrelated_tool = (
                route in _SKIP_ROUTES
                or "?" in text
                or bool(_UNLIKELY_ANSWER_RE.match(text))
            )
            if not is_short_dismiss and not looks_like_unrelated_tool:
                bad, _ = contains_secret_or_unsafe(text)
                if not bad and len(text.split()) >= 2:
                    summary = redact_secrets(" ".join(text.split()))[:200]
                    topic = str(pq.get("topic") or "preference")
                    self.answered.append({
                        "topic": topic,
                        "question": pq.get("question", ""),
                        "answer": summary,
                        "answered_at": time.time(),
                    })
                    if memory is not None and hasattr(memory, "remember"):
                        try:
                            memory.remember(f"[{topic}] {summary}", category="curiosity")
                            captured.append(f"curiosity:{topic}")
                        except Exception:
                            pass
                    if persona is not None and hasattr(persona, "add_learned_preference"):
                        try:
                            persona.add_learned_preference(f"{topic}: {summary[:100]}")
                        except Exception:
                            pass
            self._save()

        # 2. Observe recurring themes to ask about later
        low = text.lower()
        enqueued_any = False
        for keywords, topic, q_text in _DOMAIN_PROMPTS:
            if any(re.search(rf"\b{re.escape(kw)}\b", low) for kw in keywords):
                if self.enqueue(topic, q_text, reason=f"User mentioned {topic}"):
                    enqueued_any = True

        # 3. General or unrelated curiosity discovery when queue is empty
        if not enqueued_any and not self.queue and len(text.split()) >= 3:
            if self.turns_since_last + 1 >= self.cooldown_turns:
                for topic, q_text in _FALLBACK_TOPICS:
                    if self.enqueue(topic, q_text, reason="General curiosity discovery"):
                        break

        return captured

    def submit_dialog_answer(
        self,
        answer: str,
        *,
        topic: str = "",
        persona: Any = None,
        memory: Any = None,
    ) -> dict[str, Any]:
        """Record an explicit answer submitted from the Web UI Curiosity Pop-up Dialog."""
        text = (answer or "").strip()
        pq = dict(self.pending_question or {})
        use_topic = str(topic or pq.get("topic") or "curiosity").strip()[:48] or "curiosity"
        q_text = str(pq.get("question") or "").strip()
        self.awaiting_answer = False
        self.pending_question = None

        if not text:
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
        if memory is not None and hasattr(memory, "remember"):
            try:
                if hasattr(memory, "forget"):
                    memory.forget(f"[{use_topic}]")
                memory.remember(f"[{use_topic}] {summary}", category="curiosity")
            except Exception:
                pass
        if persona is not None and hasattr(persona, "add_learned_preference"):
            try:
                persona.add_learned_preference(f"{use_topic}: {summary[:100]}")
            except Exception:
                pass
        self._save()
        return {"ok": True, "saved": True, "topic": use_topic, "summary": summary, "curiosity": self.status()}

    def dismiss_dialog(self) -> dict[str, Any]:
        """Dismiss the active curiosity pop-up without recording anything."""
        self.awaiting_answer = False
        self.pending_question = None
        self._save()
        return self.status()

    def maybe_next_question(
        self,
        user_input: str,
        *,
        route: str = "",
        intent: str = "",
        reply: str = "",
    ) -> str:
        """Return at most 1 short curiosity question if enabled, off cooldown, and appropriate."""
        if not self.enabled:
            return ""
        low_in = (user_input or "").lower().strip()
        if not low_in or low_in.startswith("/"):
            return ""
        if route in _SKIP_ROUTES or intent in _SKIP_ROUTES:
            return ""
        if re.search(
            r"\b(?:only|strictly|json|just\s+the|without\s+extra|under\s+\d+\s+words|exact(?:ly)?)\b",
            low_in,
        ):
            return ""
        if any(m in (reply or "").lower() for m in ("error:", "blocked:", "captcha", "cannot ", "i'm sorry")):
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
        self._save()
        return str(nxt.get("question") or "").strip()

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "cooldown_turns": self.cooldown_turns,
            "turns_since_last": self.turns_since_last,
            "awaiting_answer": self.awaiting_answer,
            "pending_question": self.pending_question,
            "queued": list(self.queue),
            "answered_count": len(self.answered),
            "answered": list(self.answered[-10:]),
        }
