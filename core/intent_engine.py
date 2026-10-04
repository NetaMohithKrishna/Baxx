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
    return " ".join(text.lower().strip().split())


def _contains_any(text: str, phrases: tuple[str, ...]) -> bool:
    return any(p in text for p in phrases)


def _looks_like_expression(text: str) -> bool:
    return bool(
        re.fullmatch(
            r"[\d\s()+\-*/%.×÷]+",
            text,
        )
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

    # --------------------------------------------------------
    # Greeting / thanks
    # --------------------------------------------------------

    if re.fullmatch(r"(hi|hello|hey)( baxx)?[!.?]?", s):
        return IntentResult("greeting", "hard", 0.99)

    if (
        re.search(r"\bthanks\b|\bthank you\b", s)
        or "much appreciated" in s
        or "i appreciate" in s
    ):
        return IntentResult("thanks", "hard", 0.99)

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

    if re.search(
        r"\b\d+\s*(times|plus|minus|divided by|multiplied by|modulo)\s*\d+\b",
        s,
    ):
        return IntentResult("calculation", "hard", 0.99)

    # --------------------------------------------------------
    # Date / time
    # --------------------------------------------------------

    if _contains_any(
        s,
        (
            "what time",
            "current time",
            "clock showing",
            "what date",
            "today's date",
            "what day is today",
            "current date",
            "day and date",
        ),
    ):
        return IntentResult("date_time", "hard", 0.99)

    # --------------------------------------------------------
    # Explicit memory recall
    # --------------------------------------------------------

    if (
        re.match(
            r"^(what do you remember|"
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
    ):
        return IntentResult("memory_recall", "hard", 0.99)

    if "remind me" in s:
        return IntentResult("memory_recall", "hard", 0.98)

    # --------------------------------------------------------
    # Memory delete
    # --------------------------------------------------------

    if (
        re.search(
            r"\b(forget|delete|erase|remove|clear|wipe)\b",
            s,
        )
        and (
            "memory" in s
            or "remember" in s
            or "saved" in s
            or "stored" in s
            or "what i told you" in s
            or "the fact" in s
            or "the information" in s
            or "preference" in s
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

    if re.search(
        r"\b(remember|save|store|retain|keep|record|note|add)\b",
        s,
    ):
        if not re.search(
            r"\b(forget|delete|remove|erase|clear|wipe)\b",
            s,
        ):
            return IntentResult("memory_write", "hard", 0.99)

    # --------------------------------------------------------
    # Search
    # --------------------------------------------------------

    if re.search(
        r"\b(search|find|look up|lookup|browse|google)\b",
        s,
    ):
        return IntentResult("search_request", "hard", 0.99)

    if _contains_any(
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

    if re.search(
        r"\b(write|generate|implement|program|code|"
        r"create.*code|show.*code|"
        r"how would i code|how do i implement)\b",
        s,
    ):
        if _contains_any(
            s,
            (
                "code",
                "python",
                "c++",
                "verilog",
                "vhdl",
                "program",
                "script",
                "driver",
                "source",
                "example",
                "peripheral",
            ),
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

    if re.search(
        r"\b(compare|comparison|contrast|versus|vs\.?|"
        r"side by side|tradeoffs?)\b",
        s,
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

    if _contains_any(
        s,
        (
            "break down",
            "walk me through",
            "teach me",
            "help me understand",
            "explain how",
            "explain the basics",
        ),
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

    if _contains_any(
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

    if _contains_any(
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
    from semantic_router import Route
    from semantic_router.routers import SemanticRouter
    from semantic_router.encoders import FastEmbedEncoder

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

        result = self._get_router()(user_input)

        if result is None:
            return IntentResult(
                "unknown",
                "semantic",
                0.0,
            )

        return IntentResult(
            intent=result.name,
            source="semantic",
            confidence=1.0,
        )


intent_engine = IntentEngine()
