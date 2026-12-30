"""Expressive persona, user personalization, and continuous chat learning engine."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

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
    "user", "admin", "test", "tester", "guest", "assistant", "nobody", "unknown",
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


_TONE_GUIDES = {
    "warm": "friendly, natural, and relaxed—sound like a helpful human teammate, never stiff or templated",
    "playful": "lighthearted and conversational without forcing jokes or catchphrases",
    "concise": "natural, crisp, and direct—clear without sounding curt or robotic",
    "formal": "polite, clear, and well-structured without sounding stiff",
    "balanced": "natural, clear, and conversational",
}

_TRAILING_EMOJI_RE = re.compile(
    r"([\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+)\s*$"
)
_ANY_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+")


def clean_reply_style(
    reply: str,
    *,
    allow_emojis: bool = True,
    previous_reply: str = "",
) -> str:
    """Trim robotic trailing emoji clusters or repeated end-of-reply emotes."""
    text = (reply or "").strip()
    if not text:
        return ""
    if not allow_emojis:
        cleaned = _ANY_EMOJI_RE.sub("", text)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        cleaned = re.sub(r"\s+([.,!?;:])", r"\1", cleaned)
        return cleaned.strip()

    m = _TRAILING_EMOJI_RE.search(text)
    if not m:
        return text
    trail = m.group(1).replace("\uFE0F", "").replace("\u200D", "")
    prev_m = _TRAILING_EMOJI_RE.search((previous_reply or "").strip())
    prev_trail = prev_m.group(1).replace("\uFE0F", "").replace("\u200D", "") if prev_m else ""
    # Strip multi-emoji spam endings (>=2 distinct symbols) or repeated identical emote
    if len(trail) >= 2 or (prev_trail and trail in prev_trail):
        return text[: m.start()].rstrip()
    return text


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
        raw_prefs = [
            str(x)[:140] for x in (raw.get("learned_preferences") or [])[:20] if str(x).strip()
        ]
        # Consolidate legacy emoji preference notes with the explicit use_emojis flag
        dedup_prefs: list[str] = []
        seen_p: set[str] = set()
        for p in raw_prefs:
            pl = p.lower().strip()
            if "avoid emojis" in pl or "no emojis" in pl:
                continue
            if pl not in seen_p:
                seen_p.add(pl)
                dedup_prefs.append(p)
        self.state = PersonaState(
            user_name=str(raw.get("user_name") or "")[:60],
            location=str(raw.get("location") or "")[:80],
            tone=tone if tone in VALID_TONES else "warm",
            expressiveness=expr if expr in VALID_EXPRESSIVENESS else "high",
            mood=str(raw.get("mood") or "warm")[:32],
            use_emojis=bool(raw.get("use_emojis", True)),
            use_ascii_art=bool(raw.get("use_ascii_art", True)),
            learned_preferences=dedup_prefs,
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

    def set_use_emojis(self, enabled: bool) -> PersonaState:
        self.state.use_emojis = bool(enabled)
        if not self.state.use_emojis:
            self.state.use_ascii_art = False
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
                        if hasattr(memory, "upsert_slot"):
                            memory.upsert_slot(
                                "identity:user_name",
                                f"User's name is {cand}",
                                category="identity",
                                legacy_prefixes=("User's name is ",),
                            )
                        else:
                            memory.remember(f"User's name is {cand}", category="identity")
                        from core.memory_api import sync_identity_slot
                        sync_identity_slot(memory, "name", cand)
                    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                        logger.debug("Fallback skipped in core/persona.py: %s", exc)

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
                        if hasattr(memory, "upsert_slot"):
                            memory.upsert_slot(
                                "identity:location",
                                f"User lives in {loc}",
                                category="identity",
                                legacy_prefixes=("User lives in ",),
                            )
                        else:
                            memory.remember(f"User lives in {loc}", category="identity")
                        from core.memory_api import sync_identity_slot
                        sync_identity_slot(memory, "location", loc)
                    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                        logger.debug("Fallback skipped in core/persona.py: %s", exc)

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
            self.state.learned_preferences = [
                p for p in self.state.learned_preferences
                if "avoid emojis" not in p.lower() and "no emojis" not in p.lower()
            ]
            learned.append("emojis=off")
            changed = True
        elif re.search(r"\b(?:use|express.*with|feel free to use)\s+(?:emojis?|ascii\s*art|kaomoji)\b", low):
            self.state.use_emojis = True
            self.state.use_ascii_art = True
            self.state.expressiveness = "high"
            self.state.learned_preferences = [
                p for p in self.state.learned_preferences
                if "avoid emojis" not in p.lower() and "no emojis" not in p.lower()
            ]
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
                    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                        logger.debug("Fallback skipped in core/persona.py: %s", exc)

        if changed:
            self._save()
        return learned

    def build_persona_context(self) -> str:
        """Format natural personalization & tone guidance for LLM prompts without forcing emotes."""
        s = self.state
        tone_guide = _TONE_GUIDES.get(s.tone, _TONE_GUIDES["balanced"])
        parts = [
            f"Voice & tone ({s.tone}, {s.expressiveness} expressiveness): {tone_guide}.",
            f"Current mood context: {s.mood}.",
        ]
        if s.user_name:
            parts.append(f"User's name: {s.user_name}")
        if s.location:
            parts.append(f"User's location: {s.location}")
        if not s.use_emojis:
            parts.append("Style: Plain text only — do not use emojis, kaomoji, or ASCII decorations.")
        else:
            style_msg = (
                "Style: Write natural plain text by default; do NOT add trailing emojis or the same emote "
                "at the end of every reply (skip emojis on technical/factual answers and use at most 1 rarely in warm chat)."
            )
            if s.tone == "playful" and s.use_ascii_art:
                style_msg += " Playful ASCII art is fine only when explicitly fitting."
            parts.append(style_msg)
        if s.learned_preferences:
            parts.append("Learned user preferences: " + "; ".join(s.learned_preferences[-5:]))
        return "\n".join(parts)
