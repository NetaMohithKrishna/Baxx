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

