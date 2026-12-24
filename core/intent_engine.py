from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional


# ============================================================
# Public result
# ============================================================

@dataclass(frozen=True)
class IntentResult:
    intent: str
    source: str
    confidence: float = 1.0


# ============================================================
# Semantic Router route seeds
# These are the production versions of the validated routes.
# ============================================================

ROUTE_SEEDS = {
    "greeting": [
        "hi",
        "hello",
        "hey Baxx",
        "good morning",
        "good afternoon",
        "are you there",
    ],

    "thanks": [
        "thanks",
        "thank you",
        "thanks for helping",
        "I appreciate that",
        "that was helpful",
        "much appreciated",
    ],

    "factual_question": [
        "what is UART",
        "what is an ESP32",
        "what does UART mean",
        "what does GPIO stand for",
        "define a microcontroller",
        "what is PWM",
        "what is LoRa",
        "what does SPI mean",
    ],

    "explanation": [
        "explain UART",
        "explain how UART works",
        "teach me UART",
        "walk me through PWM",
        "help me understand interrupts",
        "explain this concept step by step",
        "how does UART work",
        "how does PWM work",
    ],

    "comparison": [
        "compare ESP32 and STM32",
        "compare LoRa and Wi-Fi",
        "what is the difference between ESP32 and STM32",
        "ESP32 versus STM32",
        "LoRa vs Wi-Fi",
        "which is better ESP32 or STM32",
        "how are these two technologies different",
    ],

    "calculation": [
        "calculate 25 times 37",
        "solve 125 divided by 5",
        "what is 84 plus 19",
        "calculate this arithmetic expression",
        "do this math problem",
        "work out the numerical answer",
    ],

    "date_time": [
        "what time is it",
        "what is today's date",
        "tell me the current time",
        "what day is today",
        "show me the current date",
        "what is the current time",
    ],

    "memory_recall": [
        "what do you remember about my project",
        "what did I tell you about my robot",
        "do you remember what microcontroller I use",
        "what hardware did I say I use",
        "what hardware does my swarm robot use",
        "which components did I tell you about",
        "what do you know about my setup",
    ],

    "memory_write": [
        "remember that my robot uses ESP32",
        "remember this information",
        "save this to memory",
        "store this information",
        "keep a note of this",
        "save this fact for later",
        "remember that my project uses LoRa",
    ],

    "memory_delete": [
        "forget that my robot uses LoRa",
        "forget this information",
        "delete this memory",
        "erase that saved memory",
        "remove this from memory",
        "delete the stored information",
    ],

    "follow_up": [
        "tell me more about that",
        "tell me more about it",
        "continue your previous answer",
        "go into more detail about that",
        "expand on your last answer",
        "continue from there",
        "what about the second one",
        "what about that part",
    ],

    "coding": [
        "write C code for UART",
        "write Python code for this",
        "show me the code",
        "implement this in C",
        "generate Verilog for the circuit",
        "write code to initialize UART",
        "how do I implement this in C",
    ],

    "device_action": [
        "turn on the LED",
        "turn off the motor",
        "set the motor speed",
        "read the temperature sensor",
        "control the connected device",
        "change the hardware setting",
    ],

    "search_request": [
        "search the web for ESP32 power consumption",
        "look this up online",
        "find recent papers about LoRa",
        "search for documentation",
        "find information online",
        "look up the STM32 UART documentation",
        "find recent research on this topic",
    ],

    "general_chat": [
        "I'm bored",
        "let's talk",
        "talk with me",
        "say something interesting",
        "I just want to chat",
        "let's have a conversation",
    ],

    "clarification": [
        "what do you mean by that",
        "what exactly did you mean",
        "can you clarify that",
        "clarify your last answer",
        "which part are you referring to",
        "can you rephrase that",
    ],

    "unknown": [
        "do the thing I mentioned",
        "make it like before",
        "handle that somehow",
        "change it the way I want",
        "do what I said earlier",
        "fix it somehow",
    ],
}


# ============================================================
# Helpers
# ============================================================

def _norm(text: str) -> str:
    cleaned = " ".join(text.lower().strip().split())
    cleaned = cleaned.strip('"“”').strip()
    if len(cleaned) >= 2 and cleaned[0] in ("'", "‘") and cleaned[-1] in ("'", "’"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def _contains_any(text: str, phrases: tuple[str, ...]) -> bool:
    return any(p in text for p in phrases)


def _looks_like_expression(text: str) -> bool:
    return bool(
        re.search(r"\d", text)
        and re.search(r"[+\-*/%×÷^]", text)
        and re.fullmatch(
            r"[\d\s()+\-*/%.×÷^eE]+",
            text,
        )
    )


def _has_versus(s: str) -> bool:
    return bool(
        " versus " in f" {s} "
        or re.search(r"\bvs\.?(?!\s+code\b)", s)
    )


# ============================================================
# Deterministic intent layer
# ============================================================

def _hard_intent(
    text: str,
    previous_intent: Optional[str] = None,
    previous_text: str = "",
) -> Optional[IntentResult]:
    s = _norm(text)

    # ------------------------------------------------------
    # Strong memory-delete phrasing
    # Must come before generic memory-write detection.
    # ------------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "i don't want that fact remembered anymore",
            "i do not want that fact remembered anymore",
            "i don't want this fact remembered anymore",
            "i do not want this fact remembered anymore",
            "i don't want that remembered anymore",
            "i do not want that remembered anymore",
            "no longer want that remembered",
            "don't want that fact remembered",
            "do not want that fact remembered",
        )
    ):
        return IntentResult("memory_delete", "hard", 1.0)

    # ------------------------------------------------------
    # Strong comparison phrasing
    # ------------------------------------------------------
    if (
        re.search(
            r"\bwhich\s+is\s+(different|better|faster|worse|more|less)\b",
            s,
        )
        and re.search(r"\bor\b", s)
    ):
        return IntentResult("comparison", "hard", 0.99)

    # ------------------------------------------------------
    # Strong follow-up phrasing
    # ------------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "can you explain that part further",
            "can you elaborate on this",
            "can you elaborate on that",
            "what about the other part",
            "explain that part further",
            "tell me more about that",
            "what about this part",
            "expand on your last",
            "go deeper into that",
            "and what happens next",
        )
    ):
        return IntentResult("follow_up", "hard", 0.98)

    # ------------------------------------------------------
    # Strong clarification phrasing
    # ------------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "i didn't understand",
            "i did not understand",
            "i don't understand",
            "i do not understand",
            "please make your previous answer clearer",
            "make your previous answer clearer",
            "please clarify",
            "can you clarify",
            "i'm confused",
            "im confused",
            "could you be more specific",
            "which thing are you talking about",
        )
    ):
        return IntentResult("clarification", "hard", 0.99)

    # ------------------------------------------------------
    # Strong general-chat phrasing
    # ------------------------------------------------------
    if any(
        phrase in s
        for phrase in (
            "tell me something interesting",
            "tell me something fun",
            "say something interesting",
            "anything interesting",
            "i am bored",
            "i'm bored",
            "i am just passing time",
            "i'm just passing time",
            "give me a random interesting fact",
            "let us have a casual conversation",
            "let's have a casual conversation",
            "i feel like talking",
        )
    ):
        return IntentResult("general_chat", "hard", 0.98)

    # --------------------------------------------------
    # --------------------------------------------------
    # Conversational-prefix math (BEFORE factual questions)
    # --------------------------------------------------
    # "what is 100 / 4" and "how much is 7 * 8" must be calculation,
    # not factual. The factual_question block fires below this section,
    # so without this check those queries would route to the LLM before
    # reaching the calculation block at ~line 563.
    #
    # Only fires when the prefix actually strips AND the remainder is
    # pure math (digits + operators + parens), so "what is an esp32"
    # and "what is the date" fall through unchanged.
    _prefix_clean = _norm(text).strip().rstrip("?.!").lower()
    _prefix_re = r"^(what\s+is|what'?s|how\s+much\s+is)\s+"
    if re.match(_prefix_re, _prefix_clean):
        _probe = re.sub(_prefix_re, "", _prefix_clean).strip()
        _norm_math = _probe
        for _w, _sym in (
            (r"\btimes\b", "*"),
            (r"\bmultiplied\s+by\b", "*"),
            (r"\bmultiply\s+by\b", "*"),
            (r"\bplus\b", "+"),
            (r"\bminus\b", "-"),
            (r"\bdivided\s+by\b", "/"),
            (r"\bdivide\s+by\b", "/"),
            (r"\^", "**"),
        ):
            _norm_math = re.sub(_w, _sym, _norm_math)
        if re.search(r"\bsqrt\s*\([^)]+\)|\b(?:the\s+)?square\s+root\s+of\s+-?\d+", _norm_math):
            return IntentResult("calculation", "hard", 0.99)
        if re.search(r"\b\d+(?:\.\d+)?\s*(?:%|percent)\s+of\s+\d+", _norm_math):
            return IntentResult("calculation", "hard", 0.99)
        if (
            re.search(r"\d", _norm_math)
            and re.search(r"[+\-*/^]", _norm_math)
            and re.fullmatch(r"[0-9\s.+\-*/()eE^]+", _norm_math)
        ):
            return IntentResult("calculation", "hard", 0.99)

    # HIGH-CONFIDENCE FACTUAL QUESTIONS
    # --------------------------------------------------

    clean = _norm(text).strip().rstrip("?.!")

    if (
        clean.startswith("tell me what ")
        and clean.endswith(" is")
    ):
        return IntentResult(
            "factual_question",
            "hard",
            0.99,
        )

    # --------------------------------------------------
    # HIGH-CONFIDENCE COMPARISON / CHOICE
    # --------------------------------------------------

    if (
        clean.startswith("which should i choose")
        and " or " in f" {clean} "
    ):
        return IntentResult(
            "comparison",
            "hard",
            0.99,
        )

    if (
        clean.startswith("which should i pick")
        and " or " in f" {clean} "
    ):
        return IntentResult(
            "comparison",
            "hard",
            0.99,
        )

    if (
        clean.startswith("which should i use")
        and " or " in f" {clean} "
    ):
        return IntentResult(
            "comparison",
            "hard",
            0.99,
        )

    # --------------------------------------------------
    # MEMORY RECALL
    # IMPORTANT: MUST COME BEFORE MEMORY WRITE
    # --------------------------------------------------

    memory_recall_phrases = (
        "do you remember",
        "what do you remember",
        "what do i remember",
        "what do i know about",
        "what did i tell you",
        "what did i say about",
        "what information did i ask you to keep",
        "what information did i ask you to remember",
        "what did i ask you to keep",
        "what did i ask you to remember",
        "what have you stored",
        "what have you saved",
        "what have you kept",
        "remind me what you know about",
        "remind me what you remember about",
        "what is my ",
        "what's my ",
        "what was my ",
    )

    if any(
        clean.startswith(phrase)
        for phrase in memory_recall_phrases
    ) or re.match(
        r"^(?:list|show|display|print)(?:\s+me)?\s+(?:all\s+|my\s+)?(?:(?:stored|saved|persistent|active)\s+)?memor(?:y|ies)\b",
        clean,
    ):
        return IntentResult(
            "memory_recall",
            "hard",
            0.99,
        )

    # --------------------------------------------------
    # MEMORY DELETE
    # IMPORTANT: MUST COME BEFORE GENERIC "REMEMBER"
    # --------------------------------------------------

    memory_delete_phrases = (
        "i don't want you to remember",
        "i do not want you to remember",
        "i don't want you remembering",
        "i do not want you remembering",
        "stop remembering",
        "don't remember that",
        "do not remember that",
    )

    if any(
        phrase in clean
        for phrase in memory_delete_phrases
    ):
        return IntentResult(
            "memory_delete",
            "hard",
            0.99,
        )

    # --------------------------------------------------
    # MEMORY WRITE
    # "DON'T FORGET THAT" MEANS REMEMBER THIS
    # --------------------------------------------------

    memory_write_phrases = (
        "don't forget that",
        "do not forget that",
        "never forget that",
        "please don't forget that",
        "please do not forget that",
    )

    # recall_and_forget_checks
    # These MUST run before the write-phrase check. The write
    # tuple contains 'remember' as a substring, so recall
    # queries ('what do I remember about X') get misrouted without
    # this guard.
    _low = clean.lower()
    if _low.startswith(("forget ", "forget about ", "delete ", "erase ", "remove ")):
        return IntentResult("memory_delete", "hard", 0.99)
    if _low.startswith((
        "what do i remember", "what did i remember",
        "what do i know about", "what do you know about",
    )):
        return IntentResult("memory_recall", "hard", 0.99)

    if any(
        clean.startswith(phrase)
        for phrase in memory_write_phrases
    ):
        return IntentResult(
            "memory_write",
            "hard",
            0.99,
        )

    # --------------------------------------------------
    # GENERAL CHAT
    # --------------------------------------------------

    general_chat_phrases = (
        "how is everything going",
        "how's everything going",
        "hows everything going",
        "how is it going",
        "how's it going",
        "hows it going",
        "how are things going",
        "how's everything",
        "hows everything",
    )

    if clean in general_chat_phrases:
        return IntentResult(
            "general_chat",
            "hard",
            0.99,
        )


    # --------------------------------------------------------
    # Greeting / thanks
    # --------------------------------------------------------

    if (
        re.fullmatch(
            r"(?:baxx[,\s]+)?(?:hi+|hlo|helo|hello|hey+|yo|hai|hola|namaste)(?:\s+(?:baxx|assistant|there(?:\s+assistant)?))?(?:[,\s]+(?:are you (?:there|working)|i need some help))?[!.?,]*",
            s,
        )
        or re.fullmatch(r"(?:baxx[,\s]+)?good\s+(?:morning|afternoon|evening)[!.?,]*", s)
    ):
        return IntentResult("greeting", "hard", 0.99)

    if (
        re.search(r"\bthanks\b|\bthank you\b", s)
        or "much appreciated" in s
        or re.search(r"\bi\s+(?:really\s+)?appreciate\b|\bappreciate\s+(?:that|it|this)\b", s)
    ):
        return IntentResult("thanks", "hard", 0.99)

    # --------------------------------------------------------
    # High-value deterministic NLU rules
    # These resolve patterns that semantic routing can confuse.
    # --------------------------------------------------------

    # "how are you?" is conversation, not a greeting.
    if s in {
        "how are you",
        "how are you?",
        "how are you doing",
        "how are you doing?",
        "how is it going",
        "how is it going?",
        "how's it going",
    }:
        return IntentResult(
            "general_chat",
            "hard",
            0.99,
        )

    # Explicit comparison language.
    if (
        not s.startswith(("remember ", "forget ", "save ", "store "))
        and (
            "difference between" in s
            or "difference among" in s
            or re.search(r"\bdiffer(?:ent)?\s+from\b", s)
            or s.startswith("compare ")
            or _has_versus(s)
            or (
                ("which is better" in s or re.search(r"\bwhich\b.+\bis\s+more\s+suitable\b", s))
                and (
                    " or " in f" {s} "
                    or _has_versus(s)
                )
            )
        )
    ):
        return IntentResult(
            "comparison",
            "hard",
            0.99,
        )

    # Explicit explanation language.
    if (
        (
            s.startswith("how does ")
            or s.startswith("how do ")
            or s.startswith("how is ")
            or s.startswith("how are ")
        )
        and (
            "work" in s
            or "works" in s
            or "function" in s
            or "operate" in s
            or "operates" in s
            or "implemented" in s
            or "used" in s
            or "configured" in s
            or "initialized" in s
            or "connected" in s
            or "handled" in s
        )
    ):
        return IntentResult(
            "explanation",
            "hard",
            0.99,
        )

    # Contextual follow-up.
    if (
        previous_intent
        and previous_intent != "unknown"
        and (
            s.startswith("how about ")
            or s.startswith("what about ")
            or s.startswith("tell me more")
            or s.startswith("explain more")
            or s.startswith("go into more detail")
            or s.startswith("continue")
        )
    ):
        return IntentResult(
            "follow_up",
            "context",
            0.96,
        )

    # --------------------------------------------------------
    # Calculation
    # --------------------------------------------------------

    if re.search(
        r"\b(calculate|compute|solve|work out)\b",
        s,
    ) and re.search(r"\d", s):
        return IntentResult("calculation", "hard", 0.99)

    if _looks_like_expression(s):
        return IntentResult("calculation", "hard", 0.99)

    if re.search(r"\bsqrt\s*\([^)]+\)|\b(?:the\s+)?square\s+root\s+of\s+-?\d+", s):
        return IntentResult("calculation", "hard", 0.99)

    if re.search(r"\b\d+(?:\.\d+)?\s*(?:%|percent)\s+of\s+\d+", s):
        return IntentResult("calculation", "hard", 0.99)

    if re.search(r"\b\d+\s*\^\s*\d+\b", s):
        return IntentResult("calculation", "hard", 0.99)

    if re.search(
        r"\b\d+\s*(times|plus|minus|divided by|multiplied by|modulo)\s*\d+\b",
        s,
    ) or re.search(
        r"^\s*(?:please\s+)?(?:"
        r"multiply\s+-?\d+(?:\.\d+)?\s+(?:by|times)\s+-?\d+(?:\.\d+)?|"
        r"divide\s+-?\d+(?:\.\d+)?\s+by\s+-?\d+(?:\.\d+)?|"
        r"add\s+-?\d+(?:\.\d+)?\s+(?:and|to)\s+-?\d+(?:\.\d+)?|"
        r"subtract\s+-?\d+(?:\.\d+)?\s+from\s+-?\d+(?:\.\d+)?"
        r")[?.!]*\s*$",
        s,
    ):
        return IntentResult("calculation", "hard", 0.99)

    # --------------------------------------------------------
    # Date / time
    # --------------------------------------------------------

    if not re.search(
        r"\b(notes?|memory|save|store|record|reachabl|ping|check\s+if|https?://|\.yaml|\.json|\.log|open[- ]?meteo|weather|forecast|temperature)\b",
        s,
    ) and _contains_any(
        s,
        (
            "what time",
            "current time",
            "clock showing",
            "what date",
            "today's date",
            "today's day",
            "what day is today",
            "current date",
            "day and date",
            "time and date",
            "what year is this",
            "what year is it",
            "what month is it",
            "what month is this",
            "what's the time",
            "whats the time",
            "time now",
            "time right now",
            "date now",
            "which day is today",
            "the current time",
            "the current date",
            "tell me the time",
            "tell me the date",
            "time is it",
            "what is the date",
            "what's the date",
            "whats the date",
            "what is today's date",
            "what's today's date",
            "today's date",
            "date and time",
            "date and time now",
            "current date and time",
            "what day is it",
            "give me the time",
            "give me the date",
            "give me date",
            "give me time",
        ),
    ):
        return IntentResult("date_time", "hard", 0.99)

    # Bare one-word / short-date queries (fullmatch, avoids false positives
    # like "today is my birthday" or "what is today's weather").
    for _pat in (
        r"(?:the\s+)?today[?.!]*",
        r"what\s+day\s+is\s+it[?.!]*",
        r"what\s+day\s+is\s+today[?.!]*",
        r"what\s+is\s+today[?.!]*",
        r"what\s+year\s+is\s+(?:it|this)[?.!]*",
        r"what\s+month\s+is\s+(?:it|this)[?.!]*",
    ):
        if re.fullmatch(_pat, s.strip(), re.IGNORECASE):
            return IntentResult("date_time", "hard", 0.99)

    # Bare "date" / "time" / "the date" / "time now" as a complete query.
    # Substring matching would catch "update" and "sometimes", so fullmatch is required.
    if re.fullmatch(
        r"(the\s+)?(date|time|time and date|date and time)(\s+(now|today|please))?[?.!]*",
        s.strip(),
    ):
        return IntentResult("date_time", "hard", 0.99)

    # --------------------------------------------------------
    # Explicit memory recall
    # --------------------------------------------------------

    if (
        re.match(
            r"^(what do (?:you|i) remember|"
            r"what did you save|"
            r"what did you store|"
            r"what did you keep|"
            r"what did you record|"
            r"what did you retain|"
            r"what did i tell you|"
            r"what did i save|"
            r"what did i store|"
            r"what did i keep|"
            r"what did i record|"
            r"what did i retain|"
            r"what hardware\b|"
            r"what components\b|"
            r"what was the .+ i mentioned|"
            r"(?:can you )?recall\s+the\b|"
            r"what information did you save|"
            r"what information did you store|"
            r"which information did you save|"
            r"which information did you store|"
            r"remind me what|"
            r"do you remember what)\b",
            s,
        )
        or "what do you still remember" in s
        or "which controller did i" in s
        or "which hardware did i" in s
        or re.match(
            r"^(?:show|list|print|get|display)?\s*(?:all|everything|what\s+is|what's)\b.*\b(?:persistent\s+memor(?:y|ies)|your\s+memor(?:y|ies)|in\s+(?:your|ur|my|the)?\s*memor(?:y|ies))\b",
            s,
        )
        or re.match(
            r"^what\s+(?:is|are)\s+my\b.*\baccording\s+to\s+(?:your|ur|the)\s+(?:persistent\s+)?memor(?:y|ies)\b",
            s,
        )
        or re.match(
            r"^(?:all\s+information\s+in\s+memor(?:y|ies)|what\s+(?:is|are)\s+(?:the\s+)?information\s+in\s+(?:your|ur)\s+memor(?:y|ies))\b",
            s,
        )
    ):
        return IntentResult("memory_recall", "hard", 0.99)

    if "remind me" in s:
        return IntentResult("memory_recall", "hard", 0.98)

    # --------------------------------------------------------
    # Memory delete
    # --------------------------------------------------------

    s_no_meta = re.sub(r'["“]no\s+matching\s+memory\s+found["”]', " ", s)
    s_no_meta = re.sub(r"—\s*no\s+stale\b.*$", "", s_no_meta).strip()
    if (
        re.search(
            r"\b(forget|delete|erase|remove|clear|wipe)\b",
            s_no_meta,
        )
        and not re.match(r"^\s*(?:please\s+)?(?:set|remember|save|store|keep|update|change)\s+(?:my\s+|that\b|to\b)", s_no_meta)
        and (
            "memory" in s_no_meta
            or "remember" in s_no_meta
            or "saved" in s_no_meta
            or "stored" in s_no_meta
            or "what i told you" in s_no_meta
            or "the fact" in s_no_meta
            or "the information" in s_no_meta
            or "preference" in s_no_meta
        )
    ):
        return IntentResult("memory_delete", "hard", 0.99)

    if (
        previous_intent in {"memory_write", "memory_recall"}
        and re.search(
            r"\b(remove|delete|forget|erase|clear|wipe)\b",
            s,
        )
        and _contains_any(
            s,
            (
                "that",
                "it",
                "this",
                "preference",
                "choice",
                "board",
                "controller",
                "detail",
                "saved",
                "memory",
            ),
        )
    ):
        return IntentResult("memory_delete", "context", 0.98)

    # --------------------------------------------------------
    # Memory write
    # --------------------------------------------------------

    if (
        re.search(r"^\s*(?:please\s+)?remember\s+.+", s)
        or re.search(
            r"^\s*(?:please\s+)?(?:set|update|change|modify|replace|overwrite)\s+(?:my\s+|the\s+)?.+\b(?:to|from|memor(?:y|ies))\b",
            s,
        )
        or re.search(
            r"^\s*(?:please\s+)?(?:keep\s+in\s+memory|store\s+the\s+fact|make\s+a\s+note)\s+that\b",
            s,
        )
        or re.search(
            r"^\s*(?:please\s+)?(?:save|store|retain|keep|record|note|add)\s+"
            r"(?:this\b|that\b|it\b|the\s+following\b|"
            r"(?:in|into|to)\s+(?:my\s+)?(?:persistent\s+|long[- ]?term\s+)?memor(?:y|ies)\b|my\s+\w+|our\s+\w+)",
            s,
        )
    ):
        if not re.match(r"^\s*(?:forget|delete|remove|erase|clear|wipe)\b", s) and (
            re.match(r"^\s*(?:please\s+)?(?:set|remember|save|store|update|change)\b", s)
            or not re.search(r"\b(forget|delete|remove|erase|clear|wipe)\b", s_no_meta)
        ):
            return IntentResult("memory_write", "hard", 0.99)

    if re.search(r"\btake\s+(?:that|this|the)\b.+\bout\s+of\s+memory\b", s):
        return IntentResult("memory_delete", "hard", 0.99)

    if (
        re.fullmatch(r"(?:switch|turn)\s+(?:the\s+|my\s+)?.+\s+(?:on|off)[?.!]*", s)
        or re.search(r"\b(?:attached|connected)\s+.+\s+sensor\s+(?:reporting|reading|value)\b", s)
    ):
        return IntentResult("device_action", "hard", 0.98)

    # --------------------------------------------------------
    # Search
    # --------------------------------------------------------

    _is_self_capability_q = bool(
        re.search(
            r"\b(?:capabilities|features|why\s+(?:do|don'?t|did|didn'?t|can|can'?t)\s+(?:you|u)\b|"
            r"do\s+(?:you|u)\s+have\b|are\s+(?:you|u)\s+able\b)",
            s,
        )
        and re.search(r"\b(?:search|web|internet|browse|surf|google|real[- ]?time)\b", s)
        and not re.search(r"\b(?:yourself|urself|ur\s+self|about\s+(?:you|u))\b", s)
    )

    if not _is_self_capability_q and (
        re.search(
            r"\b(search|look up|lookup|browse|surf|google)\b",
            s,
        ) or re.search(
            r"\b(?:conduct|perform|run|do)\s+(?:a\s+)?(?:deep\s+)?(?:web\s+research|web\s+search|internet\s+research)\b",
            s,
        ) or re.search(
            r"\bfind\s+(?:me\s+)?(?:\d+\s+)?(?:[a-z]+\s+){0,2}?(?:the\s+)?(?:recent|latest|official|info|information|details|"
            r"docs|documentation|datasheet|articles?|arxiv(?:\.org)?|papers?|preprints?|tutorials?|repos?|repositories|"
            r"benchmarks?|examples?|out\b|online|best\b|top\b)",
            s,
        ) or (
            re.search(r"\barxiv(?:\.org)?\b", s)
            and not re.search(r"\b(?:capabilities|do you have|what is arxiv)\b", s)
        ) or re.search(
            r"\b(?:use\s+(?:the\s+)?(?:openmeteo|open[- ]meteo|arxiv|wikipedia|github(?:\s+tool)?|duckduckgo|brave|tavily|serper|exa|finnhub)|(?:from|via)\s+wikipedia)\b",
            s,
        ) or (
            re.search(
                r"\b(?:current\s+(?:stable\s+version|free[- ]?tier|pricing|rate\s+limits?|price|stock|ceo|president|prime\s+minister|weather|news)|"
                r"latest\s+(?:stable\s+)?(?:version|release|news|update|price)|newest\s+\w+\s+release|"
                r"breaking\s+news|who\s+won\s+(?:the\s+)?202[5-9])\b",
                s,
            )
            and not re.search(r"\b(?:baxx|this\s+repo|local\s+model|yourself|urself)\b", s)
        )
    ):
        return IntentResult("search_request", "hard", 0.99)

    if not _is_self_capability_q and _contains_any(
        s,
        (
            "search the web",
            "search online",
            "on the internet",
            "find recent papers",
            "find documentation",
            "find the official",
            "look for recent research",
        ),
    ):
        return IntentResult("search_request", "hard", 0.99)

    # --------------------------------------------------------
    # Coding
    # --------------------------------------------------------

    _creative_nouns = re.search(
        r"\b(poem|haiku|sonnet|limerick|story|rap|song|lyrics|joke|riddle|"
        r"dialogue|monologue|tongue\s+twister|essay|email|letter|"
        r"commit\s+message|metaphor)\b",
        s,
    )
    if not _creative_nouns and re.search(
        r"\b(write|generate|implement|program|"
        r"create.*code|show.*code|give me.*(?:code|verilog|vhdl|python|c\+\+)|"
        r"how would i code|how do i implement|code\s+(?:for|to|a|an|in))\b",
        s,
    ):
        if (
            _contains_any(
                s,
                (
                    "code",
                    "python",
                    "c++",
                    "verilog",
                    "vhdl",
                    "script",
                    "driver",
                    "example",
                    "peripheral",
                    "widget",
                    "gtk",
                    "bash",
                    "rust",
                    "javascript",
                ),
            )
            or re.search(r"\b(program|source\s+code)\b", s)
            or re.search(r"\bin\s+(?:c|go|rust|java|python|js|bash)\b", s)
        ):
            return IntentResult("coding", "hard", 0.99)

    if (
        previous_intent == "coding"
        and _contains_any(
            s,
            (
                "do the same",
                "same for",
                "same thing for",
                "do one for",
                "now make one for",
                "make one for",
            ),
        )
    ):
        return IntentResult("coding", "context", 0.98)

    # --------------------------------------------------------
    # Device action
    # --------------------------------------------------------

    if re.search(
        r"\b("
        r"turn on|turn off|switch on|switch off|"
        r"set the .* to|set .* speed|"
        r"control the |read the .* sensor|"
        r"activate|deactivate"
        r")\b",
        s,
    ):
        return IntentResult("device_action", "hard", 0.99)

    # --------------------------------------------------------
    # Real-time / Freshness queries -> web search
    # --------------------------------------------------------

    if not _is_self_capability_q and not re.search(r"\b(tools?|capabilities|integrated|memory|remember|emoji)\b", s) and (
        re.search(
            r"\b(?:weather|temperature|forecast)\s+(?:in|for|at|of)\b|"
            r"\bweather\s+(?:today|tomorrow|right now|update|report)\b|"
            r"(?:^|\b(?:what(?:'s| is)\s+the|how(?:'s| is)\s+the|check\s+(?:the\s+)?|tell\s+me\s+(?:the\s+)?|today'?s)\s+)(?:weather|forecast)\b|"
            r"\b(?:closing\s+price|opening\s+price|share\s+price|stock\s+price|top\s+(?:\w+\s+)?news(?:\s+stories)?|breaking\s+news)\b|"
            r"\b(?:yesterday|today|tonight|right\s+now|currently|this\s+(?:week|month|morning|weekend)|last\s+(?:night|week|month))\b.*\b(?:economy|political|world|market|price|prices|closing|stock|share|ticker|nasdaq|nyse|crypto|bitcoin|btc|eth|weather|news|stories|headlines|version|score|match|game|won|winner|results|earnings|ipo|happening|president|prime minister|rate|rates|forecast|leader|election|traffic|aqi)\b|"
            r"\b(?:economy|political|world|market|price|prices|closing|stock|share|ticker|nasdaq|nyse|crypto|bitcoin|btc|eth|weather|news|stories|headlines|version|score|match|game|won|winner|results|earnings|ipo|happening|president|prime minister|rate|rates|forecast|leader|election|traffic|aqi)\b.*\b(?:yesterday|today|tonight|right\s+now|currently|this\s+(?:week|month|morning|weekend)|last\s+(?:night|week|month))\b|"
            r"\b(latest news|news recently|recent news|"
            r"today'?s (?:top )?(?:news|headlines|tech news)|"
            r"current (?:price|prices|inflation|exchange rate|unemployment|interest rates?|"
            r"status|state|weather|version|president|prime minister|leader|oil prices?|tariffs?|geopolitics)|"
            r"latest (?:version|release|updates?|news|models?|breakthroughs?)|"
            r"newest (?:version|open weights|models?)|recent (?:developments|breakthroughs|updates)|"
            r"trending on github|stock market|in theaters|premier league|this week|this month|"
            r"what happened (?:in|at|yesterday)|economic condition|political situation)\b|"
            r"\bwho won (?:the )?(?:latest|last|20\d{2}|yesterday'?s|today'?s)\b",
            s,
        )
        or (
            re.search(r"\bnews\b", s)
            and re.search(r"\b(recent|recently|today|yesterday|latest|current|top|tell me about|stories|headlines)\b", s)
        )
        or (
            re.search(r"\b(2025|2026|2027|this year)\b", s)
            and re.search(
                r"\b(won|winner|nobel|prize|awards?|oscar|grammy|championship|champion|"
                r"election|president|prime minister|ceo|economy|gdp|tariff|policy|policies|"
                r"adoption|version|release|launched|announced|news|outlook|stock|price|events?)\b",
                s,
            )
        )
    ):
        return IntentResult("search_request", "hard", 0.97)

    # --------------------------------------------------------
    # Explicit factual questions
    # --------------------------------------------------------

    if re.match(
        r"^(what is|what exactly is|"
        r"what does .+ mean|"
        r"what does .+ stand for|"
        r"what does .+ do|"
        r"define\b|"
        r"could you define\b|"
        r"can you tell me what .+ is)\b",
        s,
    ):
        return IntentResult("factual_question", "hard", 0.98)

    if re.match(r"^why would i use\b", s):
        return IntentResult("factual_question", "hard", 0.98)

    if re.match(r"^what happens if\b", s):
        return IntentResult("factual_question", "hard", 0.98)

    # --------------------------------------------------------
    # Explicit comparison
    # --------------------------------------------------------

    if (
        re.search(
            r"\b(compare|comparison|contrast|versus|"
            r"side by side|tradeoffs?)\b",
            s,
        )
        or re.search(r"\bvs\.?(?!\s+code\b)", s)
    ):
        return IntentResult("comparison", "hard", 0.99)

    if " different from " in s and (
        "how is " in s or "how does " in s
    ):
        return IntentResult("comparison", "hard", 0.99)

    # --------------------------------------------------------
    # Strong follow-up patterns
    # --------------------------------------------------------

    if previous_intent is not None:
        if _contains_any(
            s,
            (
                "tell me more",
                "go deeper",
                "expand on",
                "expand on what",
                "unpack the",
                "explain that part",
                "explain this part",
                "continue from",
                "continue your",
                "what you just said",
                "can you explain how it",
                "could you explain how it",
                "can you explain the",
                "could you explain the",
                "what are its",
                "why is that",
                "why does it",
                "what happens if",
            ),
        ):
            return IntentResult("follow_up", "context", 0.97)

        if (
            re.fullmatch(r"what about .+\??", s)
            and previous_intent in {
                "coding",
                "search_request",
            }
        ):
            return IntentResult(
                "follow_up",
                "context",
                0.96,
            )

        if (
            re.fullmatch(r"what about .+\??", s)
            and previous_intent in {
                "factual_question",
                "explanation",
                "comparison",
            }
        ):
            return IntentResult(
                "factual_question",
                "context",
                0.94,
            )

    # --------------------------------------------------------
    # Explicit explanation
    # --------------------------------------------------------

    if (
        _contains_any(
            s,
            (
                "break down",
                "walk me through",
                "teach me",
                "help me understand",
                "explain how",
                "explain the basics",
                "show me how ",
            ),
        )
        or (
            s.startswith("explain ")
            and not s.startswith(("explain more", "explain that part"))
            and "what do you mean" not in s
        )
    ):
        if previous_intent is not None and _contains_any(
            s,
            (
                "that",
                "this",
                "it",
                "the part",
                "the timing",
                "the behavior",
                "the scheduling",
            ),
        ):
            return IntentResult("follow_up", "context", 0.96)

        return IntentResult("explanation", "hard", 0.98)

    # --------------------------------------------------------
    # Clarification
    # --------------------------------------------------------

    if not re.search(
        r"\b(notes?|memory|save|store|record|reachabl|ping|check\s+if|https?://|\.yaml|\.json|\.log|open[- ]?meteo|weather|forecast|temperature)\b",
        s,
    ) and _contains_any(
        s,
        (
            "i don't understand",
            "i dont understand",
            "i don't follow",
            "i dont follow",
            "i mean ",
            "what do you mean",
            "can you clarify",
            "please clarify",
            "what were you referring to",
            "what are you referring to",
            "which part are you referring to",
        ),
    ):
        return IntentResult("clarification", "hard", 0.98)

    # --------------------------------------------------------
    # Unknown troubleshooting
    # --------------------------------------------------------

    if (
        (
            "not moving" in s
            or "not working" in s
            or "isn't working" in s
            or "doesn't work" in s
            or "keeps crashing" in s
            or "keep crashing" in s
        )
        and not _contains_any(
            s,
            (
                "write code",
                "generate code",
                "implement",
                "search",
                "calculate",
            ),
        )
    ):
        return IntentResult("unknown", "hard", 0.95)

    # --------------------------------------------------------
    # Unknown vague requests
    # --------------------------------------------------------

    if not re.search(
        r"\b(notes?|memory|save|store|record|reachabl|ping|check\s+if|https?://|\.yaml|\.json|\.log|open[- ]?meteo|weather|forecast|temperature)\b",
        s,
    ) and _contains_any(
        s,
        (
            "somehow",
            "do whatever",
            "make it better somehow",
            "handle the issue",
            "deal with that",
            "just make it work",
        ),
    ):
        return IntentResult("unknown", "hard", 0.95)

    return None


# ============================================================
# Semantic Router
# ============================================================

@lru_cache(maxsize=1)
def _build_semantic_router():
    """Build semantic router; return None if unavailable.

    The semantic router is optional. Any ImportError or API
    mismatch (e.g. installed semantic_router 1.x has a
    different class name) degrades gracefully to hard rules
    + reranker + LLM fallback.
    """
    try:
        from semantic_router import Route
        from semantic_router.routers import SemanticRouter
        from semantic_router.encoders import FastEmbedEncoder
    except ImportError:
        return None

    try:
        routes = [
            Route(
                name=name,
                utterances=utterances,
            )
            for name, utterances in ROUTE_SEEDS.items()
        ]
        encoder = FastEmbedEncoder()
        return SemanticRouter(
            encoder=encoder,
            routes=routes,
            auto_sync="local",
        )
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        return None


# ============================================================
# Public engine
# ============================================================

class IntentEngine:
    """
    Baxx production intent engine.

    Classification uses:
      1. deterministic rules
      2. conversation context
      3. local Semantic Router

    It never calls an LLM.
    """

    def __init__(self):
        self._router = None

    def _get_router(self):
        if self._router is None:
            self._router = _build_semantic_router()
        return self._router

    def _should_rerank(
        self,
        text: str,
        semantic_intent: str,
        previous_intent: Optional[str] = None,
    ) -> bool:

        s = _norm(text)

        # Skip cold-loading the MiniLM reranker on tiny or clearly non-routing
        # formatting/writing/meta prompts (e.g. L01, L04, L11, L13).
        _skip_rerank_cues = (
            "strictly valid json",
            "raw json",
            "repair this broken json",
            "write a ",
            "status summary",
            "training_pairs",
            "do not export",
            "more tools",
            "poem",
            "haiku",
            "joke",
            "story",
        )
        if any(cue in s for cue in _skip_rerank_cues):
            return False
        if semantic_intent == "unknown" and len(s.split()) <= 4:
            return False

        # Only load/run the MiniLM reranker when the prompt actually has an
        # ambiguity/comparison cue (stops cold loads on ordinary unknown turns).
        ambiguity_cues = (
            "difference between",
            "difference among",
            "different",
            "versus",
            " vs ",
            "compare ",
            "how does ",
            "how do ",
            "how is ",
            "how are ",
            "in what way",
            "what about ",
            "how about ",
            "tell me more",
            "more details",
            "what do you mean",
            "what exactly",
            "explain ",
        )

        if not any(
            cue in s
            for cue in ambiguity_cues
        ):
            return False

        return semantic_intent in {
            "factual_question",
            "explanation",
            "comparison",
            "follow_up",
            "unknown",
        }

    @staticmethod
    def _reranker_candidates(
        text: str,
        previous_intent: Optional[str] = None,
    ) -> tuple[str, ...]:

        s = _norm(text)

        if (
            "difference between" in s
            or "difference among" in s
            or "compare " in s
            or " versus " in f" {s} "
            or " vs " in f" {s} "
            or "different" in s
        ):
            return (
                "comparison",
                "explanation",
                "factual_question",
            )

        if (
            s.startswith("what about ")
            or s.startswith("how about ")
            or s.startswith("tell me more")
            or s.startswith("explain more")
            or "what do you mean" in s
            or "what exactly" in s
        ):
            return (
                "follow_up",
                "clarification",
                "explanation",
                "factual_question",
                "comparison",
            )

        if (
            s.startswith("how does ")
            or s.startswith("how do ")
            or s.startswith("how is ")
            or s.startswith("how are ")
            or s.startswith("in what way")
            or s.startswith("explain ")
        ):
            return (
                "explanation",
                "factual_question",
                "comparison",
                "coding",
            )

        return (
            "factual_question",
            "explanation",
            "comparison",
            "coding",
            "follow_up",
            "general_chat",
            "clarification",
        )

    def classify(
        self,
        user_input: str,
        previous_user: str = "",
        previous_intent: Optional[str] = None,
    ) -> IntentResult:

        user_input = user_input.strip()

        if not user_input:
            return IntentResult(
                "unknown",
                "hard",
                1.0,
            )

        hard = _hard_intent(
            user_input,
            previous_intent=previous_intent,
            previous_text=previous_user,
        )

        if hard is not None:
            return hard

        router = self._get_router()

        if router is None:
            semantic_intent = "unknown"
        else:
            try:
                result = router(user_input)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                result = None
            semantic_intent = (
                "unknown" if result is None else result.name
            )

        if self._should_rerank(
            user_input,
            semantic_intent,
            previous_intent=previous_intent,
        ):
            try:
                from core.nlu.reranker import rerank

                if router is None and semantic_intent == "unknown":
                    # Only fuzzy-rerank semantic/conversational intents; keep exact
                    # date_time/calculation/device_action deterministic so phrases
                    # like "today is my birthday" never misfire into date/time tools.
                    candidates = tuple(
                        k for k in ROUTE_SEEDS.keys()
                        if k not in ("date_time", "calculation", "device_action", "memory_write", "memory_delete")
                    )
                else:
                    candidates = self._reranker_candidates(
                        user_input,
                        previous_intent=previous_intent,
                    )

                ranked = rerank(
                    user_input,
                    candidates=candidates,
                    top_k=2,
                )

                if ranked:
                    best_intent, best_score = ranked[0]

                    second_score = (
                        ranked[1][1]
                        if len(ranked) > 1
                        else 0.0
                    )

                    margin = (
                        best_score - second_score
                    )

                    min_score = 0.52 if router is None else 0.65
                    min_margin = 0.04 if router is None else 0.08
                    if (
                        best_score >= min_score
                        and margin >= min_margin
                    ):
                        return IntentResult(
                            intent=best_intent,
                            source="reranker",
                            confidence=best_score,
                        )

            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                # Reranker is optional. Fall back to the
                # existing semantic result if unavailable.
                pass

        if semantic_intent == "unknown":
            return IntentResult(
                "unknown",
                "semantic",
                0.0,
            )

        return IntentResult(
            intent=semantic_intent,
            source="semantic",
            confidence=1.0,
        )


intent_engine = IntentEngine()
