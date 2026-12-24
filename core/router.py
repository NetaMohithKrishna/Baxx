import re

from core.facts import BAXX_CAPABILITIES_INFO, get_direct_answer, is_capabilities_query, is_live_status_query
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
        text = text.replace("\x00", "").strip().strip('"“”').strip()
        if len(text) >= 2 and text[0] in ("'", "‘") and text[-1] in ("'", "’"):
            text = text[1:-1].strip()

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

        lower_clean = re.sub(r"[!.?,]+$", "", lower).strip()
        if lower_clean in greetings:
            return "respond", {
                "text": "Hello! How can I help you?",
                "intent": "greeting",
            }

        if lower_clean in {
            "thanks",
            "thank you",
            "thanks baxx",
            "thank you baxx",
        }:
            return "respond", {
                "text": "You're welcome.",
                "intent": "thanks",
            }

        if lower_clean in {
            "who are you",
            "what are you",
            "what is your name",
            "what's your name",
            "whats your name",
        }:
            return "respond", {
                "text": "I'm Baxx, your local AI assistant.",
                "intent": "general_chat",
            }

        if is_capabilities_query(text) or is_live_status_query(text):
            return "respond", {
                "text": BAXX_CAPABILITIES_INFO,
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
            r"^what is today'?s day(?: and time)?\??$",
            r"^what is today'?s date and time\??$",
            r"^today'?s day\??$",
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

        if (
            any(re.search(pattern, lower) for pattern in research_patterns)
            or (
                re.search(
                    r"\b(?:current\s+(?:stable\s+version|free[- ]?tier|pricing|rate\s+limits?|price|stock|ceo|president|prime\s+minister|weather|news)|"
                    r"latest\s+(?:stable\s+)?(?:version|release|news|update|price)|"
                    r"breaking\s+news|right\s+now\s+(?:news|weather|price)|"
                    r"who\s+won\s+(?:the\s+)?202[5-9])\b",
                    lower,
                )
                and not re.search(r"\b(?:baxx|this\s+repo|local\s+model|yourself|urself)\b", lower)
            )
        ):
            return "llm", {
                "intent": "search_request",
                "source": "hard",
                "confidence": 1.0,
                "research_depth": "normal",
            }

        # --------------------------------------------------
        # Provenance / meta-execution follow-ups
        # Never hijack provenance questions ("did you use internet?") into web search
        # --------------------------------------------------
        if self._is_provenance_followup(lower):
            return "llm", {
                "intent": "general_chat",
                "source": "hard",
                "confidence": 1.0,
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
        if re.match(r"^\s*recall\s+.+\s+from\s+(?:persistent\s+|long[- ]?term\s+)?memor(?:y|ies)\s*\??\s*$", lower):
            return "memory_recall", {
                "intent": "memory_recall",
                "source": "hard",
                "confidence": 0.99,
            }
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

    @staticmethod
    def _is_provenance_followup(lower: str) -> bool:
        """Return True for meta questions about how Baxx produced or fetched a prior turn."""
        norm = re.sub(r"\bu\b", "you", re.sub(r"\s+", " ", (lower or "").strip()))
        norm = re.sub(r"\bur\b", "your", norm)
        patterns = (
            r"^did you (?:even |actually )?(?:use|check|browse|search|fetch|access|read|get)\b.*\b(?:internet|web|web search|search|browser|url|github|online|sources?|report(?:ed)?)\b",
            r"^how did you (?:get|find|know|retrieve|fetch|obtain|generate|produce)\b",
            r"^where did you (?:get|find|read|see|pull)\b",
            r"^are (?:the )?(?:results|report|details|info) ready\??$",
        )
        return any(re.search(pat, norm) for pat in patterns)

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
        from core.nlu.normalizer import normalize_math

        expression = normalize_math(text)
        expression = re.sub(
            r"^\s*(calculate|compute|solve|work\s+out)\s+",
            "",
            expression,
            flags=re.IGNORECASE,
        )
        expression = re.sub(
            r"^\s*(what(?:'s|\s+is)|how\s+much\s+is)\s+",
            "",
            expression,
            flags=re.IGNORECASE,
        )
        expression = expression.replace("?", "")
        return re.sub(r"\s+", " ", expression).strip()

    def _is_math(self, expression: str) -> bool:

        if not re.search(r"\d", expression):
            return False

        if re.search(r"%\s*$", expression):
            return False

        if not re.search(
            r"[+\-*/^%]",
            expression,
        ):
            return False

        return bool(
            re.fullmatch(
                r"[0-9\s.+\-*/%()eE^]+",
                expression,
            )
        )

    def route_structured(
        self,
        text: str,
        previous_user: str = "",
        previous_intent: str | None = None,
    ):
        """Return a Pydantic-validated RouterResult for `text`."""
        from core.contracts import RouterResult

        route, data = self.route(
            text,
            previous_user=previous_user,
            previous_intent=previous_intent,
        )
        payload = dict(data) if isinstance(data, dict) else {}
        payload["route"] = route
        return RouterResult.model_validate(payload)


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
