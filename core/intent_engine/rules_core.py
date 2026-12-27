from __future__ import annotations

import re
from typing import Optional

from .models import IntentResult, _contains_any, _has_versus, _looks_like_expression, _norm


def _hard_intent_core(
    s: str,
    text: str,
    previous_intent: Optional[str] = None,
    previous_text: str = "",
) -> Optional[IntentResult]:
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


    return None
