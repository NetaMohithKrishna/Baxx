import re

from hybrid_benchmark import classify, hard_intent


# ------------------------------------------------------------
# Helpers
# ------------------------------------------------------------

def norm(text):
    return " ".join(text.lower().strip().split())


def has_any(text, phrases):
    return any(p in text for p in phrases)


# ------------------------------------------------------------
# Context-aware classifier
# ------------------------------------------------------------

def context_classify(router, text, previous_text="", previous_intent=None):
    s = norm(text)

    # ========================================================
    # A. Explicit current-intent signals
    #    These override inherited context.
    # ========================================================

    # Clarification
    if has_any(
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
            "what was that referring to",
            "which part are you referring to",
        ),
    ):
        return "clarification", "context-explicit"

    # Comparison
    if re.search(
        r"\b(compare|contrast|versus|vs\.?|side by side|tradeoffs?)\b",
        s,
    ):
        return "comparison", "context-explicit"

    if (
        "how is " in s
        and " different from " in s
    ):
        return "comparison", "context-explicit"

    if "which one" in s and any(
        word in s for word in (
            "better",
            "faster",
            "cheaper",
            "lower",
            "higher",
            "smaller",
        )
    ):
        return "comparison", "context-explicit"

    # Factual definition / identity questions
    if re.match(
        r"^(what is|what exactly is|"
        r"what does .* mean|"
        r"what does .* do|"
        r"what does .* stand for|"
        r"define\b|"
        r"could you define\b|"
        r"can you tell me what .* is)",
        s,
    ):
        return "factual_question", "context-explicit"

    # Clear explanation with no contextual reference.
    clear_explanation = (
        s.startswith("explain ")
        or s.startswith("teach me ")
        or s.startswith("help me understand ")
        or s.startswith("walk me through ")
    )

    # If it explicitly refers to something previous, it is a follow-up.
    contextual_reference = has_any(
        s,
        (
            "it ",
            "that ",
            "this ",
            "that part",
            "this part",
            "the part",
            "what you just said",
            "your previous",
            "the previous",
        ),
    )

    if clear_explanation and contextual_reference and previous_intent is not None:
        return "follow_up", "context-reference"

    if clear_explanation:
        return "explanation", "context-explicit"

    # ========================================================
    # B. Context inheritance
    # ========================================================

    if previous_intent is not None:

        # ----------------------------------------------------
        # "do the same / same for / do one for"
        # ----------------------------------------------------
        if has_any(
            s,
            (
                "do the same",
                "do that again",
                "same for",
                "same thing for",
                "do one for",
                "make it ",
            ),
        ):
            return previous_intent, "context-inherit"

        # ----------------------------------------------------
        # "what about X?"
        #
        # New factual question for normal discussion.
        # Continue an operational task for search/coding/device.
        # ----------------------------------------------------
        if re.fullmatch(r"what about .+[?.]?", s):
            if previous_intent in {
                "search_request",
                "coding",
                "device_action",
                "calculation",
                "date_time",
            }:
                # Coding/device can continue the task; search can
                # continue searching; calculation/date_time remain
                # task-oriented.
                if previous_intent == "coding":
                    return "follow_up", "context-inherit"

                return previous_intent, "context-inherit"

            return "factual_question", "context-new-topic"

        # ----------------------------------------------------
        # "what about the other/second part?"
        # ----------------------------------------------------
        if has_any(
            s,
            (
                "what about the other",
                "what about the second",
                "what about the other part",
                "what about this part",
            ),
        ):
            return "follow_up", "context-inherit"

        # ----------------------------------------------------
        # "tell me more / go deeper / explain that part"
        # ----------------------------------------------------
        if has_any(
            s,
            (
                "tell me more",
                "go deeper",
                "expand on",
                "explain that part",
                "explain this part",
                "explain the part",
                "continue from",
                "continue your",
                "elaborate on",
            ),
        ):
            return "follow_up", "context-inherit"

        # ----------------------------------------------------
        # "why / how" questions about previous topic
        # ----------------------------------------------------
        if contextual_reference and has_any(
            s,
            (
                "why",
                "how",
                "what happens",
                "what happens if",
            ),
        ):
            return "follow_up", "context-reference"

        # ----------------------------------------------------
        # Memory deletion by reference
        # ----------------------------------------------------
        if (
            previous_intent == "memory_write"
            and has_any(
                s,
                (
                    "remove that",
                    "delete that",
                    "forget that",
                    "erase that",
                    "remove it",
                    "delete it",
                    "forget it",
                ),
            )
        ):
            return "memory_delete", "context-inherit"

    # ========================================================
    # C. Special ambiguous cases
    # ========================================================

    # An operational problem is not automatically coding.
    if (
        ("why does" in s or "why is" in s)
        and (
            "code" in s
            or "crash" in s
            or "not moving" in s
        )
        and not has_any(
            s,
            (
                "write code",
                "generate code",
                "implement",
                "show me code",
            ),
        )
    ):
        return "unknown", "context-safe"

    # Casual-chat expressions should not become memory recall.
    if has_any(
        s,
        (
            "anything interesting",
            "something interesting",
            "something surprising",
            "something fun",
            "just killing time",
            "i'm bored",
            "im bored",
        ),
    ):
        return "general_chat", "context-explicit"

    # ========================================================
    # D. Existing hybrid classifier
    # ========================================================

    predicted, source = classify(router, text)

    return predicted, source
