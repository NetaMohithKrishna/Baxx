from __future__ import annotations

import re
from typing import Optional

from .models import IntentResult, _contains_any, _has_versus, _looks_like_expression


def _hard_intent_actions(
    s: str,
    text: str,
    previous_intent: Optional[str] = None,
    previous_text: str = "",
) -> Optional[IntentResult]:
    s_no_meta = re.sub(r'["“]no\s+matching\s+memory\s+found["”]', " ", s)
    s_no_meta = re.sub(r"—\s*no\s+stale\b.*$", "", s_no_meta).strip()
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
        ) or re.search(
            r"\b(?:fact[- ]?check|verify\s+(?:with|from)\s+(?:authoritative|official|primary)|"
            r"primary[- ]?source\s+doc(?:s|umentation)?|exchange\s+rate|"
            r"(?:github\s+)?(?:repo(?:sitory)?\s+)?star\s+count)\b",
            s,
        ) or (
            re.search(r"\b(?:summarize|extract)\b", s)
            and re.search(r"https?://\S+", s)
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
            if re.search(
                r"\b(?:give|list|show|write)\s+(?:me\s+)?\d+\s+[\w\s-]{0,45}\b(?:tips|ideas|tricks|advice|examples|checks|cases|pitfalls)\b",
                s,
            ):
                return None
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
        if re.search(
            r"\b(?:with\s+(?:sources?|docs?|links?|urls?|citations?)"
            r"|citing\s+(?:official\s+)?(?:docs?|sources?|standards?)"
            r"|(?:credible|primary|authoritative)\s+sources?)\b",
            s,
        ):
            return IntentResult("search_request", "hard", 0.99)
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
