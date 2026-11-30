import re

from core.facts import get_direct_answer
from core.intent_engine import IntentEngine


class Router:

    def __init__(self):
        self.intent_engine = IntentEngine()

    def route(
        self,
        text: str,
        previous_user: str = "",
        previous_intent: str | None = None,
    ):
        text = text.strip()

        if not text:
            return "empty", None

        lower = text.lower()

        # --------------------------------------------------
        # Trusted deterministic facts
        # --------------------------------------------------
        direct_answer = get_direct_answer(text)

        if direct_answer:
            return "respond", {
                "text": direct_answer,
                "intent": "factual_question",
            }

        # --------------------------------------------------
        # Fixed responses
        # --------------------------------------------------
        greetings = {
            "hi",
            "hello",
            "hey",
            "hi baxx",
            "hello baxx",
            "hey baxx",
        }

        if lower in greetings:
            return "respond", {
                "text": "Hello! How can I help you?",
                "intent": "greeting",
            }

        if lower in {
            "thanks",
            "thank you",
            "thanks baxx",
            "thank you baxx",
        }:
            return "respond", {
                "text": "You're welcome.",
                "intent": "thanks",
            }

        if lower in {
            "who are you",
            "who are you?",
            "what are you",
            "what are you?",
        }:
            return "respond", {
                "text": "I'm Baxx, your local AI assistant.",
                "intent": "general_chat",
            }

        capabilities_patterns = (
            r"^what tools do you have\??$",
            r"^what tools (?:do you|can i) use\??$",
            r"^what are your tools\??$",
            r"^list (?:your )?tools\??$",
            r"^what capabilities do you have\??$",
            r"^what are your capabilities\??$",
            r"^list (?:your )?capabilities\??$",
            r"^what can you do\??$",
            r"^what can baxx do\??$",
        )

        if any(re.search(pat, lower) for pat in capabilities_patterns):
            capabilities_text = (
                "I have the following built-in capabilities and tools:\n"
                "• Calculator: math calculations and expressions\n"
                "• Date & Time: current time and calendar date\n"
                "• Memory: remember, recall, and forget information\n"
                "• Hardware Facts: knowledge on ESP32, LoRa, STM32\n"
                "• Planner: multi-step compound intent planning (/plan)\n"
                "• Agents: autonomous coding feedback loop (/agents)\n"
                "• Research: iterative local deep research (/research)\n"
                "• Obsidian: personal markdown notes & daily journal (/obsidian)\n"
                "• Local RAG: local SQLite vector database & document search (/rag)\n"
                "Use /tools to view registered capabilities and /status for system state."
            )
            return "respond", {
                "text": capabilities_text,
                "intent": "factual_question",
            }

        # --------------------------------------------------
        # Obsidian & Local RAG deterministic patterns
        # --------------------------------------------------
        if re.match(r"^(?:list|show|view) (?:my )?(?:obsidian )?notes\??$", lower):
            return "obsidian_list", {
                "intent": "obsidian_list",
                "source": "hard",
                "confidence": 1.0,
            }

        read_note_match = re.match(r"^read (?:my )?(?:obsidian )?note (?:titled |called )?['\"]?([^'\"]+)['\"]?\??$", lower)
        if read_note_match:
            note_name = read_note_match.group(1).strip()
            return "obsidian_read", {
                "intent": "obsidian_read",
                "note": note_name,
                "source": "hard",
                "confidence": 1.0,
            }

        rag_search_match = re.match(r"^(?:search|query) (?:my )?(?:knowledge base|local database|rag|documents) (?:for |about )?['\"]?([^'\"]+)['\"]?\??$", lower)
        if rag_search_match:
            q = rag_search_match.group(1).strip()
            return "rag_query", {
                "intent": "rag_query",
                "query": q,
                "source": "hard",
                "confidence": 1.0,
            }

        # --------------------------------------------------
        # Deterministic date/time aliases
        # --------------------------------------------------

        time_patterns = (
            r"^what time is it\??$",
            r"^what'?s the time\??$",
            r"^what is the time\??$",
            r"^current time\??$",
            r"^tell me the time\??$",
            r"^time now\??$",
            r"^time right now\??$",
            r"^(?:current )?time and date\??$",
            r"^(?:current )?date and time\??$",
        )

        date_patterns = (
            r"^what'?s today'?s date\??$",
            r"^what'?s today date\??$",
            r"^what is today'?s date\??$",
            r"^what is today date\??$",
            r"^what date is it\??$",
            r"^what day is today\??$",
            r"^what day is it\??$",
            r"^what year is this\??$",
            r"^what year is it\??$",
            r"^what month is it\??$",
            r"^what month is this\??$",
            r"^today'?s date\??$",
            r"^today date\??$",
            r"^date today\??$",
            r"^current date\??$",
            r"^tell me today'?s date\??$",
            r"^today\??$",
        )

        if any(
            re.search(pattern, lower)
            for pattern in time_patterns
        ):
            return "time", {
                "intent": "date_time",
                "source": "hard",
                "confidence": 1.0,
            }

        if any(
            re.search(pattern, lower)
            for pattern in date_patterns
        ):
            return "date", {
                "intent": "date_time",
                "source": "hard",
                "confidence": 1.0,
            }

        # --------------------------------------------------
        # Deep research requests
        # --------------------------------------------------

        deep_research_patterns = (
            r"\bdeep research\b",
            r"\bin[- ]depth research\b",
            r"\bdeep dive\b",
            r"\bcomprehensive research\b",
            r"\bthorough research\b",
            r"\bexhaustive research\b",
            r"\bcomprehensive investigation\b",
            r"\bthorough investigation\b",
            r"\bliterature review\b",
            r"\bsystematic review\b",
            r"\binvestigate thoroughly\b",
        )

        if any(
            re.search(
                pattern,
                lower,
            )
            for pattern in deep_research_patterns
        ):
            return "llm", {
                "intent": "search_request",
                "source": "hard",
                "confidence": 1.0,
                "research_depth": "deep",
            }

        # --------------------------------------------------
        # Explicit research / search requests
        # --------------------------------------------------

        research_patterns = (
            r"^research\b",
            r"^search\b",
            r"^look up\b",
            r"^lookup\b",
            r"^find information about\b",
            r"^investigate\b",
        )

        if any(
            re.search(
                pattern,
                lower,
            )
            for pattern in research_patterns
        ):
            return "llm", {
                "intent": "search_request",
                "source": "hard",
                "confidence": 1.0,
                "research_depth": "normal",
            }

        # --------------------------------------------------
        # Intent engine
        # --------------------------------------------------
        result = self.intent_engine.classify(
            text,
            previous_user=previous_user,
            previous_intent=previous_intent,
        )

        intent = result.intent

        # --------------------------------------------------
        # Date/time
        # --------------------------------------------------
        if intent == "date_time":

            if self._looks_like_date(text):
                return "date", {
                    "intent": intent,
                }

            return "time", {
                "intent": intent,
            }

        # --------------------------------------------------
        # Calculation
        # --------------------------------------------------
        if intent == "calculation":

            expression = self._normalize_math(text)

            # Strip conversational prefixes before math check.
            # 'what is 100 / 4' -> '100 / 4', "what's 2 + 3" -> '2 + 3'.
            # _is_math() below still gates, so 'what is an esp32' -> 'an esp32' fails.
            expression = re.sub(
                r"^\s*(what\s+is|what'?s|how\s+much\s+is)\s+",
                "",
                expression,
                flags=re.IGNORECASE,
            )

            if self._is_math(expression):
                return "calculator", {
                    "expression": expression,
                    "intent": intent,
                }

            return "llm", {
                "intent": intent,
                "source": result.source,
                "confidence": result.confidence,
            }

        # --------------------------------------------------
        # Memory recall
        # --------------------------------------------------
        if intent == "memory_recall":
            return "memory_recall", {
                "intent": intent,
                "source": result.source,
                "confidence": result.confidence,
            }

        # --------------------------------------------------
        # Memory writes
        # --------------------------------------------------
        if intent == "memory_write":
            return "memory_write", {
                "intent": intent,
                "source": result.source,
                "confidence": result.confidence,
            }

        # --------------------------------------------------
        # Memory deletes
        # --------------------------------------------------
        if intent == "memory_delete":
            return "memory_delete", {
                "intent": intent,
                "source": result.source,
                "confidence": result.confidence,
            }

        # --------------------------------------------------
        # Everything else currently requiring generation
        # --------------------------------------------------
        return "llm", {
            "intent": intent,
            "source": result.source,
            "confidence": result.confidence,
        }

    # ------------------------------------------------------
    # Date detection
    # ------------------------------------------------------

    def _looks_like_date(self, text: str) -> bool:

        lower = text.lower()

        date_patterns = (
            r"\bwhat(?:'s| is)? today's date\b",
            r"\bwhat(?:'s| is)? todays date\b",
            r"\bcurrent date\b",
            r"\bwhat date is it\b",
            r"\bwhat day is it\b",
            r"\bwhat day is today\b",
            r"\bwhat year is (?:it|this)\b",
            r"\bwhat month is (?:it|this)\b",
            r"\btoday's date\b",
            r"\btodays date\b",
            r"\bdate\b",
            r"\bday\b",
            r"\btoday\b",
            r"\byear\b",
            r"\bmonth\b",
        )

        return any(
            re.search(pattern, lower)
            for pattern in date_patterns
        )

    # ------------------------------------------------------
    # Math normalization
    # ------------------------------------------------------

    def _normalize_math(self, text: str) -> str:

        expression = text

        replacements = {
            "×": "*",
            "✕": "*",
            "✖": "*",
            "÷": "/",
            "−": "-",
            "–": "-",
            "—": "-",
        }

        for old, new in replacements.items():
            expression = expression.replace(old, new)

        replacements = (
            (r"\bmultiplied\s+by\b", "*"),
            (r"\bmultiply\s+by\b", "*"),
            (r"\btimes\b", "*"),
            (r"\bdivided\s+by\b", "/"),
            (r"\bdivide\s+by\b", "/"),
            (r"\bplus\b", "+"),
            (r"\bminus\b", "-"),
            (r"\^", "**"),
        )

        for pattern, replacement in replacements:
            expression = re.sub(
                pattern,
                replacement,
                expression,
                flags=re.IGNORECASE,
            )

        expression = re.sub(
            r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(\d+(?:\.\d+)?)",
            r"((\1 / 100) * \2)",
            expression,
            flags=re.IGNORECASE,
        )

        expression = re.sub(
            r"\bsqrt\s*\(\s*([^()]+)\s*\)",
            r"((\1)**0.5)",
            expression,
            flags=re.IGNORECASE,
        )

        expression = re.sub(
            r"^\s*(calculate|compute|solve)\s+",
            "",
            expression,
            flags=re.IGNORECASE,
        )

        expression = re.sub(
            r"^\s*what(?:'s| is)\s+",
            "",
            expression,
            flags=re.IGNORECASE,
        )

        expression = expression.replace("?", "")

        expression = re.sub(
            r"\s+",
            " ",
            expression,
        ).strip()

        return expression

    def _is_math(self, expression: str) -> bool:

        if not re.search(r"\d", expression):
            return False

        if not re.search(
            r"[+\-*/^]",
            expression,
        ):
            return False

        return bool(
            re.fullmatch(
                r"[0-9\s.+\-*/()eE^]+",
                expression,
            )
        )


if __name__ == "__main__":

    router = Router()

    tests = [
        ("hi", "", None),
        ("what time is it", "", None),
        ("what's today's date", "", None),
        ("25 × 37", "", None),
        ("what is an ESP32?", "", None),
        ("remember that my robot uses LoRa", "", None),
        (
            "forget that",
            "remember that my robot uses LoRa",
            "memory_write",
        ),
        ("write C code for UART", "", None),
        (
            "what about SPI?",
            "write C code for UART",
            "coding",
        ),
    ]

    print("===== ROUTER TEST =====")

    for text, previous_user, previous_intent in tests:

        route, data = router.route(
            text,
            previous_user=previous_user,
            previous_intent=previous_intent,
        )

        print(
            f"{text!r:50} -> "
            f"{route:15} {data}"
        )
