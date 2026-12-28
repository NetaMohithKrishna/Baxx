from __future__ import annotations

import re
from typing import Optional

from .models import IntentResult, _contains_any, _has_versus, _looks_like_expression


def _hard_intent_domain(
    s: str,
    text: str,
    previous_intent: Optional[str] = None,
    previous_text: str = "",
) -> Optional[IntentResult]:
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
        if re.search(
            r"\b(?:with\s+(?:sources?|docs?|links?|urls?|citations?)"
            r"|citing\s+(?:official\s+)?(?:docs?|sources?|standards?)"
            r"|(?:credible|primary|authoritative)\s+sources?)\b",
            s,
        ):
            return IntentResult("search_request", "hard", 0.99)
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


    return None
