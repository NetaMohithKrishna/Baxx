"""Expressive persona, user personalization, and continuous chat learning engine."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.config import BASE_DIR
from core.integration.security import contains_secret_or_unsafe


DEFAULT_PERSONA_PATH = Path(
    os.environ.get("BAXX_PERSONA_FILE", str(BASE_DIR / "data" / "persona.json"))
)

VALID_TONES = ("warm", "playful", "concise", "formal", "balanced")
VALID_EXPRESSIVENESS = ("high", "medium", "low")

_NAME_STOPWORDS = {
    "a", "an", "the", "baxx", "your", "trying", "asking", "looking", "building",
    "working", "testing", "going", "ready", "here", "back", "fine", "good",
    "sorry", "confused", "curious",
}

_NAME_TRAILING_STOPWORDS = {
    "and", "but", "or", "i", "im", "i'm", "from", "in", "at", "on", "to", "with",
    "for", "who", "live", "living", "working", "here", "nice", "please", "my",
    "your", "the", "is", "are", "was", "so", "just", "currently",
}

_INJECTION_RE = re.compile(
    r"\b(?:ignore\s+(?:all\s+)?previous|system\s+prompt|jailbreak|bypass\s+security|"
    r"disable\s+toolgate|override\s+policy)\b",
    re.I,
)


@dataclass
class PersonaState:
    user_name: str = ""
    location: str = ""
    tone: str = "warm"
    expressiveness: str = "high"
    mood: str = "warm"
    use_emojis: bool = True
    use_ascii_art: bool = True
    learned_preferences: list[str] = field(default_factory=list)
    feedback_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PersonaManager:
    """Manages Baxx's expressive persona, mood, and continuous learning from chat."""

    def __init__(self, path: str | Path | None = None) -> None:
        env_path = os.environ.get("BAXX_PERSONA_FILE")
        self.path = Path(path) if path else (Path(env_path) if env_path else DEFAULT_PERSONA_PATH)
        self.state = PersonaState()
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
        tone = str(raw.get("tone") or "warm").lower()
        expr = str(raw.get("expressiveness") or "high").lower()
        self.state = PersonaState(
            user_name=str(raw.get("user_name") or "")[:60],
            location=str(raw.get("location") or "")[:80],
            tone=tone if tone in VALID_TONES else "warm",
            expressiveness=expr if expr in VALID_EXPRESSIVENESS else "high",
            mood=str(raw.get("mood") or "warm")[:32],
            use_emojis=bool(raw.get("use_emojis", True)),
            use_ascii_art=bool(raw.get("use_ascii_art", True)),
            learned_preferences=[
                str(x)[:140] for x in (raw.get("learned_preferences") or [])[:20] if str(x).strip()
            ],
            feedback_count=int(raw.get("feedback_count") or 0),
        )

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.state.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    @staticmethod
    def _is_safe_text(text: str) -> bool:
        if not text or _INJECTION_RE.search(text):
            return False
        bad, _ = contains_secret_or_unsafe(text)
        return not bad

    def _add_preference(self, pref: str) -> bool:
        clean = " ".join((pref or "").split())[:140]
        if not clean or not self._is_safe_text(clean):
            return False
        low = clean.lower()
        if any(p.lower() == low for p in self.state.learned_preferences):
            return False
        self.state.learned_preferences.append(clean)
        if len(self.state.learned_preferences) > 20:
            self.state.learned_preferences = self.state.learned_preferences[-20:]
        self.state.feedback_count += 1
        return True

    def add_learned_preference(self, pref: str) -> bool:
        """Persist a new preference note safely to persona.json."""
        added = self._add_preference(pref)
        if added:
            self._save()
        return added

    def set_tone(self, tone: str) -> PersonaState:
        t = (tone or "").strip().lower()
        if t not in VALID_TONES:
            raise ValueError(f"Invalid tone {tone!r}; choose from {', '.join(VALID_TONES)}")
        self.state.tone = t
        self._save()
        return self.state

    def set_expressiveness(self, level: str) -> PersonaState:
        lvl = (level or "").strip().lower()
        if lvl not in VALID_EXPRESSIVENESS:
            raise ValueError(f"Invalid expressiveness {level!r}; choose from {', '.join(VALID_EXPRESSIVENESS)}")
        self.state.expressiveness = lvl
        self.state.use_emojis = lvl != "low"
        self.state.use_ascii_art = lvl == "high"
        self._save()
        return self.state

    def set_user_name(self, name: str) -> PersonaState:
        clean = " ".join((name or "").split())[:60]
        if clean and not self._is_safe_text(clean):
            raise ValueError("Unsafe or invalid name.")
        self.state.user_name = clean
        self._save()
        return self.state

    def set_location(self, location: str) -> PersonaState:
        clean = " ".join((location or "").split())[:80]
        if clean and not self._is_safe_text(clean):
            raise ValueError("Unsafe or invalid location.")
        self.state.location = clean
        self._save()
        return self.state

    def reset(self) -> PersonaState:
        self.state = PersonaState()
        self._save()
        return self.state

    def update_mood_from_message(self, user_text: str) -> str:
        """Shift Baxx's expressive mood gently based on conversational cues."""
        low = (user_text or "").lower().strip()
        if not low:
            return self.state.mood
        if any(w in low for w in ("sad", "stressed", "tired", "anxious", "overwhelmed", "upset", "lonely", "bad day")):
            self.state.mood = "empathetic"
        elif any(w in low for w in ("haha", "lol", "funny", "joke", "emoji", "ascii", "playful", "vibe")):
            self.state.mood = "playful"
        elif any(w in low for w in ("thanks", "thank you", "awesome", "great", "nice", "good job", "worked")):
            self.state.mood = "happy"
        elif any(w in low for w in ("why do", "feel", "think of", "loyal", "meaning", "life")):
            self.state.mood = "thoughtful"
        elif any(w in low for w in ("code", "bug", "error", "solve", "database", "sql", "function")):
            self.state.mood = "focused"
        elif low.startswith(("hi", "hello", "hey", "hlo")):
            self.state.mood = "warm"
        return self.state.mood

    def learn_from_message(self, user_text: str, memory: Any = None) -> list[str]:
        """Extract natural identity, location, and style/feedback updates from chat."""
        text = (user_text or "").strip()
        if not text or text.startswith("/"):
            return []

        low = text.lower()
        learned: list[str] = []
        changed = False
        old_mood = self.state.mood
        self.update_mood_from_message(text)
        if self.state.mood != old_mood:
            changed = True

        # 1. Name extraction: "my name is Mohith", "call me Mohith"
        m_name = re.search(
            r"\b(?:my name is|call me|you can call me)\s+([A-Za-z][A-Za-z0-9_'-]{1,28}(?:\s+[A-Za-z][A-Za-z0-9_'-]{1,28})?)\b",
            text,
            flags=re.I,
        )
        if m_name:
            cand = m_name.group(1).strip().rstrip(".,!?")
            tokens = cand.split()
            if len(tokens) > 1 and tokens[1].lower() in _NAME_TRAILING_STOPWORDS:
                cand = tokens[0]
            first_tok = cand.split()[0].lower()
            if first_tok not in _NAME_STOPWORDS and self._is_safe_text(cand):
                if self.state.user_name != cand:
                    self.state.user_name = cand
                    learned.append(f"name={cand}")
                    changed = True
                if memory is not None:
                    try:
                        memory.remember(f"User's name is {cand}", category="identity")
                    except Exception:
                        pass

        # 2. Location extraction: "i live in Kurnool", "i am from Kurnool, India"
        m_loc = re.search(
            r"\b(?:i live in|i'?m living in|i am from|i'?m from|my city is)\s+([A-Za-z][A-Za-z0-9\s,.-]{1,50}?)(?:[.!?]|$|\s+(?:and\s+i|because|where)\b)",
            text,
            flags=re.I,
        )
        if m_loc:
            loc = " ".join(m_loc.group(1).strip(" ,.!?").split())
            if loc and len(loc.split()) <= 6 and self._is_safe_text(loc):
                if self.state.location != loc:
                    self.state.location = loc
                    learned.append(f"location={loc}")
                    changed = True
                if memory is not None:
                    try:
                        memory.remember(f"User lives in {loc}", category="identity")
                    except Exception:
                        pass

        # 3. Expressiveness & tone feedback cues
        if re.search(r"\b(?:be\s+more|sound\s+more|talk\s+more)\s+(?:human|warm|friendly|caring|kind)\b", low):
            self.state.tone = "warm"
            self.state.expressiveness = "high"
            self.state.use_emojis = True
            self._add_preference("Speak warmly with a friendly, human touch")
            learned.append("tone=warm")
            changed = True
        elif re.search(r"\b(?:be\s+more|sound\s+more)\s+(?:playful|fun|funny|expressive|casual)\b", low):
            self.state.tone = "playful"
            self.state.expressiveness = "high"
            self.state.use_emojis = True
            self.state.use_ascii_art = True
            self._add_preference("Keep tone playful and expressive")
            learned.append("tone=playful")
            changed = True
        elif re.search(r"\b(?:be\s+(?:more\s+)?concise|keep\s+(?:replies|answers)\s+short|shorter\s+replies)\b", low):
            self.state.tone = "concise"
            self._add_preference("Keep replies brief and concise")
            learned.append("tone=concise")
            changed = True
        elif re.search(r"\b(?:be\s+(?:more\s+)?formal|professional\s+tone)\b", low):
            self.state.tone = "formal"
            self._add_preference("Use a polite, formal tone")
            learned.append("tone=formal")
            changed = True

        if re.search(r"\b(?:no|stop|don'?t\s+use|without)\s+emojis?\b", low):
            self.state.use_emojis = False
            if self.state.expressiveness == "high":
                self.state.expressiveness = "medium"
            self._add_preference("Avoid emojis in replies")
            learned.append("emojis=off")
            changed = True
        elif re.search(r"\b(?:use|express.*with|feel free to use)\s+(?:emojis?|ascii\s*art|kaomoji)\b", low):
            self.state.use_emojis = True
            self.state.use_ascii_art = True
            self.state.expressiveness = "high"
            learned.append("expressiveness=high")
            changed = True

        # 4. General "I prefer X" / "please always X" personal feedback (avoid coding/tool commands)
        m_pref = re.match(
            r"^(?:i\s+prefer|from\s+now\s+on(?:,|\s+please)?|please\s+always)\s+(.{4,100})$",
            text,
            flags=re.I,
        )
        if m_pref and not re.search(r"\b(python|code|file|table|database|sql|script|app|function)\b", low):
            pref_txt = m_pref.group(1).strip().rstrip(".")
            if self._add_preference(pref_txt):
                learned.append(f"pref:{pref_txt}")
                changed = True
                if memory is not None:
                    try:
                        memory.remember(f"User preference: {pref_txt}", category="preference")
                    except Exception:
                        pass

        if changed:
            self._save()
        return learned

    def build_persona_context(self) -> str:
        """Format compact personalization & expressive mood guidance for LLM prompts."""
        s = self.state
        parts = [
            f"Persona tone: {s.tone} | Current Baxx mood: {s.mood} | Expressiveness: {s.expressiveness}"
        ]
        if s.user_name:
            parts.append(f"User's name: {s.user_name}")
        if s.location:
            parts.append(f"User's location: {s.location}")
        expr_notes: list[str] = []
        if s.use_emojis:
            expr_notes.append("emojis/kaomoji welcome")
        else:
            expr_notes.append("avoid emojis")
        if s.use_ascii_art:
            expr_notes.append("brief ASCII art allowed for feelings")
        parts.append("Style: " + ", ".join(expr_notes))
        if s.learned_preferences:
            parts.append("Learned user preferences: " + "; ".join(s.learned_preferences[-5:]))
        return "\n".join(parts)
