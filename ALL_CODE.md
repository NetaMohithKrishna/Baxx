# Baxx project source — 82 files

## Table of contents

  1. `baxx.py`
  2. `core/__init__.py`
  3. `core/activation/__init__.py`
  4. `core/activation/manager.py`
  5. `core/activation/models.py`
  6. `core/agents/__init__.py`
  7. `core/agents/aider_backend.py`
  8. `core/agents/base.py`
  9. `core/agents/gateway.py`
 10. `core/agents/miniswe_backend.py`
 11. `core/agents/orchestrator.py`
 12. `core/agents/test_runner.py`
 13. `core/compute/__init__.py`
 14. `core/compute/backends/__init__.py`
 15. `core/compute/backends/cpu.py`
 16. `core/compute/backends/llama_cpp.py`
 17. `core/compute/backends/pytorch.py`
 18. `core/compute/capabilities.py`
 19. `core/compute/manager.py`
 20. `core/compute/policy.py`
 21. `core/compute/types.py`
 22. `core/config.py`
 23. `core/conversation.py`
 24. `core/facts.py`
 25. `core/integration/__init__.py`
 26. `core/integration/manager.py`
 27. `core/integration/models.py`
 28. `core/integration/registry.py`
 29. `core/integration/test_manager.py`
 30. `core/integration/test_registry.py`
 31. `core/intent_engine.py`
 32. `core/llm.py`
 33. `core/management/__init__.py`
 34. `core/management/lifecycle.py`
 35. `core/management/manager.py`
 36. `core/management/manifest.py`
 37. `core/management/packages.py`
 38. `core/memory.py`
 39. `core/nlu/bir.py`
 40. `core/nlu/canonicalizer.py`
 41. `core/nlu/duckling_layer.py`
 42. `core/nlu/normalizer.py`
 43. `core/nlu/reranker.py`
 44. `core/nlu/spacy_layer.py`
 45. `core/planner/planner.py`
 46. `core/planner/validator.py`
 47. `core/research/__init__.py`
 48. `core/research/cache.py`
 49. `core/research/compressor.py`
 50. `core/research/deep_research.py`
 51. `core/research/evidence.py`
 52. `core/research/extractor.py`
 53. `core/research/fetcher.py`
 54. `core/research/grounding.py`
 55. `core/research/hybrid_client.py`
 56. `core/research/hybrid_pipeline.py`
 57. `core/research/manager.py`
 58. `core/research/policy.py`
 59. `core/research/ranker.py`
 60. `core/research/retrieved_verifier.py`
 61. `core/research/storm_planner.py`
 62. `core/research/synthesizer.py`
 63. `core/research/types.py`
 64. `core/research/verifier.py`
 65. `core/research/web.py`
 66. `core/resources/__init__.py`
 67. `core/resources/adapters.py`
 68. `core/resources/builtins.py`
 69. `core/resources/capabilities.py`
 70. `core/resources/llama.py`
 71. `core/resources/manager.py`
 72. `core/resources/models.py`
 73. `core/resources/registry.py`
 74. `core/resources/test_builtins.py`
 75. `core/router.py`
 76. `core/runtime.py`
 77. `core/subsystem_commands.py`
 78. `core/telemetry.py`
 79. `services/research_service.py`
 80. `services/storm_planner_worker.py`
 81. `tools/calculator.py`
 82. `tools/date_time.py`

---


## `baxx.py`

```python
from pathlib import Path
import re

from core.config import (
    APP_NAME,
    APP_VERSION,
    SYSTEM_PROMPT_FILE,
)
from core.conversation import Conversation
from core.llm import LLM, LLMError
from core.memory import Memory
from core.router import Router
from core.facts import get_direct_answer
from core.nlu.canonicalizer import Canonicalizer
from core.runtime import LLMRuntime
from core.telemetry import telemetry
from core.management.manager import ManagementManager
from core.config import MEMORY_ENABLED
from core.facts import get_reference
from tools.calculator import calculate, format_result, CalculatorError
from tools.date_time import get_time, get_date


DEFAULT_SYSTEM_PROMPT = (
    "You are Baxx, a concise local AI assistant. "
    "Answer directly and accurately. "
    "By default, answer in 1-2 sentences and about 35 words or fewer. Do not show a word count or add labels such as '(35 words)'. "
    "Use memory only for facts explicitly provided. "
    "Do not invent hardware capabilities or facts. "
    "Give more detail only when the user asks for it."
)


class Baxx:

    def __init__(self):

        self.router = Router()
        self.canonicalizer = Canonicalizer()
        self.memory = Memory()

        self.conversation = Conversation(
            max_turns=2,
            max_chars=3000,
            system_prompt="",
        )

        self.runtime = LLMRuntime(
            threads=6,
            context_size=2048,
        )

        self.llm = LLM()

        self.system_prompt = (
            "You are Baxx. "
            "Answer accurately and concisely. "
            "Use provided memory only when relevant. "
            "Do not invent hardware facts or specifications. "
            "For hardware families with multiple variants, "
            "do not assume a CPU core, clock speed, memory, storage, "
            "or peripheral unless the variant is known. "
            "When uncertain, state the general fact instead."
        )

        self.last_intent = None
        self.last_memory_write = None
        self.running = False
        self._research_manager = None
        self._deep_research_manager = None

        self.management = ManagementManager(
            name=APP_NAME,
            version=APP_VERSION,
        )

    # ==================================================
    # SYSTEM PROMPT
    # ==================================================

    def _load_system_prompt(self):

        path = Path(SYSTEM_PROMPT_FILE)

        try:
            text = path.read_text(
                encoding="utf-8"
            ).strip()

            if text:
                return text

        except OSError:
            pass

        return DEFAULT_SYSTEM_PROMPT

    @staticmethod
    def _is_deep_research_request(text):
        patterns = (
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

        lower = str(text).lower()
        return any(re.search(pattern, lower) for pattern in patterns)

    @staticmethod
    def _normalize_self_research_query(text):
        patterns = (
            r"\bsearch\s+about\s+yourself\b",
            r"\bresearch\s+about\s+yourself\b",
            r"\bsearch\s+yourself\b",
            r"\bresearch\s+yourself\b",
            r"\blook\s+up\s+yourself\b",
            r"\blookup\s+yourself\b",
            r"\bfind\s+information\s+about\s+yourself\b",
            r"\binvestigate\s+yourself\b",
        )

        lower = str(text).lower().strip()

        if any(
            re.search(pattern, lower)
            for pattern in patterns
        ):
            return (
                "Baxx local AI assistant "
                "NetaMohithKrishna Baxx GitHub project"
            )

        return text

    def _get_research_manager(self):
        if self._research_manager is None:
            from core.research.manager import ResearchManager
            self._research_manager = ResearchManager()
        return self._research_manager

    def _get_deep_research_manager(self):
        if self._deep_research_manager is None:
            from core.research.deep_research import DeepResearchManager
            self._deep_research_manager = DeepResearchManager()
        return self._deep_research_manager

    # ==================================================
    # START
    # ==================================================

    def start(self):

        print("=" * 32)
        print(f"{APP_NAME} v{APP_VERSION}")
        print("=" * 32)
        print("Type /help for commands.")
        print("Type /exit to quit.")
        print()

        self.running = True

        try:
            self.loop()

        except KeyboardInterrupt:
            print()

        finally:
            self.shutdown()

    # ==================================================
    # MAIN LOOP
    # ==================================================

    def loop(self):

        while self.running:

            try:
                user_input = input(
                    "Baxx > "
                ).strip()

            except EOFError:
                break

            except KeyboardInterrupt:
                print()
                break

            if not user_input:
                continue

            if user_input.lower() in (
                "/exit",
                "/quit",
                "/q",
            ):
                break

            self.handle(
                user_input
            )

    # ==================================================
    # REQUEST HANDLER
    # ==================================================

    def handle(self, user_input):

        request = telemetry.start_request()

        try:

            from core.subsystem_commands import handle_subsystem_command
            if handle_subsystem_command(self, user_input):
                return

            # ------------------------------------------
            # Commands are handled before routing.
            # ------------------------------------------

            if (
                user_input.lower() == "/integration"
                or user_input.lower().startswith("/integration ")
            ):
                request.route = "command"
                self._integration_command(user_input)
                return


            if user_input.lower() == "/help":

                request.route = "command"

                self._help()
                return

            if user_input.lower() == "/status":

                request.route = "command"

                self._status()
                return

            if user_input.lower() == "/memory":

                request.route = "command"

                self._show_memory()
                return

            if user_input.lower().startswith(
                "/remember "
            ):

                request.route = "command"

                self._remember(
                    user_input[
                        len("/remember "):
                    ]
                )
                return

            if user_input.lower().startswith(
                "/forget "
            ):

                request.route = "command"

                self._forget(
                    user_input[
                        len("/forget "):
                    ]
                )
                return

            if user_input.lower() == "/clear-short":

                request.route = "command"

                self.memory.clear_session()

                print(
                    "Baxx: Short-term memory cleared."
                )

                return

            if user_input.lower() == "/clear-memory":

                request.route = "command"

                self.memory.clear_session()
                self.memory.clear_long()

                print(
                    "Baxx: All memory cleared."
                )

                return

            # ------------------------------------------
            # Deterministic / LLM router
            # ------------------------------------------

            previous_user = self.conversation.last_user_message()
            previous_intent = self.last_intent

            # ------------------------------------------
            # PRIMARY NLU: CANONICAL BIR
            # ------------------------------------------

            try:
                bir = self.canonicalizer.parse(
                    user_input,
                    previous_user=previous_user,
                    previous_intent=previous_intent,
                )

                route = bir.route

                data = {
                    "intent": bir.intent,
                    "source": (
                        bir.sources[-1]
                        if bir.sources
                        else "unknown"
                    ),
                    "confidence": bir.confidence,
                    "bir": bir,
                }

                # Preserve data required by the existing executor.
                if route == "calculator":
                    expression = bir.entities.get("expression")

                    if expression:
                        data["expression"] = expression

                elif route == "memory_write":
                    memory_text = bir.entities.get("memory_text")

                    if memory_text:
                        data["memory_text"] = memory_text

                elif route == "memory_delete":
                    memory_query = bir.entities.get("memory_query")

                    if memory_query:
                        data["memory_query"] = memory_query

                # BIR identifies a deterministic trusted-fact request.
                # The executor obtains the actual answer from facts.py.
                if route == "respond":
                    direct_text = get_direct_answer(user_input)
                    data["text"] = direct_text or ""

            except Exception as exc:
                # ------------------------------------------
                # COMPATIBILITY FALLBACK
                # ------------------------------------------

                print(
                    f"[BIR] Falling back to Router: {exc}"
                )

                route, data = self.router.route(
                    user_input,
                    previous_user=previous_user,
                    previous_intent=previous_intent,
                )

            intent = (
                data.get("intent")
                if isinstance(data, dict)
                else None
            )

            request.route = intent or route

            if intent:
                self.last_intent = intent

            # ------------------------------------------
            # EMPTY
            # ------------------------------------------

            if route == "empty":
                return

            # ------------------------------------------
            # FIXED RESPONSE
            # ------------------------------------------

            if route == "respond":

                result = data.get("text") or "Hello! How can I help?"

                print(
                    f"Baxx: {result}"
                )

                self._record_turn(
                    user_input,
                    result,
                )

                return

            # ------------------------------------------
            # TIME
            # ------------------------------------------

            if route == "time":

                result = get_time()

                print(
                    f"Baxx: {result}"
                )

                self._record_turn(
                    user_input,
                    result,
                )

                return

            # ------------------------------------------
            # DATE
            # ------------------------------------------

            if route == "date":

                result = get_date()

                print(
                    f"Baxx: {result}"
                )

                self._record_turn(
                    user_input,
                    result,
                )

                return

            # ------------------------------------------
            # MEMORY RECALL
            # ------------------------------------------

            if route == "memory_recall":

                data = self.memory.current()

                # Read persistent long-term memories directly.
                entries = (
                    data.get("long")
                    or data.get("long_memory")
                    or data.get("long_term")
                    or []
                )

                query_words = {
                    word.lower()
                    for word in re.findall(
                        r"[A-Za-z0-9]+",
                        user_input,
                    )
                    if len(word) >= 3
                }

                stopwords = {
                    "what",
                    "did",
                    "you",
                    "save",
                    "saved",
                    "about",
                    "tell",
                    "remember",
                    "memory",
                    "have",
                    "has",
                    "from",
                    "that",
                    "this",
                    "with",
                    "your",
                    "mine",
                    "my",
                    "the",
                    "for",
                    "does",
                    "and",
                    "are",
                }

                query_words -= stopwords

                # Require stronger matching when the query
                # contains multiple meaningful terms.
                required_matches = (
                    2 if len(query_words) >= 2 else 1
                )

                matches = []
                seen = set()

                for item in entries:

                    if isinstance(item, dict):

                        text = (
                            item.get("text")
                            or item.get("content")
                            or item.get("memory")
                            or item.get("value")
                            or ""
                        )

                        category = (
                            item.get("category")
                            or "general"
                        )

                    else:

                        text = str(item)
                        category = "general"

                    text = str(text).strip()

                    if not text:
                        continue

                    key = text.lower()

                    if key in seen:
                        continue

                    seen.add(key)

                    text_words = {
                        word.lower()
                        for word in re.findall(
                            r"[A-Za-z0-9]+",
                            text,
                        )
                    }

                    score = len(
                        query_words & text_words
                    )

                    if score >= required_matches:
                        matches.append(
                            (
                                score,
                                category,
                                text,
                            )
                        )

                matches.sort(
                    key=lambda item: item[0],
                    reverse=True,
                )

                if matches:

                    lines = []

                    for _, category, text in matches[:5]:

                        lines.append(
                            f"Memory ({category}): {text}"
                        )

                    result = (
                        "I remember:\n"
                        + "\n".join(lines)
                    )

                else:

                    result = (
                        "I don't have any saved memory "
                        "matching that."
                    )

                print(
                    f"Baxx: {result}"
                )

                self._record_turn(
                    user_input,
                    result,
                )

                return

            # ------------------------------------------
            # MEMORY WRITE
            # ------------------------------------------

            if route == "memory_write":

                result = self._remember(
                    user_input
                )

                self._record_turn(
                    user_input,
                    result,
                )

                return

            # ------------------------------------------
            # MEMORY DELETE
            # ------------------------------------------

            if route == "memory_delete":

                query = self._extract_forget_query(
                    user_input,
                    previous_user,
                    previous_intent,
                    self.last_memory_write,
                )

                result = self._forget(
                    query
                )

                self._record_turn(
                    user_input,
                    result,
                )

                return

            # ------------------------------------------
            # CALCULATOR
            # ------------------------------------------

            if route == "calculator":

                try:

                    result = format_result(
                        calculate(
                            data["expression"]
                        )
                    )

                except CalculatorError as exc:

                    result = (
                        f"Calculator error: {exc}"
                    )

                print(
                    f"Baxx: {result}"
                )

                self._record_turn(
                    user_input,
                    result,
                )

                return

            # ------------------------------------------
            # RESEARCH
            # ------------------------------------------

            if intent == "search_request":

                try:
                    research_query = (
                        self._normalize_self_research_query(
                            user_input
                        )
                    )

                    if self._is_deep_research_request(user_input):
                        request.route = "deep_research"

                        deep_result = self._get_deep_research_manager().research(
                            research_query
                        )

                        result = deep_result.answer.answer
                    else:
                        request.route = "research"

                        research_result = self._get_research_manager().research(
                            user_input
                        )

                        result = research_result.answer

                except Exception as exc:
                    result = (
                        "Research could not be completed right now. "
                        f"{exc}"
                    )

                print(
                    f"Baxx: {result}"
                )

                self._record_turn(
                    user_input,
                    result,
                )

                return

            # ------------------------------------------
            # LLM
            # ------------------------------------------

            if route == "llm":

                result = self._ask_llm(
                    user_input,
                    request,
                    intent=intent,
                )

                print(
                    f"Baxx: {result}"
                )

                self._record_turn(
                    user_input,
                    result,
                )

                return

            # ------------------------------------------
            # UNKNOWN
            # ------------------------------------------

            result = (
                "I don't know how to handle "
                "that request yet."
            )

            print(
                f"Baxx: {result}"
            )

            self._record_turn(
                user_input,
                result,
            )

        except LLMError as exc:

            request.error = str(exc)

            print(
                f"Baxx: LLM error: {exc}"
            )

        except Exception as exc:

            request.error = str(exc)

            print(
                f"Baxx: Error: {exc}"
            )

        finally:

            telemetry.finish_request()

            request.print_summary()

    # ==================================================
    # BUILD LLM PROMPT
    # ==================================================

    def _build_llm_prompt(
        self,
        user_input: str,
        memory_context: str = "",
    ) -> str:
        """Build the smallest useful grounded prompt."""

        reference = get_reference(user_input)

        lowered = " " + user_input.lower().strip() + " "

        followup_markers = (
            "tell me more",
            "explain more",
            "more details",
            "continue",
            "what about",
            "how about",
            "why is that",
            "what did you mean",
            "earlier",
            "previous",
            "that ",
            "this ",
            "it ",
            "they ",
            "them ",
            "those ",
            "these ",
        )

        needs_history = any(
            marker in lowered
            for marker in followup_markers
        )

        # Ultra-small prompt for direct trusted-reference questions.
        if reference and not memory_context and not needs_history:
            return (
                "Answer accurately and concisely using only the reference. "
                "Do not invent specifications.\n"
                f"Reference: {reference}\n"
                f"User: {user_input.strip()}\n"
                "Assistant:"
            )

        system = (
            "You are Baxx. "
            "Answer accurately and concisely. "
            "Use supplied facts and memory when relevant. "
            "Do not invent hardware specifications."
        )

        parts = [system]

        if reference:
            parts.append("Trusted reference:\n" + reference)

        if memory_context:
            parts.append("Relevant memory:\n" + memory_context)

        if needs_history:
            messages = self.conversation.get_messages()

            if len(messages) >= 2:
                previous_user = messages[-2]
                previous_assistant = messages[-1]

                if isinstance(previous_user, dict):
                    previous_user_text = previous_user.get("content", "")
                else:
                    previous_user_text = previous_user.content

                if isinstance(previous_assistant, dict):
                    previous_assistant_text = previous_assistant.get("content", "")
                else:
                    previous_assistant_text = previous_assistant.content

                followup_reference = get_reference(previous_user_text)

                if followup_reference and not reference:
                    parts.append(
                        "Trusted reference:\n" + followup_reference
                    )

                followup_memory = self.memory.build_context(
                    previous_user_text,
                    limit=2,
                    long_only=True,
                ).strip()

                if followup_memory and not memory_context:
                    parts.append(
                        "Relevant memory:\n" + followup_memory
                    )

                parts.append(
                    "Previous exchange:\n"
                    f"User: {previous_user_text}\n"
                    f"Assistant: {previous_assistant_text}"
                )

        parts.append("User: " + user_input.strip())
        parts.append("Assistant:")

        return "\n\n".join(parts)

    # ==================================================
    # LLM REQUEST
    # ==================================================

    def _ask_llm(
        self,
        user_input,
        telemetry_request,
        intent=None,
    ):

        memory_context = ""

        if MEMORY_ENABLED:
            lowered = user_input.lower().strip()

            memory_markers = (
                "my ",
                "our ",
                "remember",
                "memory",
                "what did i tell you",
                "what do you remember",
                "what do you know about my",
                "my swarm robot",
                "my robot",
                "my project",
                "my setup",
                "my system",
            )

            needs_memory = any(
                marker in lowered
                for marker in memory_markers
            )

            if intent == "memory_recall" or needs_memory:
                memory_context = self.memory.build_context(
                    user_input,
                    limit=2,
                    long_only=True,
                ).strip()

        prompt = self._build_llm_prompt(
            user_input,
            memory_context,
        )

        print("Thinking...")

        # Runtime is lazy:
        # it starts only for a real LLM request.
        self.runtime.start()

        return self.llm.generate(
            prompt,
            telemetry_request=telemetry_request,
            max_tokens=48,
        )

    # ==================================================
    # RECORD SUCCESSFUL TURN
    # ==================================================

    def _record_turn(
        self,
        user,
        assistant,
    ):

        self.conversation.add_user(
            user
        )

        self.conversation.add_assistant(
            assistant
        )

        self.memory.add_turn(
            user,
            assistant,
        )

    # ==================================================
    # MEMORY
    # ==================================================

    def _extract_memory_payload(self, text):

        text = text.strip()

        return re.sub(
            r"^\s*remember(?:\s+that)?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()

    def _extract_forget_query(
        self,
        text,
        previous_user="",
        previous_intent=None,
        last_memory_write=None,
    ):

        lowered = text.strip().lower()

        # "forget that" / "forget it" refers to the
        # most recently written persistent memory.
        if (
            lowered in {
                "forget that",
                "forget it",
                "delete that",
                "remove that",
            }
            and last_memory_write
        ):
            return last_memory_write

        # Fallback for a memory-write immediately before
        # the delete request.
        if (
            lowered in {
                "forget that",
                "forget it",
                "delete that",
                "remove that",
            }
            and previous_intent == "memory_write"
            and previous_user
        ):
            return self._extract_memory_payload(
                previous_user
            )

        return re.sub(
            r"^\s*(?:forget|delete|remove)"
            r"(?:\s+that)?\s*",
            "",
            text.strip(),
            flags=re.IGNORECASE,
        ).strip()

    def _remember(self, text):

        payload = self._extract_memory_payload(text)

        if not payload:

            result = "Nothing to remember."

            print(f"Baxx: {result}")

            return result

        if self.memory.remember(
            payload,
            category="general",
        ):

            self.last_memory_write = payload
            result = "Remembered."

        else:

            self.last_memory_write = payload
            result = "Already remembered."

        print(f"Baxx: {result}")

        return result

    def _forget(self, query):

        query = query.strip()

        if not query:

            result = "Nothing to forget."

            print(f"Baxx: {result}")

            return result

        if self.memory.forget(query):

            if (
                self.last_memory_write
                and query == self.last_memory_write
            ):
                self.last_memory_write = None

            result = "Forgotten."

        else:

            result = "No matching memory found."

        print(f"Baxx: {result}")

        return result

    # ==================================================
    # SHOW MEMORY
    # ==================================================

    def _show_memory(self):

        data = self.memory.current()

        print()
        print("===== VERY-SHORT =====")

        if data["very_short"]:

            for item in data["very_short"]:

                print(
                    f"User: {item['user']}"
                )

                print(
                    f"Baxx: {item['assistant']}"
                )

                print()

        else:
            print("(empty)")

        print("===== SHORT =====")

        if data["short"]:

            for item in data["short"]:

                print(
                    f"User: {item['user']}"
                )

                print(
                    f"Baxx: {item['assistant']}"
                )

                print()

        else:
            print("(empty)")

        print("===== LONG =====")

        if data["long"]:

            for index, item in enumerate(
                data["long"],
                start=1,
            ):

                print(
                    f"{index}. "
                    f"[{item.get('category', 'general')}] "
                    f"{item.get('text', '')}"
                )

        else:
            print("(empty)")

        print()

    # ==================================================
    # STATUS
    # ==================================================

    def _status(self):

        running = (
            self.runtime.process is not None
            and self.runtime.process.poll() is None
        )

        data = self.memory.current()

        print()
        management_status = self.management.status()

        print("===== BAXX STATUS =====")
        print(
            f"Version        : {management_status.version}"
        )
        print(
            f"Management     : {management_status.management}"
        )
        print(
            f"LLM runtime    : "
            f"{'running' if running else 'stopped'}"
        )
        print(
            f"Conversation   : "
            f"{len(self.conversation)} messages"
        )
        print(
            f"Very-short     : "
            f"{len(data['very_short'])} turns"
        )
        print(
            f"Short          : "
            f"{len(data['short'])} turns"
        )
        print(
            f"Long           : "
            f"{len(data['long'])} memories"
        )
        print(
            f"LLM endpoint   : "
            f"{self.llm.endpoint}"
        )
        print(
            "=======================\n"
        )

    # ==================================================
    # INTEGRATION COMMANDS
    # ==================================================

    def _integration_command(self, user_input):
        """Handle integration administration without LLM routing."""
        from core.integration.manager import IntegrationManager
        from core.integration.registry import RegistryLoadError

        parts = user_input.strip().split()
        if len(parts) < 2:
            print(
                "Usage: /integration "
                "<discover|propose|approve|status> ..."
            )
            return

        action = parts[1].lower()

        try:
            manager = getattr(self, "_integration_manager", None)
            if manager is None:
                manager = IntegrationManager()
                self._integration_manager = manager

            if action == "discover":
                if len(parts) < 3:
                    print(
                        "Usage: /integration discover "
                        "<name> [description]"
                    )
                    return

                name = parts[2]
                description = " ".join(parts[3:]).strip()
                record = manager.discover(
                    name=name,
                    description=description,
                )
                print(f"Tool discovered: {record.name}")
                print(f"State: {record.state.value}")
                print("No tool code was executed.")
                return

            if action == "propose":
                if len(parts) != 3:
                    print("Usage: /integration propose <name>")
                    return

                proposal = manager.proposal(parts[2])
                print(f"Tool: {proposal['tool']}")
                print(f"State: {proposal['state']}")
                print(f"Confidence: {proposal['confidence']:.2f}")
                capabilities = proposal["proposed_capabilities"]
                print(
                    "Proposed capabilities: "
                    + (", ".join(capabilities) if capabilities else "(none)")
                )
                print(f"Evidence: {proposal['evidence']}")
                if proposal.get("reason"):
                    print(f"Reason: {proposal['reason']}")
                print("Explicit user approval is required.")
                return

            if action == "approve":
                if len(parts) < 4:
                    print(
                        "Usage: /integration approve "
                        "<name> <capability> [capability ...]"
                    )
                    return

                name = parts[2]
                capabilities = parts[3:]
                record = manager.approve(name, capabilities)
                print(f"Tool approved: {record.name}")
                print(f"Capabilities: {', '.join(record.capabilities)}")
                print("This records approval; it does not execute tool code.")
                return

            if action == "status":
                if len(parts) != 3:
                    print("Usage: /integration status <name>")
                    return

                record = manager.registry.get(parts[2])
                if record is None:
                    print(f"Unknown tool: {parts[2]}")
                    return

                evidence = record.evidence
                print(f"Tool: {record.name}")
                print(f"State: {record.state.value}")
                print(f"Version: {record.version or '(unspecified)'}")
                print(f"Description: {record.description or '(none)'}")
                print(f"Confidence: {record.confidence:.2f}")
                print(
                    "Capabilities: "
                    + (", ".join(record.capabilities) or "(none)")
                )
                print(f"Total uses: {evidence.total_uses}")
                print(f"Successful uses: {evidence.successful_uses}")
                print(f"Failed uses: {evidence.failed_uses}")
                return

            print(
                "Unknown integration action. Use discover, propose, "
                "approve, or status."
            )

        except (KeyError, ValueError, RegistryLoadError, OSError) as exc:
            print(f"Integration command failed: {exc}")

    # ==================================================
    # HELP
    # ==================================================

    def _help(self):

        print("""
Baxx commands:

/help
/status
/integration discover <name> [description]
/integration propose <name>
/integration approve <name> <capability> [capability ...]
/integration status <name>
/memory
/remember <text>
/forget <text>
/clear-short
/clear-memory
/exit
""")

    # ==================================================
    # SHUTDOWN
    # ==================================================

    def shutdown(self):

        try:

            self.runtime.stop()

        except Exception as exc:

            print(
                f"Runtime shutdown error: {exc}"
            )

        self.running = False

        print(
            "Baxx stopped."
        )


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1].lower() == "status":
        baxx = Baxx()
        baxx._status()
    else:
        Baxx().start()
```

---

## `core/__init__.py`

```python

```

---

## `core/activation/__init__.py`

```python
from .manager import ActivationManager
from .models import (
    ActivationBinding,
    ActivationRecord,
    ActivationResult,
    ActivationState,
)

__all__ = [
    "ActivationManager",
    "ActivationBinding",
    "ActivationRecord",
    "ActivationResult",
    "ActivationState",
]
```

---

## `core/activation/manager.py`

```python
from __future__ import annotations

import json
from pathlib import Path

from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry
from core.management.lifecycle import PackageState
from core.management.packages import PackageRecord
from core.resources.capabilities import (
    CapabilityBinding,
    CapabilityRegistry,
)
from core.resources.manager import ResourceManager

from .models import (
    ActivationBinding,
    ActivationRecord,
    ActivationResult,
    ActivationState,
)


class ActivationManager:
    """
    Coordinates runtime activation of approved managed packages.

    Responsibilities:
    - resolve the package's explicitly declared provider
    - verify that the provider is integrated
    - verify capability/provider bindings
    - acquire required resources
    - record activation state

    Persistence stores activation metadata only.

    Runtime ACTIVE state is never trusted across a process restart.
    Loaded records are restored as INACTIVE until activation
    successfully reacquires and validates runtime resources.

    This manager does NOT:
    - approve packages
    - modify package lifecycle state
    - authorize integrations
    - mark integrations as INTEGRATED
    - register capabilities
    - discover resources
    """

    def __init__(
        self,
        integration_registry: IntegrationRegistry,
        capability_registry: CapabilityRegistry,
        resource_manager: ResourceManager,
        path: str | Path = "data/activation/records.json",
    ) -> None:
        self.integration_registry = integration_registry
        self.capability_registry = capability_registry
        self.resource_manager = resource_manager

        self.path = Path(path)
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._records: dict[str, ActivationRecord] = {}

        self._load()

    # ----------------------------------------------------------
    # Persistence
    # ----------------------------------------------------------

    def _save(self) -> None:
        """Persist activation metadata atomically."""

        payload = {
            package_id: record.to_dict()
            for package_id, record in self._records.items()
        }

        temporary = self.path.with_suffix(
            self.path.suffix + ".tmp"
        )

        temporary.write_text(
            json.dumps(
                payload,
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )

        temporary.replace(self.path)

    def _load(self) -> None:
        """
        Load activation metadata.

        Runtime state is deliberately reset to INACTIVE because
        resources from a previous process cannot be assumed alive.
        """

        if not self.path.exists():
            return

        try:
            raw = json.loads(
                self.path.read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, json.JSONDecodeError):
            return

        if not isinstance(raw, dict):
            return

        for package_id, data in raw.items():
            if not isinstance(data, dict):
                continue

            try:
                bindings_data = data.get(
                    "bindings",
                    [],
                )

                bindings = [
                    ActivationBinding(
                        capability=str(
                            binding.get(
                                "capability",
                                "",
                            )
                        ),
                        tool_name=str(
                            binding.get(
                                "tool_name",
                                "",
                            )
                        ),
                        resource_name=str(
                            binding.get(
                                "resource_name",
                                "",
                            )
                        ),
                        priority=int(
                            binding.get(
                                "priority",
                                0,
                            )
                        ),
                    )
                    for binding in bindings_data
                    if isinstance(binding, dict)
                ]

                record = ActivationRecord(
                    package_id=str(
                        data.get(
                            "package_id",
                            package_id,
                        )
                    ),
                    state=ActivationState.INACTIVE,
                    activated_capabilities=[
                        str(capability)
                        for capability in data.get(
                            "activated_capabilities",
                            [],
                        )
                    ],
                    bindings=bindings,
                    resources_started=[
                        str(resource)
                        for resource in data.get(
                            "resources_started",
                            [],
                        )
                    ],
                    last_error="",
                )

                self._records[
                    record.package_id
                ] = record

            except (TypeError, ValueError):
                continue

    # ----------------------------------------------------------
    # Inspection
    # ----------------------------------------------------------

    def get_record(
        self,
        package_id: str,
    ) -> ActivationRecord | None:
        return self._records.get(package_id)

    def all_records(
        self,
    ) -> list[ActivationRecord]:
        return list(self._records.values())

    def active_packages_for_provider(
        self,
        provider_id: str,
    ) -> tuple[str, ...]:
        """
        Return runtime-active package IDs that currently use
        the specified provider.
        """

        provider_id = provider_id.strip()

        if not provider_id:
            raise ValueError(
                "Provider ID cannot be empty."
            )

        users: list[str] = []

        for record in self._records.values():

            if record.state != ActivationState.ACTIVE:
                continue

            if any(
                binding.tool_name == provider_id
                for binding in record.bindings
            ):
                users.append(record.package_id)

        return tuple(sorted(users))

    # ----------------------------------------------------------
    # Provider / capability resolution
    # ----------------------------------------------------------

    def _resolve_provider(
        self,
        provider_id: str,
    ):
        """Resolve and validate an explicitly declared provider."""

        provider_id = provider_id.strip()

        if not provider_id:
            raise ValueError(
                "Package does not declare a provider_id."
            )

        provider = self.integration_registry.get(
            provider_id
        )

        if provider is None:
            raise ValueError(
                "Declared provider does not exist: "
                f"{provider_id}"
            )

        if provider.state != IntegrationState.INTEGRATED:
            raise ValueError(
                "Declared provider is not integrated: "
                f"{provider_id}"
            )

        return provider

    def _resolve_bindings(
        self,
        provider_id: str,
        capabilities: list[str],
    ) -> list[ActivationBinding]:
        """Resolve bindings belonging to the declared provider."""

        if not capabilities:
            raise ValueError(
                "Package declares no capabilities for activation."
            )

        result: list[ActivationBinding] = []

        for capability in sorted(set(capabilities)):
            providers = self.capability_registry.providers(
                capability
            )

            provider_bindings = [
                binding
                for binding in providers
                if binding.tool_name == provider_id
            ]

            if not provider_bindings:
                raise ValueError(
                    "No integrated binding for capability "
                    f"'{capability}' from declared provider "
                    f"'{provider_id}'."
                )

            binding = provider_bindings[0]

            result.append(
                ActivationBinding(
                    capability=binding.capability,
                    tool_name=binding.tool_name,
                    resource_name=binding.resource_name,
                    priority=binding.priority,
                )
            )

        return result

    # ----------------------------------------------------------
    # Activation
    # ----------------------------------------------------------

    def activate(
        self,
        package: PackageRecord,
    ) -> ActivationResult:
        """
        Activate a package using approved proposal capabilities.

        Provider identity comes from the manifest.

        Capability authorization comes from the approved proposal.

        A previously persisted activation record is not treated as
        runtime-active after restart. Activation must reacquire and
        validate resources before becoming ACTIVE again.
        """

        package_id = package.manifest.id

        record = self._records.get(package_id)

        if record is None:
            record = ActivationRecord(
                package_id=package_id
            )
            self._records[package_id] = record

        if record.state == ActivationState.ACTIVE:
            return ActivationResult(
                package_id=package_id,
                state=ActivationState.ACTIVE,
                success=True,
                message="Package is already active.",
                activated_capabilities=list(
                    record.activated_capabilities
                ),
                bindings=list(record.bindings),
                resources_started=list(
                    record.resources_started
                ),
            )

        record.state = ActivationState.ACTIVATING
        record.activated_capabilities.clear()
        record.bindings.clear()
        record.resources_started.clear()
        record.last_error = ""
        self._save()

        claimed_resources = []

        try:
            # --------------------------------------------------
            # Activation may only consume an APPROVED package.
            # --------------------------------------------------

            if package.state != PackageState.APPROVED:
                raise ValueError(
                    "Package is not approved for activation: "
                    f"{package_id}"
                )

            if package.decision is None:
                raise ValueError(
                    "Package has no approval decision: "
                    f"{package_id}"
                )

            if package.decision.decision != "approved":
                raise ValueError(
                    "Package approval decision is not approved: "
                    f"{package_id}"
                )

            # --------------------------------------------------
            # The proposal is the authorization boundary.
            # Do NOT use manifest.capabilities here.
            # --------------------------------------------------

            if package.proposal is None:
                raise ValueError(
                    "Approved package has no capability proposal: "
                    f"{package_id}"
                )

            capabilities = sorted(
                {
                    capability.strip()
                    for capability in package.proposal.capabilities
                    if capability.strip()
                }
            )

            if not capabilities:
                raise ValueError(
                    "Approved package has no approved capabilities: "
                    f"{package_id}"
                )

            # --------------------------------------------------
            # Provider identity comes from the manifest.
            # Capability authorization comes from the proposal.
            # --------------------------------------------------

            provider = self._resolve_provider(
                package.manifest.provider_id
            )

            unauthorized = [
                capability
                for capability in capabilities
                if capability not in provider.capabilities
            ]

            if unauthorized:
                raise ValueError(
                    "Capabilities are not approved for provider "
                    f"'{provider.name}': "
                    + ", ".join(unauthorized)
                )

            bindings = self._resolve_bindings(
                package.manifest.provider_id,
                capabilities,
            )

            resource_bindings = [
                CapabilityBinding(
                    capability=binding.capability,
                    tool_name=binding.tool_name,
                    resource_name=binding.resource_name,
                    priority=binding.priority,
                )
                for binding in bindings
            ]

            resources = self.resource_manager.acquire_bindings(
                resource_bindings
            )

            # Record acquired resources before claiming ownership.
            # If claim() fails after partially establishing ownership,
            # the exception path must still know what to release.
            claimed_resources = list(resources)

            # Register this package as a runtime consumer of
            # the resources it successfully acquired.
            self.resource_manager.claim(
                resources,
                package_id,
            )

            resource_names = [
                runtime.spec.name
                for runtime in resources
            ]

            record.activated_capabilities = capabilities
            record.bindings = bindings
            record.resources_started = resource_names
            record.state = ActivationState.ACTIVE
            record.last_error = ""

            self._save()

            return ActivationResult(
                package_id=package_id,
                state=ActivationState.ACTIVE,
                success=True,
                message="Package runtime activated.",
                activated_capabilities=list(
                    record.activated_capabilities
                ),
                bindings=list(record.bindings),
                resources_started=list(
                    record.resources_started
                ),
            )

        except Exception as exc:
            if claimed_resources:
                self.resource_manager.release(
                    claimed_resources,
                    package_id,
                )

            record.state = ActivationState.FAILED
            record.last_error = str(exc)

            self._save()

            return ActivationResult(
                package_id=package_id,
                state=ActivationState.FAILED,
                success=False,
                message="Package runtime activation failed.",
                errors=[record.last_error],
            )

    # ----------------------------------------------------------
    # Deactivation
    # ----------------------------------------------------------

    def deactivate(
        self,
        package_id: str,
    ) -> ActivationResult:
        """
        Clear runtime activation state.

        Resource shutdown remains owned by ResourceManager.
        """

        record = self._records.get(package_id)

        if record is None:
            return ActivationResult(
                package_id=package_id,
                state=ActivationState.INACTIVE,
                success=True,
                message="Package was not activated.",
            )

        record.state = ActivationState.DEACTIVATING
        self._save()

        # Release this package's ownership of its resources.
        # ResourceManager decides when an unowned resource
        # should actually be stopped.
        resources = []

        for resource_name in record.resources_started:
            try:
                resources.append(
                    self.resource_manager.registry.get(
                        resource_name
                    )
                )
            except KeyError:
                # The resource may no longer exist in the
                # current runtime registry.
                continue

        try:
            self.resource_manager.release(
                resources,
                package_id,
            )
        except Exception as exc:
            # Deactivation did not complete. The package still
            # owns its runtime resources, so preserve ACTIVE state
            # and activation metadata for a safe retry.
            record.state = ActivationState.ACTIVE
            record.last_error = str(exc)
            self._save()

            return ActivationResult(
                package_id=package_id,
                state=ActivationState.ACTIVE,
                success=False,
                message="Package runtime deactivation failed.",
                errors=[record.last_error],
            )

        record.activated_capabilities.clear()
        record.bindings.clear()
        record.resources_started.clear()
        record.last_error = ""
        record.state = ActivationState.INACTIVE

        self._save()

        return ActivationResult(
            package_id=package_id,
            state=ActivationState.INACTIVE,
            success=True,
            message="Package runtime deactivated.",
        )
```

---

## `core/activation/models.py`

```python
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ActivationState(str, Enum):
    """Runtime activation state of a managed package."""

    NOT_ACTIVATED = "not_activated"
    ACTIVATING = "activating"
    ACTIVE = "active"
    FAILED = "failed"
    DEACTIVATING = "deactivating"
    INACTIVE = "inactive"


@dataclass(frozen=True)
class ActivationBinding:
    """Capability binding selected during activation."""

    capability: str
    tool_name: str
    resource_name: str
    priority: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "tool_name": self.tool_name,
            "resource_name": self.resource_name,
            "priority": self.priority,
        }


@dataclass
class ActivationRecord:
    """Runtime activation record for a managed package."""

    package_id: str
    state: ActivationState = ActivationState.NOT_ACTIVATED

    activated_capabilities: list[str] = field(
        default_factory=list
    )

    bindings: list[ActivationBinding] = field(
        default_factory=list
    )

    resources_started: list[str] = field(
        default_factory=list
    )

    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_id": self.package_id,
            "state": self.state.value,
            "activated_capabilities": list(
                self.activated_capabilities
            ),
            "bindings": [
                binding.to_dict()
                for binding in self.bindings
            ],
            "resources_started": list(
                self.resources_started
            ),
            "last_error": self.last_error,
        }


@dataclass
class ActivationResult:
    """Result returned by an activation attempt."""

    package_id: str
    state: ActivationState
    success: bool

    message: str = ""

    activated_capabilities: list[str] = field(
        default_factory=list
    )

    bindings: list[ActivationBinding] = field(
        default_factory=list
    )

    resources_started: list[str] = field(
        default_factory=list
    )

    errors: list[str] = field(
        default_factory=list
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_id": self.package_id,
            "state": self.state.value,
            "success": self.success,
            "message": self.message,
            "activated_capabilities": list(
                self.activated_capabilities
            ),
            "bindings": [
                binding.to_dict()
                for binding in self.bindings
            ],
            "resources_started": list(
                self.resources_started
            ),
            "errors": list(self.errors),
        }
```

---

## `core/agents/__init__.py`

```python
from .base import AgentBackend, AgentResult
from .aider_backend import AiderBackend
from .miniswe_backend import MiniSWEBackend
from .gateway import AgentGateway
from .orchestrator import (
    AgentLoopConfig,
    AgentLoopResult,
    CodingFeedbackLoop,
)

__all__ = [
    "AgentBackend",
    "AgentResult",
    "AiderBackend",
    "MiniSWEBackend",
    "AgentGateway",
    "AgentLoopConfig",
    "AgentLoopResult",
    "CodingFeedbackLoop",
]
```

---

## `core/agents/aider_backend.py`

```python
from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess

from .base import AgentBackend, AgentResult


class AiderBackend(AgentBackend):
    name = "aider"

    def __init__(self, command: str = "aider") -> None:
        self.command = command

    def available(self) -> bool:
        return shutil.which(self.command) is not None

    def run(
        self,
        task: str,
        cwd: str,
        timeout: int = 300,
    ) -> AgentResult:
        if not self.available():
            return AgentResult(
                ok=False,
                agent=self.name,
                task=task,
                error="Aider is not installed.",
            )

        command = [
            self.command,
            "--message",
            task,
        ]

        extra = os.environ.get(
            "BAXX_AIDER_ARGS",
            "",
        ).strip()

        if extra:
            command.extend(shlex.split(extra))

        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )

            try:
                output, _ = process.communicate(
                    timeout=timeout
                )
            except subprocess.TimeoutExpired:
                if process.poll() is None:
                    os.killpg(
                        process.pid,
                        signal.SIGKILL,
                    )

                output, _ = process.communicate()

                return AgentResult(
                    ok=False,
                    agent=self.name,
                    task=task,
                    output=output or "",
                    error=(
                        f"Aider timed out after "
                        f"{timeout} seconds."
                    ),
                )

            return AgentResult(
                ok=process.returncode == 0,
                agent=self.name,
                task=task,
                output=output or "",
                data={
                    "returncode": process.returncode,
                    "command": command,
                },
                error=(
                    None
                    if process.returncode == 0
                    else (
                        f"Aider exited with "
                        f"code {process.returncode}."
                    )
                ),
            )

        except OSError as exc:
            return AgentResult(
                ok=False,
                agent=self.name,
                task=task,
                error=str(exc),
            )
```

---

## `core/agents/base.py`

```python
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class AgentResult:
    ok: bool
    agent: str
    task: str
    output: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "agent": self.agent,
            "task": self.task,
            "output": self.output,
            "data": self.data,
            "error": self.error,
        }


class AgentBackend:
    name = "base"

    def available(self) -> bool:
        raise NotImplementedError

    def run(
        self,
        task: str,
        cwd: str,
        timeout: int,
    ) -> AgentResult:
        raise NotImplementedError
```

---

## `core/agents/gateway.py`

```python
from __future__ import annotations

from pathlib import Path

from .aider_backend import AiderBackend
from .base import AgentBackend, AgentResult
from .miniswe_backend import MiniSWEBackend
from .orchestrator import (
    AgentLoopConfig,
    CodingFeedbackLoop,
)


class AgentGateway:
    def __init__(
        self,
        workspace: str | Path = ".",
    ) -> None:
        self.workspace = str(
            Path(workspace).resolve()
        )

        self.backends: dict[str, AgentBackend] = {
            "aider": AiderBackend(),
            "mini-swe": MiniSWEBackend(),
        }

    def available(self) -> list[str]:
        return [
            name
            for name, backend in self.backends.items()
            if backend.available()
        ]

    def list_agents(self) -> list[dict]:
        return [
            {
                "name": name,
                "available": backend.available(),
            }
            for name, backend in self.backends.items()
        ]

    def run(
        self,
        agent: str,
        task: str,
        cwd: str | None = None,
        timeout: int = 300,
    ) -> AgentResult:
        backend = self.backends.get(agent)

        if backend is None:
            return AgentResult(
                ok=False,
                agent=agent,
                task=task,
                error=f"Unknown agent: {agent}",
            )

        return backend.run(
            task=task,
            cwd=cwd or self.workspace,
            timeout=timeout,
        )

    def run_coding_loop(
        self,
        task: str,
        test_command: str,
        cwd: str | None = None,
        config: AgentLoopConfig | None = None,
    ):
        loop = CodingFeedbackLoop(
            workspace=cwd or self.workspace,
            config=config,
        )

        return loop.run(
            task=task,
            test_command=test_command,
        )
```

---

## `core/agents/miniswe_backend.py`

```python
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

from .base import AgentBackend, AgentResult


class MiniSWEBackend(AgentBackend):
    name = "mini-swe"

    def __init__(
        self,
        command: str = "mini",
    ) -> None:
        self.command = command

    def available(self) -> bool:
        return shutil.which(self.command) is not None

    def review(
        self,
        task: str,
        cwd: str,
        test_output: str,
        timeout: int = 300,
    ) -> AgentResult:
        if not self.available():
            return AgentResult(
                ok=False,
                agent=self.name,
                task=task,
                error="mini-SWE-agent is not installed.",
            )

        source = Path(cwd).resolve()

        with tempfile.TemporaryDirectory(
            prefix="baxx-review-"
        ) as tmp:
            review_dir = Path(tmp) / "workspace"

            shutil.copytree(
                source,
                review_dir,
                ignore=shutil.ignore_patterns(
                    ".git",
                    ".venv",
                    ".venv-*",
                    "__pycache__",
                    "*.gguf",
                    "memory.json",
                    "data/*.db",
                    "baxx-review-*",
                ),
            )

            (review_dir / "BAXX_TEST_RESULT.txt").write_text(
                test_output,
                encoding="utf-8",
            )

            review_task = f"""
You are the review stage of Baxx's coding pipeline.

The implementation was produced by another coding agent.

Your job is ONLY to inspect and diagnose the implementation.

DO NOT intentionally edit, delete, rename, or generate project files.
The actual implementation changes will be performed by Aider later.

Original task:
{task}

The latest test result is in:
BAXX_TEST_RESULT.txt

Inspect the code and test result.

Determine:
1. Why the implementation failed.
2. Which files/functions are responsible.
3. What exact changes should be made.
4. What tests should be rerun.
5. Any edge cases that should be checked.

Return a concise repair report.

End your response with:
REVIEW COMPLETE
""".strip()

            command = [
                self.command,
                "--task",
                review_task,
                "--yolo",
            ]

            env = os.environ.copy()

            try:
                process = subprocess.Popen(
                    command,
                    cwd=review_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=env,
                    start_new_session=True,
                )

                try:
                    output, _ = process.communicate(
                        timeout=timeout
                    )
                except subprocess.TimeoutExpired:
                    if process.poll() is None:
                        os.killpg(
                            process.pid,
                            signal.SIGKILL,
                        )

                    output, _ = process.communicate()

                    return AgentResult(
                        ok=False,
                        agent=self.name,
                        task=task,
                        output=output or "",
                        error=(
                            f"mini-SWE review timed out "
                            f"after {timeout} seconds."
                        ),
                    )

                return AgentResult(
                    ok=process.returncode == 0,
                    agent=self.name,
                    task=task,
                    output=output or "",
                    data={
                        "returncode": process.returncode,
                        "review_workspace": str(
                            review_dir
                        ),
                    },
                    error=(
                        None
                        if process.returncode == 0
                        else (
                            f"mini-SWE exited with "
                            f"code {process.returncode}."
                        )
                    ),
                )

            except OSError as exc:
                return AgentResult(
                    ok=False,
                    agent=self.name,
                    task=task,
                    error=str(exc),
                )

    def run(
        self,
        task: str,
        cwd: str,
        timeout: int = 300,
    ) -> AgentResult:
        return self.review(
            task=task,
            cwd=cwd,
            test_output="No test output supplied.",
            timeout=timeout,
        )
```

---

## `core/agents/orchestrator.py`

```python
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .aider_backend import AiderBackend
from .base import AgentResult
from .miniswe_backend import MiniSWEBackend
from .test_runner import TestResult, TestRunner


@dataclass(slots=True)
class AgentLoopConfig:
    max_iterations: int = 4

    total_timeout: int = 900

    aider_timeout: int = 240
    review_timeout: int = 240
    test_timeout: int = 60

    stop_on_test_timeout: bool = True


@dataclass(slots=True)
class AgentLoopResult:
    ok: bool
    iterations: int
    elapsed_seconds: float
    final_test: TestResult | None = None
    history: list[dict] = field(
        default_factory=list
    )
    error: str | None = None


class CodingFeedbackLoop:
    """
    Baxx coding loop:

        Aider
          ↓
        Test
          ↓
        pass? ── yes ──> DONE
          │
          no
          ↓
      mini-SWE review
          ↓
        Aider repair
          ↓
        Test
          ↓
        repeat

    There is a hard global timeout and a maximum
    number of repair iterations.
    """

    def __init__(
        self,
        workspace: str | Path,
        config: AgentLoopConfig | None = None,
    ) -> None:
        self.workspace = str(
            Path(workspace).resolve()
        )

        self.config = (
            config
            or AgentLoopConfig()
        )

        self.aider = AiderBackend()
        self.reviewer = MiniSWEBackend()
        self.tester = TestRunner(
            default_timeout=(
                self.config.test_timeout
            )
        )

    def _remaining(
        self,
        deadline: float,
    ) -> int:
        return max(
            1,
            int(
                deadline
                - time.monotonic()
            ),
        )

    def _run_test(
        self,
        test_command: str,
        deadline: float,
    ) -> TestResult:
        return self.tester.run(
            command=test_command,
            cwd=self.workspace,
            timeout=min(
                self.config.test_timeout,
                self._remaining(deadline),
            ),
        )

    def _repair_prompt(
        self,
        original_task: str,
        review: str,
        test: TestResult,
    ) -> str:
        return f"""
You are repairing an implementation inside Baxx.

Original task:
{original_task}

The previous implementation was tested and FAILED.

TEST COMMAND:
{test.command}

TEST OUTPUT:
{test.output[-12000:]}

A separate mini-SWE reviewer inspected the failure and produced:

--- REVIEW ---
{review[-12000:]}
--- END REVIEW ---

Fix the implementation in the current workspace.

Rules:
1. Make the smallest correct change.
2. Do not remove working functionality.
3. Do not modify unrelated files.
4. Run or reason about the provided test after making changes.
5. Continue until the implementation should pass the test.
6. Do not merely explain the fix; APPLY the fix.

This is a repair iteration.
""".strip()

    def run(
        self,
        task: str,
        test_command: str,
    ) -> AgentLoopResult:
        started = time.monotonic()

        deadline = (
            started
            + self.config.total_timeout
        )

        history: list[dict] = []
        last_test: TestResult | None = None

        if not self.aider.available():
            return AgentLoopResult(
                ok=False,
                iterations=0,
                elapsed_seconds=0.0,
                error="Aider is unavailable.",
            )

        if not self.reviewer.available():
            return AgentLoopResult(
                ok=False,
                iterations=0,
                elapsed_seconds=0.0,
                error="mini-SWE-agent is unavailable.",
            )

        # --------------------------------------------------
        # Initial implementation
        # --------------------------------------------------

        initial = self.aider.run(
            task=task,
            cwd=self.workspace,
            timeout=min(
                self.config.aider_timeout,
                self._remaining(deadline),
            ),
        )

        history.append(
            {
                "stage": "aider_initial",
                "result": initial.to_dict(),
            }
        )

        if not initial.ok:
            return AgentLoopResult(
                ok=False,
                iterations=0,
                elapsed_seconds=(
                    time.monotonic()
                    - started
                ),
                history=history,
                error=initial.error
                or "Initial Aider run failed.",
            )

        # --------------------------------------------------
        # Repair loop
        # --------------------------------------------------

        for iteration in range(
            1,
            self.config.max_iterations + 1,
        ):
            if time.monotonic() >= deadline:
                return AgentLoopResult(
                    ok=False,
                    iterations=iteration - 1,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    history=history,
                    error=(
                        "Global coding-agent timeout "
                        "was exceeded."
                    ),
                )

            test = self._run_test(
                test_command,
                deadline,
            )
            last_test = test

            history.append(
                {
                    "stage": f"test_{iteration}",
                    "result": {
                        "passed": test.passed,
                        "command": test.command,
                        "output": test.output,
                        "returncode": test.returncode,
                        "timed_out": test.timed_out,
                    },
                }
            )

            # ----------------------------------------------
            # SUCCESS
            # ----------------------------------------------

            if test.passed:
                return AgentLoopResult(
                    ok=True,
                    iterations=iteration,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    final_test=test,
                    history=history,
                )

            # ----------------------------------------------
            # TEST TIMEOUT
            # ----------------------------------------------

            if (
                test.timed_out
                and self.config.stop_on_test_timeout
            ):
                return AgentLoopResult(
                    ok=False,
                    iterations=iteration,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    final_test=test,
                    history=history,
                    error=(
                        "Test command exceeded its "
                        "timeout; repair loop stopped."
                    ),
                )

            # ----------------------------------------------
            # REVIEW
            # ----------------------------------------------

            review = self.reviewer.review(
                task=task,
                cwd=self.workspace,
                test_output=(
                    test.output[-12000:]
                ),
                timeout=min(
                    self.config.review_timeout,
                    self._remaining(deadline),
                ),
            )

            history.append(
                {
                    "stage": f"review_{iteration}",
                    "result": review.to_dict(),
                }
            )

            if not review.ok:
                return AgentLoopResult(
                    ok=False,
                    iterations=iteration,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    final_test=test,
                    history=history,
                    error=(
                        review.error
                        or "mini-SWE review failed."
                    ),
                )

            # ----------------------------------------------
            # AIDER REPAIR
            # ----------------------------------------------

            repair_task = self._repair_prompt(
                original_task=task,
                review=review.output,
                test=test,
            )

            repair = self.aider.run(
                task=repair_task,
                cwd=self.workspace,
                timeout=min(
                    self.config.aider_timeout,
                    self._remaining(deadline),
                ),
            )

            history.append(
                {
                    "stage": f"aider_repair_{iteration}",
                    "result": repair.to_dict(),
                }
            )

            if not repair.ok:
                return AgentLoopResult(
                    ok=False,
                    iterations=iteration,
                    elapsed_seconds=(
                        time.monotonic()
                        - started
                    ),
                    final_test=test,
                    history=history,
                    error=(
                        repair.error
                        or "Aider repair failed."
                    ),
                )

        # --------------------------------------------------
        # FINAL REPAIR VERIFICATION
        # --------------------------------------------------

        # The loop tests before each repair. Verify the last
        # successful repair before reporting that iterations
        # were exhausted.
        if (
            history
            and history[-1].get("stage", "").startswith(
                "aider_repair_"
            )
        ):
            if time.monotonic() >= deadline:
                return AgentLoopResult(
                    ok=False,
                    iterations=self.config.max_iterations,
                    elapsed_seconds=(
                        time.monotonic() - started
                    ),
                    final_test=last_test,
                    history=history,
                    error=(
                        "Global coding-agent timeout "
                        "was exceeded before final verification."
                    ),
                )

            verification = self._run_test(
                test_command,
                deadline,
            )
            last_test = verification

            history.append(
                {
                    "stage": "test_final_verification",
                    "result": {
                        "passed": verification.passed,
                        "command": verification.command,
                        "output": verification.output,
                        "returncode": verification.returncode,
                        "timed_out": verification.timed_out,
                    },
                }
            )

            if verification.passed:
                return AgentLoopResult(
                    ok=True,
                    iterations=self.config.max_iterations,
                    elapsed_seconds=(
                        time.monotonic() - started
                    ),
                    final_test=verification,
                    history=history,
                )

            if (
                verification.timed_out
                and self.config.stop_on_test_timeout
            ):
                return AgentLoopResult(
                    ok=False,
                    iterations=self.config.max_iterations,
                    elapsed_seconds=(
                        time.monotonic() - started
                    ),
                    final_test=verification,
                    history=history,
                    error=(
                        "Final verification test exceeded "
                        "its timeout; repair loop stopped."
                    ),
                )

        # --------------------------------------------------
        # MAX ITERATIONS
        # --------------------------------------------------

        return AgentLoopResult(
            ok=False,
            iterations=self.config.max_iterations,
            elapsed_seconds=(
                time.monotonic()
                - started
            ),
            final_test=last_test,
            history=history,
            error=(
                "Maximum coding repair iterations "
                "were reached without a passing test."
            ),
        )
```

---

## `core/agents/test_runner.py`

```python
from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass


@dataclass(slots=True)
class TestResult:
    passed: bool
    command: str
    output: str
    returncode: int
    timed_out: bool = False


class TestRunner:
    def __init__(
        self,
        default_timeout: int = 60,
    ) -> None:
        self.default_timeout = default_timeout

    def run(
        self,
        command: str,
        cwd: str,
        timeout: int | None = None,
    ) -> TestResult:
        timeout = timeout or self.default_timeout

        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                shell=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )

            try:
                output, _ = process.communicate(
                    timeout=timeout
                )
            except subprocess.TimeoutExpired:
                if process.poll() is None:
                    os.killpg(
                        process.pid,
                        signal.SIGKILL,
                    )

                output, _ = process.communicate()

                return TestResult(
                    passed=False,
                    command=command,
                    output=output or "",
                    returncode=-1,
                    timed_out=True,
                )

            return TestResult(
                passed=process.returncode == 0,
                command=command,
                output=output or "",
                returncode=process.returncode,
            )

        except OSError as exc:
            return TestResult(
                passed=False,
                command=command,
                output=str(exc),
                returncode=-1,
            )
```

---

## `core/compute/__init__.py`

```python
from .manager import ComputeManager
from .types import (
    AcceleratorKind,
    ComputePlan,
    ComputeRequest,
    DeviceInfo,
    TaskKind,
)

__all__ = [
    "AcceleratorKind",
    "ComputeManager",
    "ComputePlan",
    "ComputeRequest",
    "DeviceInfo",
    "TaskKind",
]
```

---

## `core/compute/backends/__init__.py`

```python
from .cpu import is_available
from .llama_cpp import server_arguments
from .pytorch import best_device

__all__ = [
    "best_device",
    "is_available",
    "server_arguments",
]
```

---

## `core/compute/backends/cpu.py`

```python
def is_available() -> bool:
    return True
```

---

## `core/compute/backends/llama_cpp.py`

```python
from __future__ import annotations

from ..types import ComputePlan


def server_arguments(
    plan: ComputePlan,
    explicit_gpu_layers: str | int | None = None,
) -> list[str]:
    """
    Convert a Baxx compute plan into llama.cpp arguments.

    Baxx decides the preferred execution class.
    llama.cpp decides the actual GPU/CPU memory split.
    """

    if plan.accelerator.value == "cpu":
        return [
            "--gpu-layers",
            "0",
            "--fit",
            "off",
        ]

    gpu_layers = (
        explicit_gpu_layers
        if explicit_gpu_layers is not None
        else "auto"
    )

    return [
        "--gpu-layers",
        str(gpu_layers),
        "--fit",
        "on",
    ]
```

---

## `core/compute/backends/pytorch.py`

```python
from __future__ import annotations


def best_device(
    preferred: str = "auto",
) -> str:
    """
    Return a PyTorch-compatible device string.
    """

    try:
        import torch
    except Exception:
        return "cpu"

    preferred = preferred.lower()

    if preferred == "cpu":
        return "cpu"

    try:
        if preferred in {"auto", "cuda", "rocm"}:
            if torch.cuda.is_available():
                return "cuda"
    except Exception:
        pass

    try:
        if preferred in {"auto", "xpu"}:
            xpu = getattr(
                torch,
                "xpu",
                None,
            )

            if (
                xpu is not None
                and xpu.is_available()
            ):
                return "xpu"
    except Exception:
        pass

    try:
        if preferred in {"auto", "metal"}:
            mps = getattr(
                torch.backends,
                "mps",
                None,
            )

            if (
                mps is not None
                and mps.is_available()
            ):
                return "mps"
    except Exception:
        pass

    return "cpu"
```

---

## `core/compute/capabilities.py`

```python
from __future__ import annotations

import importlib.util
import shutil
import subprocess
from dataclasses import dataclass
from typing import Iterable

from .types import AcceleratorKind, DeviceInfo


@dataclass(frozen=True)
class CapabilitySnapshot:
    devices: tuple[DeviceInfo, ...]
    python_ml_backends: tuple[str, ...] = ()

    def accelerators(self) -> tuple[AcceleratorKind, ...]:
        seen: list[AcceleratorKind] = []

        for device in self.devices:
            if device.accelerator not in seen:
                seen.append(device.accelerator)

        return tuple(seen)

    def has_accelerator(self) -> bool:
        return any(
            device.accelerator != AcceleratorKind.CPU
            and device.available
            for device in self.devices
        )

    def devices_for(
        self,
        accelerator: AcceleratorKind,
    ) -> tuple[DeviceInfo, ...]:
        return tuple(
            device
            for device in self.devices
            if device.accelerator == accelerator
            and device.available
        )


class CapabilityDetector:
    """
    Detect available compute devices without forcing heavyweight
    ML imports.
    """

    def detect(self) -> CapabilitySnapshot:
        devices: list[DeviceInfo] = [
            DeviceInfo(
                device_id="cpu",
                accelerator=AcceleratorKind.CPU,
                name="CPU",
            )
        ]

        devices.extend(self._detect_nvidia())
        devices.extend(self._detect_rocm())
        devices.extend(self._detect_torch_accelerators())

        return CapabilitySnapshot(
            devices=self._deduplicate(devices),
            python_ml_backends=self._detect_python_ml_backends(),
        )

    @staticmethod
    def _run(
        command: list[str],
        timeout: float = 2.0,
    ) -> str:
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""

        if result.returncode != 0:
            return ""

        return result.stdout.strip()

    def _detect_nvidia(self) -> list[DeviceInfo]:
        if shutil.which("nvidia-smi") is None:
            return []

        output = self._run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ]
        )

        devices: list[DeviceInfo] = []

        for line in output.splitlines():
            parts = [part.strip() for part in line.split(",")]

            if len(parts) != 4:
                continue

            index, name, total, free = parts

            try:
                total_mib = int(float(total))
                free_mib = int(float(free))
            except ValueError:
                total_mib = None
                free_mib = None

            devices.append(
                DeviceInfo(
                    device_id=f"CUDA{index}",
                    accelerator=AcceleratorKind.CUDA,
                    name=name,
                    total_memory_mib=total_mib,
                    free_memory_mib=free_mib,
                    metadata={"index": index},
                )
            )

        return devices

    def _detect_rocm(self) -> list[DeviceInfo]:
        command = None

        if shutil.which("rocm-smi"):
            command = ["rocm-smi", "--showproductname"]
        elif shutil.which("rocminfo"):
            command = ["rocminfo"]

        if command is None:
            return []

        output = self._run(command, timeout=4.0)

        if not output:
            return []

        matches = []

        for line in output.splitlines():
            text = line.strip()
            lowered = text.lower()

            if "gpu" in lowered or "gfx" in lowered:
                matches.append(text)

        if not matches:
            return []

        return [
            DeviceInfo(
                device_id="ROCM0",
                accelerator=AcceleratorKind.ROCM,
                name=matches[0][:160],
            )
        ]

    def _detect_torch_accelerators(self) -> list[DeviceInfo]:
        if importlib.util.find_spec("torch") is None:
            return []

        try:
            import torch
        except Exception:
            return []

        devices: list[DeviceInfo] = []

        try:
            xpu = getattr(torch, "xpu", None)

            if xpu is not None and xpu.is_available():
                for index in range(xpu.device_count()):
                    devices.append(
                        DeviceInfo(
                            device_id=f"XPU{index}",
                            accelerator=AcceleratorKind.XPU,
                            name=f"Intel XPU {index}",
                        )
                    )
        except Exception:
            pass

        try:
            mps = getattr(torch.backends, "mps", None)

            if mps is not None and mps.is_available():
                devices.append(
                    DeviceInfo(
                        device_id="MPS0",
                        accelerator=AcceleratorKind.METAL,
                        name="Apple Metal (MPS)",
                    )
                )
        except Exception:
            pass

        return devices

    @staticmethod
    def _detect_python_ml_backends() -> tuple[str, ...]:
        available = []

        if importlib.util.find_spec("torch") is not None:
            available.append("pytorch")

        if importlib.util.find_spec("ray") is not None:
            available.append("ray")

        return tuple(available)

    @staticmethod
    def _deduplicate(
        devices: Iterable[DeviceInfo],
    ) -> tuple[DeviceInfo, ...]:
        result: list[DeviceInfo] = []
        seen: set[str] = set()

        for device in devices:
            if device.device_id in seen:
                continue

            seen.add(device.device_id)
            result.append(device)

        return tuple(result)
```

---

## `core/compute/manager.py`

```python
from __future__ import annotations

from .capabilities import (
    CapabilityDetector,
    CapabilitySnapshot,
)
from .policy import ComputePolicy
from .types import (
    AcceleratorKind,
    ComputePlan,
    ComputeRequest,
)


class ComputeManager:
    """
    Central compute abstraction for Baxx.
    """

    def __init__(self):
        self._detector = CapabilityDetector()
        self._snapshot = self._detector.detect()
        self._policy = ComputePolicy(
            self._snapshot
        )

    @property
    def capabilities(self) -> CapabilitySnapshot:
        return self._snapshot

    def refresh(self) -> CapabilitySnapshot:
        self._snapshot = self._detector.detect()
        self._policy = ComputePolicy(
            self._snapshot
        )
        return self._snapshot

    def plan(
        self,
        request: ComputeRequest,
    ) -> ComputePlan:
        return self._policy.plan(request)

    def summary(self) -> dict:
        return {
            "devices": [
                {
                    "id": device.device_id,
                    "accelerator": device.accelerator.value,
                    "name": device.name,
                    "total_memory_mib": device.total_memory_mib,
                    "free_memory_mib": device.free_memory_mib,
                    "available": device.available,
                }
                for device in self._snapshot.devices
            ],
            "python_ml_backends": list(
                self._snapshot.python_ml_backends
            ),
        }
```

---

## `core/compute/policy.py`

```python
from __future__ import annotations

import os

from .capabilities import CapabilitySnapshot
from .types import (
    AcceleratorKind,
    ComputePlan,
    ComputeRequest,
    TaskKind,
)


class ComputePolicy:
    """
    Decide where a task should run.

    Baxx chooses the backend.
    Mature backends perform the actual acceleration.
    """

    def __init__(self, capabilities: CapabilitySnapshot):
        self.capabilities = capabilities

    def plan(self, request: ComputeRequest) -> ComputePlan:
        kind = self._normalize_kind(request.kind)

        preferred = self._normalize_accelerator(
            request.preferred_accelerator
        )

        env_preferred = os.getenv(
            "BAXX_ACCELERATOR",
            "",
        ).strip().lower()

        if env_preferred:
            preferred = self._normalize_accelerator(
                env_preferred
            )

        if kind == TaskKind.LLM:
            return self._plan_llm(
                request,
                preferred,
            )

        if kind == TaskKind.ML:
            return self._plan_ml(
                request,
                preferred,
            )

        if kind in {
            TaskKind.CODE,
            TaskKind.DATA,
            TaskKind.BROWSER,
            TaskKind.AGENT,
        }:
            return ComputePlan(
                task_kind=kind.value,
                backend=request.backend or "cpu",
                accelerator=AcceleratorKind.CPU,
                reason="System/orchestration workload is CPU-native.",
            )

        if request.gpu_required or preferred != AcceleratorKind.AUTO:
            accelerator = self._choose_accelerator(
                preferred,
                request,
            )

            if (
                accelerator == AcceleratorKind.CPU
                and request.gpu_required
            ):
                raise RuntimeError(
                    "GPU acceleration was required, "
                    "but no compatible accelerator is available."
                )

            return ComputePlan(
                task_kind=kind.value,
                backend=request.backend or "auto",
                accelerator=accelerator,
                reason="Explicit accelerator preference/request.",
            )

        return ComputePlan(
            task_kind=kind.value,
            backend=request.backend or "cpu",
            accelerator=AcceleratorKind.CPU,
            reason="Safe default for arbitrary workloads.",
        )

    def _plan_llm(
        self,
        request: ComputeRequest,
        preferred: AcceleratorKind,
    ) -> ComputePlan:
        accelerator = self._choose_accelerator(
            preferred,
            request,
        )

        if accelerator != AcceleratorKind.CPU:
            return ComputePlan(
                task_kind=TaskKind.LLM.value,
                backend=request.backend or "llama.cpp",
                accelerator=accelerator,
                device_ids=tuple(
                    device.device_id
                    for device in self.capabilities.devices
                    if device.accelerator == accelerator
                ),
                gpu_layers="auto",
                fit=True,
                reason=(
                    "GPU-first LLM plan; llama.cpp handles "
                    "memory fitting and CPU/GPU hybrid offload."
                ),
            )

        if request.gpu_required and not request.allow_cpu_fallback:
            raise RuntimeError(
                "LLM GPU acceleration was required, "
                "but no accelerator is available."
            )

        return ComputePlan(
            task_kind=TaskKind.LLM.value,
            backend=request.backend or "llama.cpp",
            accelerator=AcceleratorKind.CPU,
            gpu_layers=0,
            fit=False,
            reason="No usable accelerator; CPU fallback.",
        )

    def _plan_ml(
        self,
        request: ComputeRequest,
        preferred: AcceleratorKind,
    ) -> ComputePlan:
        accelerator = self._choose_accelerator(
            preferred,
            request,
        )

        if accelerator != AcceleratorKind.CPU:
            return ComputePlan(
                task_kind=TaskKind.ML.value,
                backend=request.backend or "pytorch",
                accelerator=accelerator,
                reason="Accelerator-first ML plan.",
            )

        if request.gpu_required and not request.allow_cpu_fallback:
            raise RuntimeError(
                "ML GPU acceleration was required, "
                "but no accelerator is available."
            )

        return ComputePlan(
            task_kind=TaskKind.ML.value,
            backend=request.backend or "pytorch",
            accelerator=AcceleratorKind.CPU,
            reason="No compatible ML accelerator; CPU fallback.",
        )

    def _choose_accelerator(
        self,
        preferred: AcceleratorKind,
        request: ComputeRequest,
    ) -> AcceleratorKind:
        if preferred == AcceleratorKind.CPU:
            return AcceleratorKind.CPU

        if preferred != AcceleratorKind.AUTO:
            if self.capabilities.devices_for(preferred):
                return preferred

            if not request.allow_cpu_fallback:
                raise RuntimeError(
                    f"Requested accelerator "
                    f"'{preferred.value}' is unavailable."
                )

            return AcceleratorKind.CPU

        # Current preference order.
        # This can later become utilization/memory/power aware.
        for candidate in (
            AcceleratorKind.CUDA,
            AcceleratorKind.ROCM,
            AcceleratorKind.XPU,
            AcceleratorKind.METAL,
        ):
            if self.capabilities.devices_for(candidate):
                return candidate

        return AcceleratorKind.CPU

    @staticmethod
    def _normalize_kind(
        value: TaskKind | str,
    ) -> TaskKind:
        if isinstance(value, TaskKind):
            return value

        try:
            return TaskKind(str(value).lower())
        except ValueError:
            return TaskKind.GENERIC

    @staticmethod
    def _normalize_accelerator(
        value: AcceleratorKind | str,
    ) -> AcceleratorKind:
        if isinstance(value, AcceleratorKind):
            return value

        try:
            return AcceleratorKind(str(value).lower())
        except ValueError as exc:
            raise ValueError(
                f"Unsupported accelerator '{value}'."
            ) from exc
```

---

## `core/compute/types.py`

```python
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class TaskKind(str, Enum):
    GENERIC = "generic"
    LLM = "llm"
    ML = "ml"
    CODE = "code"
    DATA = "data"
    BROWSER = "browser"
    AGENT = "agent"


class AcceleratorKind(str, Enum):
    AUTO = "auto"
    CPU = "cpu"
    CUDA = "cuda"
    ROCM = "rocm"
    XPU = "xpu"
    METAL = "metal"


@dataclass(frozen=True)
class DeviceInfo:
    device_id: str
    accelerator: AcceleratorKind
    name: str
    total_memory_mib: int | None = None
    free_memory_mib: int | None = None
    available: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ComputeRequest:
    kind: TaskKind | str = TaskKind.GENERIC
    preferred_accelerator: AcceleratorKind | str = AcceleratorKind.AUTO
    min_memory_mib: int = 0
    gpu_required: bool = False
    allow_cpu_fallback: bool = True
    multi_device: bool = False
    backend: str | None = None
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class ComputePlan:
    task_kind: str
    backend: str
    accelerator: AcceleratorKind
    device_ids: tuple[str, ...] = ()
    gpu_layers: str | int | None = None
    fit: bool | None = None
    reason: str = ""

    @property
    def uses_accelerator(self) -> bool:
        return self.accelerator != AcceleratorKind.CPU

    def summary(self) -> dict[str, Any]:
        return {
            "task_kind": self.task_kind,
            "backend": self.backend,
            "accelerator": self.accelerator.value,
            "device_ids": list(self.device_ids),
            "gpu_layers": self.gpu_layers,
            "fit": self.fit,
            "reason": self.reason,
        }
```

---

## `core/config.py`

```python
from pathlib import Path


# --------------------------------------------------
# Baxx v3 paths
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent

CORE_DIR = BASE_DIR / "core"
TOOLS_DIR = BASE_DIR / "tools"
PROMPTS_DIR = BASE_DIR / "prompts"

MEMORY_FILE = BASE_DIR / "memory.json"
PERMISSIONS_FILE = BASE_DIR / "permissions.json"
SYSTEM_PROMPT_FILE = PROMPTS_DIR / "system.txt"


# --------------------------------------------------
# LLM configuration
# --------------------------------------------------

LLM_SERVER_URL = "http://127.0.0.1:8080"

LLM_COMPLETION_ENDPOINT = f"{LLM_SERVER_URL}/completion"

# Keep this deliberately small initially.
# We will benchmark different values later.
CONTEXT_SIZE = 2048

# Maximum generated tokens for a normal response.
MAX_TOKENS = 256

# Sampling
TEMPERATURE = 0.0
TOP_P = 0.9
TOP_K = 40

# Request timeout in seconds.
LLM_TIMEOUT = 120


# --------------------------------------------------
# Application configuration
# --------------------------------------------------

APP_NAME = "Baxx"
APP_VERSION = "3.0.0"

DEBUG = True


# --------------------------------------------------
# Memory configuration
# --------------------------------------------------

MEMORY_ENABLED = True


# --------------------------------------------------
# Telemetry configuration
# --------------------------------------------------

TELEMETRY_ENABLED = True


def validate():
    """
    Validate basic Baxx configuration.
    """

    if CONTEXT_SIZE <= 0:
        raise ValueError("CONTEXT_SIZE must be greater than zero")

    if MAX_TOKENS <= 0:
        raise ValueError("MAX_TOKENS must be greater than zero")

    if not 0 <= TEMPERATURE:
        raise ValueError("TEMPERATURE cannot be negative")

    if not 0 < TOP_P <= 1:
        raise ValueError("TOP_P must be between 0 and 1")

    if TOP_K <= 0:
        raise ValueError("TOP_K must be greater than zero")

    if LLM_TIMEOUT <= 0:
        raise ValueError("LLM_TIMEOUT must be greater than zero")


if __name__ == "__main__":
    validate()

    print(f"{APP_NAME} v{APP_VERSION}")
    print(f"Base directory : {BASE_DIR}")
    print(f"LLM server     : {LLM_SERVER_URL}")
    print(f"Context size   : {CONTEXT_SIZE}")
    print(f"Max tokens     : {MAX_TOKENS}")
    print(f"Memory         : {MEMORY_ENABLED}")
    print(f"Telemetry      : {TELEMETRY_ENABLED}")
```

---

## `core/conversation.py`

```python
from dataclasses import dataclass
from typing import List


@dataclass
class Message:
    role: str
    content: str


class Conversation:

    def __init__(
        self,
        max_turns: int = 6,
        max_chars: int = 6000,
        system_prompt: str = "",
    ):
        self.max_turns = max_turns
        self.max_chars = max_chars
        self.system_prompt = system_prompt.strip()

        self.messages: List[Message] = []

    # --------------------------------------------------
    # MESSAGE MANAGEMENT
    # --------------------------------------------------

    def add_user(self, content: str):
        self._add("user", content)

    def add_assistant(self, content: str):
        self._add("assistant", content)

    def _add(self, role: str, content: str):

        content = str(content).strip()

        if not content:
            return

        self.messages.append(
            Message(
                role=role,
                content=content,
            )
        )

        self._trim()

    # --------------------------------------------------
    # KEEP CONTEXT SMALL
    # --------------------------------------------------

    def _trim(self):

        # Keep only complete user/assistant turns.
        max_messages = self.max_turns * 2

        if len(self.messages) > max_messages:
            self.messages = self.messages[
                -max_messages:
            ]

        # Also enforce a character limit.
        while (
            self._message_chars() > self.max_chars
            and len(self.messages) > 2
        ):
            self.messages.pop(0)

    def _message_chars(self):

        total = 0

        for message in self.messages:
            total += len(message.content)

        return total

    # --------------------------------------------------
    # CONTEXT
    # --------------------------------------------------

    def build_prompt(self):

        parts = []

        if self.system_prompt:
            parts.append(
                "System:\n"
                + self.system_prompt
            )

        for message in self.messages:

            if message.role == "user":
                label = "User"

            elif message.role == "assistant":
                label = "Assistant"

            else:
                label = message.role.capitalize()

            parts.append(
                f"{label}:\n"
                f"{message.content}"
            )

        # Leave the model positioned for the answer.
        parts.append("Assistant:")

        return "\n\n".join(parts)

    # --------------------------------------------------
    # INSPECTION
    # --------------------------------------------------

    def get_messages(self):

        return [
            {
                "role": message.role,
                "content": message.content,
            }
            for message in self.messages
        ]

    def get_turns(self):

        turns = []

        i = 0

        while i < len(self.messages):

            if (
                i + 1 < len(self.messages)
                and self.messages[i].role == "user"
                and self.messages[i + 1].role == "assistant"
            ):

                turns.append({
                    "user": self.messages[i].content,
                    "assistant": self.messages[i + 1].content,
                })

                i += 2

            else:
                i += 1

        return turns

    def last_user_message(self):

        for message in reversed(self.messages):

            if message.role == "user":
                return message.content

        return ""

    def last_assistant_message(self):

        for message in reversed(self.messages):

            if message.role == "assistant":
                return message.content

        return ""

    def clear(self):

        self.messages.clear()

    def __len__(self):

        return len(self.messages)


def test_conversation():

    conversation = Conversation(
        max_turns=2,
        max_chars=500,
        system_prompt=(
            "You are Baxx, a concise local assistant."
        ),
    )

    conversation.add_user(
        "What is an ESP32?"
    )

    conversation.add_assistant(
        "The ESP32 is a low-cost microcontroller "
        "with Wi-Fi and Bluetooth."
    )

    conversation.add_user(
        "Does it support Bluetooth?"
    )

    conversation.add_assistant(
        "Yes."
    )

    print("===== MESSAGES =====")

    for message in conversation.get_messages():
        print(message)

    print("\n===== PROMPT =====")
    print(conversation.build_prompt())

    print("\n===== LAST USER =====")
    print(conversation.last_user_message())

    print("\n===== LENGTH =====")
    print(len(conversation))


if __name__ == "__main__":
    test_conversation()
```

---

## `core/facts.py`

```python
"""Small trusted factual references for common hardware."""


FACTS = {
    "esp32": (
        "ESP32 is a family of microcontrollers from Espressif Systems. "
        "Many ESP32 variants provide Wi-Fi and Bluetooth connectivity. "
        "CPU architecture and exact peripherals depend on the specific ESP32 variant."
    ),

    "lora": (
        "LoRa is a long-range, low-power wireless communication technology. "
        "LoRa modules use LoRa radios for communication; LoRa itself is not a microcontroller."
    ),
}


def get_reference(text: str) -> str:
    lowered = text.lower()
    matches = []

    for keyword, fact in FACTS.items():
        if keyword in lowered:
            matches.append(fact)

    return "\n".join(matches)


def get_direct_answer(text: str):
    """Return a deterministic answer for a small set of exact facts."""

    normalized = " ".join(
        text.lower().strip().rstrip("?!.").split()
    )

    answers = {
        "what is an esp32":
            "ESP32 is a family of microcontrollers from Espressif Systems. "
            "Many variants provide Wi-Fi and Bluetooth, while CPU architecture "
            "and peripherals depend on the specific variant.",

        "what is esp32":
            "ESP32 is a family of microcontrollers from Espressif Systems. "
            "Many variants provide Wi-Fi and Bluetooth, while CPU architecture "
            "and peripherals depend on the specific variant.",

        "what is lora":
            "LoRa is a long-range, low-power wireless communication technology. "
            "LoRa radios are used for long-distance data communication.",

        "what is lo-ra":
            "LoRa is a long-range, low-power wireless communication technology. "
            "LoRa radios are used for long-distance data communication.",
    }

    return answers.get(normalized)
```

---

## `core/integration/__init__.py`

```python

```

---

## `core/integration/manager.py`

```python
from __future__ import annotations

from .models import (
    IntegrationState,
    ToolRecord,
)
from .registry import IntegrationRegistry


class IntegrationManager:
    def __init__(
        self,
        registry: IntegrationRegistry | None = None,
    ) -> None:
        self.registry = (
            registry
            or IntegrationRegistry()
        )

    def discover(
        self,
        name: str,
        version: str = "",
        description: str = "",
    ) -> ToolRecord:

        return self.registry.discover(
            name=name,
            version=version,
            description=description,
        )

    def record_usage(
        self,
        name: str,
        capability: str,
        workflow: str,
        success: bool,
    ) -> ToolRecord:

        return self.registry.record_usage(
            name=name,
            capability=capability,
            workflow=workflow,
            success=success,
        )

    def proposal(
        self,
        name: str,
    ) -> dict:
        return self.registry.create_proposal(name)

    def approve(
        self,
        name: str,
        capabilities: list[str],
    ) -> ToolRecord:

        return self.registry.approve(
            name,
            capabilities,
        )

    def is_integrated(
        self,
        name: str,
    ) -> bool:

        record = self.registry.get(name)

        return bool(
            record
            and record.state
            == IntegrationState.INTEGRATED
        )
```

---

## `core/integration/models.py`

```python
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum


class IntegrationState(str, Enum):
    DISCOVERED = "discovered"
    EVIDENCE_FOUND = "evidence_found"
    PROPOSED = "proposed"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    INTEGRATED = "integrated"
    DISABLED = "disabled"


@dataclass
class ToolEvidence:
    total_uses: int = 0
    successful_uses: int = 0
    failed_uses: int = 0
    capability_usage: dict[str, int] | None = None
    workflow_usage: dict[str, int] | None = None

    def __post_init__(self) -> None:
        if self.capability_usage is None:
            self.capability_usage = {}

        if self.workflow_usage is None:
            self.workflow_usage = {}

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ToolRecord:
    name: str
    version: str = ""
    description: str = ""
    state: IntegrationState = (
        IntegrationState.DISCOVERED
    )
    capabilities: list[str] | None = None
    evidence: ToolEvidence | None = None
    confidence: float = 0.0

    def __post_init__(self) -> None:
        if self.capabilities is None:
            self.capabilities = []

        if self.evidence is None:
            self.evidence = ToolEvidence()

    def to_dict(self) -> dict:
        data = asdict(self)
        data["state"] = self.state.value
        return data
```

---

## `core/integration/registry.py`

```python
from __future__ import annotations

import errno
from copy import deepcopy
import json
import math
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .models import IntegrationState, ToolEvidence, ToolRecord


class RegistryLoadError(RuntimeError):
    """Raised when an existing registry cannot be read safely."""


class IntegrationRegistry:
    def __init__(
        self,
        path: str | Path = "data/integrations/registry.json",
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        self._records: dict[str, ToolRecord] = {}

        with self._file_lock():
            self._load()

    @contextmanager
    def _file_lock(self, timeout: float = 30.0) -> Iterator[None]:
        """Acquire an exclusive cross-process lock on a sidecar file."""
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)

        with self._lock_path.open("a+b") as lock_file:
            if os.name == "nt":
                import msvcrt

                # Ensure byte zero exists before attempting to lock it.
                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()

                retry_interval = 0.05
                deadline = time.monotonic() + timeout

                while True:
                    lock_file.seek(0)
                    try:
                        msvcrt.locking(
                            lock_file.fileno(),
                            msvcrt.LK_NBLCK,
                            1,
                        )
                        break
                    except OSError as exc:
                        busy_errnos = {
                            errno.EACCES,
                            errno.EAGAIN,
                            errno.EDEADLK,
                        }
                        if (
                            exc.errno not in busy_errnos
                            and getattr(exc, "winerror", None) != 33
                        ):
                            raise

                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError(
                                f"Timed out after {timeout:.0f}s waiting "
                                f"for registry lock: {self._lock_path}"
                            ) from exc

                        time.sleep(min(retry_interval, remaining))

                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(
                        lock_file.fileno(),
                        msvcrt.LK_UNLCK,
                        1,
                    )
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _load(self) -> None:
        """Load and validate the registry. Caller must hold _file_lock()."""
        import math

        try:
            raw_text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self._records = {}
            return
        except OSError as exc:
            raise RegistryLoadError(
                f"Cannot read registry {self.path}: {exc}"
            ) from exc

        try:
            raw = json.loads(raw_text)
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise RegistryLoadError(
                f"Registry JSON is malformed: {self.path}"
            ) from exc

        if not isinstance(raw, dict):
            raise RegistryLoadError(
                f"Registry root must be a JSON object: {self.path}"
            )

        def require_string(value, field: str) -> str:
            if not isinstance(value, str):
                raise ValueError(f"{field} must be a string")
            return value

        def require_count(value, field: str) -> int:
            if type(value) is not int or value < 0:
                raise ValueError(
                    f"{field} must be a non-negative integer"
                )
            return value

        def validate_usage(value, field: str) -> dict[str, int]:
            if not isinstance(value, dict):
                raise ValueError(f"{field} must be an object")

            result = {}
            for key, count in value.items():
                if not isinstance(key, str):
                    raise ValueError(f"{field} keys must be strings")
                result[key] = require_count(count, f"{field}[{key!r}]")
            return result

        records: dict[str, ToolRecord] = {}

        try:
            for name, data in raw.items():
                require_string(name, "record key")

                if not isinstance(data, dict):
                    raise ValueError(
                        f"Record {name!r} must be an object"
                    )

                record_name = require_string(
                    data.get("name", name),
                    f"name for {name!r}",
                )
                if record_name != name:
                    raise ValueError(
                        f"Record name {record_name!r} does not match "
                        f"its key {name!r}"
                    )

                version = require_string(
                    data.get("version", ""),
                    f"version for {name!r}",
                )
                description = require_string(
                    data.get("description", ""),
                    f"description for {name!r}",
                )

                state_value = require_string(
                    data.get("state", IntegrationState.DISCOVERED.value),
                    f"state for {name!r}",
                )
                state = IntegrationState(state_value)

                capabilities = data.get("capabilities", [])
                if (
                    not isinstance(capabilities, list)
                    or not all(isinstance(item, str) for item in capabilities)
                ):
                    raise ValueError(
                        f"Capabilities for {name!r} must be a list of strings"
                    )

                evidence_data = data.get("evidence", {})
                if not isinstance(evidence_data, dict):
                    raise ValueError(
                        f"Evidence for {name!r} must be an object"
                    )

                total_uses = require_count(
                    evidence_data.get("total_uses", 0),
                    f"total_uses for {name!r}",
                )
                successful_uses = require_count(
                    evidence_data.get("successful_uses", 0),
                    f"successful_uses for {name!r}",
                )
                failed_uses = require_count(
                    evidence_data.get("failed_uses", 0),
                    f"failed_uses for {name!r}",
                )

                capability_usage = validate_usage(
                    evidence_data.get("capability_usage", {}),
                    f"capability_usage for {name!r}",
                )
                workflow_usage = validate_usage(
                    evidence_data.get("workflow_usage", {}),
                    f"workflow_usage for {name!r}",
                )

                confidence_value = data.get("confidence", 0.0)
                if (
                    isinstance(confidence_value, bool)
                    or not isinstance(confidence_value, (int, float))
                ):
                    raise ValueError(
                        f"Confidence for {name!r} must be numeric"
                    )

                confidence = float(confidence_value)
                if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
                    raise ValueError(
                        f"Confidence for {name!r} must be finite "
                        "and between 0.0 and 1.0"
                    )

                records[name] = ToolRecord(
                    name=record_name,
                    version=version,
                    description=description,
                    state=state,
                    capabilities=list(capabilities),
                    evidence=ToolEvidence(
                        total_uses=total_uses,
                        successful_uses=successful_uses,
                        failed_uses=failed_uses,
                        capability_usage=capability_usage,
                        workflow_usage=workflow_usage,
                    ),
                    confidence=confidence,
                )

        except (TypeError, ValueError, KeyError, OverflowError) as exc:
            raise RegistryLoadError(
                f"Registry contains an invalid record: {self.path}: {exc}"
            ) from exc

        # Update the cache only after the complete file passes validation.
        self._records = records

    def _save(self) -> None:
        """Atomically save the registry. Caller must hold _file_lock()."""
        payload = {
            name: record.to_dict()
            for name, record in self._records.items()
        }
        encoded = json.dumps(payload, indent=2, ensure_ascii=False)

        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=self.path.parent,
        )
        temporary = Path(temporary_name)

        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(encoded)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())

            os.replace(temporary, self.path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def discover(
        self,
        name: str,
        version: str = "",
        description: str = "",
    ) -> ToolRecord:
        with self._file_lock():
            self._load()
            if name not in self._records:
                self._records[name] = ToolRecord(
                    name=name,
                    version=version,
                    description=description,
                )
            self._save()
            return deepcopy(self._records[name])

    def record_usage(
        self,
        name: str,
        capability: str,
        workflow: str,
        success: bool,
    ) -> ToolRecord:
        with self._file_lock():
            self._load()
            record = self._records.get(name)

            if record is None:
                record = ToolRecord(name=name)
                self._records[name] = record

            evidence = record.evidence
            evidence.total_uses += 1

            if success:
                evidence.successful_uses += 1
            else:
                evidence.failed_uses += 1

            evidence.capability_usage[capability] = (
                evidence.capability_usage.get(capability, 0) + 1
            )
            evidence.workflow_usage[workflow] = (
                evidence.workflow_usage.get(workflow, 0) + 1
            )

            if record.state == IntegrationState.DISCOVERED:
                record.state = IntegrationState.EVIDENCE_FOUND

            self._save()
            return deepcopy(record)

    def get(self, name: str) -> ToolRecord | None:
        with self._file_lock():
            self._load()
            record = self._records.get(name)
            return deepcopy(record) if record is not None else None

    def all(self) -> tuple[ToolRecord, ...]:
        with self._file_lock():
            self._load()
            return tuple(deepcopy(record) for record in self._records.values())

    def create_proposal(
        self,
        name: str,
    ) -> dict:
        """Build and persist a proposal from one lock-protected evidence snapshot."""
        with self._file_lock():
            self._load()

            record = self._records.get(name)
            if record is None:
                raise KeyError(f"Unknown tool: {name}")

            allowed_states = {
                IntegrationState.DISCOVERED,
                IntegrationState.EVIDENCE_FOUND,
                IntegrationState.PROPOSED,
                IntegrationState.AWAITING_APPROVAL,
            }
            if record.state not in allowed_states:
                raise ValueError(
                    f"Cannot create a proposal for {name!r} "
                    f"while in state {record.state.value}"
                )

            evidence = record.evidence

            if evidence.total_uses == 0:
                confidence = 0.0
                proposed_capabilities = []
                evidence_data = {
                    "total_uses": 0,
                    "successful_uses": 0,
                    "failed_uses": 0,
                }
                reason = (
                    "No prior usage evidence exists. "
                    "Baxx will not guess how this tool "
                    "should be integrated."
                )
            else:
                usage_score = min(evidence.total_uses / 10.0, 1.0)
                success_rate = (
                    evidence.successful_uses / evidence.total_uses
                )
                capability_score = min(
                    len(evidence.capability_usage) / 3.0,
                    1.0,
                )

                confidence = round(
                    0.45 * usage_score
                    + 0.35 * success_rate
                    + 0.20 * capability_score,
                    2,
                )

                proposed_capabilities = [
                    capability
                    for capability, _count in sorted(
                        evidence.capability_usage.items(),
                        key=lambda item: item[1],
                        reverse=True,
                    )
                ]

                evidence_data = {
                    "total_uses": evidence.total_uses,
                    "successful_uses": evidence.successful_uses,
                    "failed_uses": evidence.failed_uses,
                    "workflows": dict(evidence.workflow_usage),
                    "capability_usage": dict(evidence.capability_usage),
                }
                reason = None

            record.confidence = confidence
            record.state = IntegrationState.AWAITING_APPROVAL
            self._save()

            result = {
                "tool": record.name,
                "state": record.state.value,
                "confidence": confidence,
                "proposed_capabilities": proposed_capabilities,
                "evidence": evidence_data,
                "requires_user_approval": True,
            }

            if reason is not None:
                result["reason"] = reason

            return result

    def approve(
        self,
        name: str,
        capabilities: list[str],
    ) -> ToolRecord:
        with self._file_lock():
            self._load()
            record = self._records.get(name)
            if record is None:
                raise KeyError(f"Unknown tool: {name}")

            if record.state != IntegrationState.AWAITING_APPROVAL:
                raise ValueError(
                    f"Tool {name!r} must have a pending proposal before "
                    f"approval (current state: {record.state.value})"
                )

            if not isinstance(capabilities, list) or not capabilities:
                raise ValueError("At least one capability must be supplied")

            cleaned = []
            for capability in capabilities:
                if not isinstance(capability, str) or not capability.strip():
                    raise ValueError("Capabilities must be non-empty strings")
                cleaned.append(capability.strip())

            record.capabilities = sorted(set(cleaned))
            record.state = IntegrationState.APPROVED
            self._save()
            return deepcopy(record)

    def mark_integrated(self, name: str) -> ToolRecord:
        with self._file_lock():
            self._load()
            record = self._records.get(name)
            if record is None:
                raise KeyError(f"Unknown tool: {name}")

            if record.state != IntegrationState.APPROVED:
                raise ValueError(
                    f"Tool {name!r} must be approved before integration "
                    f"(current state: {record.state.value})"
                )

            record.state = IntegrationState.INTEGRATED
            self._save()
            return deepcopy(record)

    def disable(self, name: str) -> ToolRecord:
        with self._file_lock():
            self._load()
            record = self._records[name]
            record.state = IntegrationState.DISABLED
            self._save()
            return deepcopy(record)
```

---

## `core/integration/test_manager.py`

```python
import json
import tempfile
import unittest
from pathlib import Path

from core.integration.manager import IntegrationManager
from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry


class IntegrationManagerProposalTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.path = Path(self.temp_dir.name) / "registry.json"
        self.registry = IntegrationRegistry(self.path)
        self.manager = IntegrationManager(self.registry)

    def test_proposal_without_evidence_does_not_guess_capabilities(self):
        self.manager.discover("new_tool")

        proposal = self.manager.proposal("new_tool")

        self.assertEqual(proposal["tool"], "new_tool")
        self.assertEqual(proposal["confidence"], 0.0)
        self.assertEqual(proposal["proposed_capabilities"], [])
        self.assertTrue(proposal["requires_user_approval"])
        self.assertIn("will not guess", proposal["reason"])
        self.assertEqual(
            proposal["state"],
            IntegrationState.AWAITING_APPROVAL.value,
        )

        saved = IntegrationRegistry(self.path).get("new_tool")
        self.assertEqual(saved.state, IntegrationState.AWAITING_APPROVAL)
        self.assertEqual(saved.confidence, 0.0)

    def test_proposal_confidence_and_evidence_match_usage(self):
        self.manager.discover("known_tool")

        usages = [
            ("read", "workflow_a", True),
            ("read", "workflow_a", True),
            ("write", "workflow_b", True),
            ("execute", "workflow_c", False),
        ]
        for capability, workflow, success in usages:
            self.manager.record_usage(
                "known_tool", capability, workflow, success
            )

        proposal = self.manager.proposal("known_tool")

        # usage_score = 4/10 = 0.4
        # success_rate = 3/4 = 0.75
        # capability_score = 3/3 = 1.0
        # confidence = round(0.45*0.4 + 0.35*0.75 + 0.20*1.0, 2)
        self.assertEqual(proposal["confidence"], 0.64)
        self.assertEqual(
            proposal["proposed_capabilities"],
            ["read", "write", "execute"],
        )
        self.assertEqual(
            proposal["evidence"]["total_uses"],
            4,
        )
        self.assertEqual(
            proposal["evidence"]["successful_uses"],
            3,
        )
        self.assertEqual(
            proposal["evidence"]["failed_uses"],
            1,
        )
        self.assertEqual(
            proposal["evidence"]["capability_usage"],
            {"read": 2, "write": 1, "execute": 1},
        )
        self.assertEqual(
            proposal["evidence"]["workflows"],
            {"workflow_a": 2, "workflow_b": 1, "workflow_c": 1},
        )
        self.assertTrue(proposal["requires_user_approval"])
        self.assertNotIn("reason", proposal)

        saved = IntegrationRegistry(self.path).get("known_tool")
        self.assertEqual(saved.confidence, proposal["confidence"])
        self.assertEqual(saved.state, IntegrationState.AWAITING_APPROVAL)

        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["known_tool"]["confidence"], 0.64)
        self.assertEqual(
            raw["known_tool"]["state"],
            IntegrationState.AWAITING_APPROVAL.value,
        )

    def test_proposal_for_unknown_tool_raises_key_error(self):
        with self.assertRaisesRegex(KeyError, "Unknown tool: missing_tool"):
            self.manager.proposal("missing_tool")


if __name__ == "__main__":
    unittest.main()
```

---

## `core/integration/test_registry.py`

```python
import json
import multiprocessing
import tempfile
import unittest
from pathlib import Path

from core.integration.models import IntegrationState
from core.integration.registry import (
    IntegrationRegistry,
    RegistryLoadError,
)


def _discover_worker(path: str, name: str) -> None:
    IntegrationRegistry(path).discover(name)


class IntegrationRegistryConsistencyTests(unittest.TestCase):
    def test_second_instance_sees_new_record_and_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            first = IntegrationRegistry(path)
            second = IntegrationRegistry(path)

            first.discover("test_tool")
            first.create_proposal("test_tool")
            first.approve("test_tool", ["test_capability"])
            first.mark_integrated("test_tool")

            record = second.get("test_tool")
            self.assertIsNotNone(record)
            self.assertEqual(record.state, IntegrationState.INTEGRATED)

    def test_proposal_cannot_reset_approved_or_later_states(self):
        for state in (
            IntegrationState.APPROVED,
            IntegrationState.INTEGRATED,
            IntegrationState.DISABLED,
        ):
            with self.subTest(state=state.value):
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "registry.json"
                    registry = IntegrationRegistry(path)
                    registry.discover("tool_a")
                    registry.create_proposal("tool_a")
                    registry.approve("tool_a", ["capability"])

                    if state == IntegrationState.INTEGRATED:
                        registry.mark_integrated("tool_a")
                    elif state == IntegrationState.DISABLED:
                        registry.disable("tool_a")

                    before = registry.get("tool_a")
                    with self.assertRaises(ValueError):
                        registry.create_proposal("tool_a")

                    after = registry.get("tool_a")
                    self.assertEqual(after.state, before.state)
                    self.assertEqual(after.capabilities, before.capabilities)

    def test_pending_proposal_can_be_refreshed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)
            registry.discover("tool_a")
            registry.create_proposal("tool_a")

            proposal = registry.create_proposal("tool_a")

            self.assertEqual(
                proposal["state"],
                IntegrationState.AWAITING_APPROVAL.value,
            )

    def test_repeated_discovery_preserves_existing_metadata_and_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)

            registry.discover(
                "tool_a",
                version="1.2",
                description="Original description",
            )
            registry.create_proposal("tool_a")
            registry.approve("tool_a", ["capability_a"])
            registry.mark_integrated("tool_a")

            registry.discover(
                "tool_a",
                version="9.9",
                description="Replacement description",
            )

            record = registry.get("tool_a")
            self.assertEqual(record.version, "1.2")
            self.assertEqual(record.description, "Original description")
            self.assertEqual(record.state, IntegrationState.INTEGRATED)
            self.assertEqual(record.capabilities, ["capability_a"])

    def test_mutating_returned_record_does_not_change_saved_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)
            registry.discover("tool_a")

            returned = registry.get("tool_a")
            returned.state = IntegrationState.DISABLED
            returned.capabilities.append("injected_capability")

            fresh_registry = IntegrationRegistry(path)
            fresh = fresh_registry.get("tool_a")
            self.assertEqual(fresh.state, IntegrationState.DISCOVERED)
            self.assertEqual(fresh.capabilities, [])

    def test_get_returns_defensive_copy_of_nested_record_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = IntegrationRegistry(Path(tmp) / "registry.json")
            registry.discover("tool_a")

            returned = registry.get("tool_a")
            returned.capabilities.append("injected_capability")
            returned.evidence.capability_usage["injected_capability"] = 1
            returned.evidence.workflow_usage["injected_workflow"] = 1

            cached = registry._records["tool_a"]
            self.assertEqual(cached.capabilities, [])
            self.assertEqual(cached.evidence.capability_usage, {})
            self.assertEqual(cached.evidence.workflow_usage, {})

    def test_all_returns_defensive_copies_of_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = IntegrationRegistry(Path(tmp) / "registry.json")
            registry.discover("tool_a", description="Original")
            registry.discover("tool_b", description="Also original")

            returned_records = registry.all()
            returned_records[0].description = "Changed"
            returned_records[0].capabilities.append("injected_capability")
            returned_records[1].evidence.capability_usage["injected"] = 1

            self.assertEqual(
                registry._records["tool_a"].description,
                "Original",
            )
            self.assertEqual(registry._records["tool_a"].capabilities, [])
            self.assertEqual(
                registry._records["tool_b"].evidence.capability_usage,
                {},
            )

    def test_discover_returns_a_defensive_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = IntegrationRegistry(Path(tmp) / "registry.json")
            returned = registry.discover("tool_a")
            returned.description = "Changed"
            returned.capabilities.append("injected_capability")

            self.assertEqual(registry._records["tool_a"].description, "")
            self.assertEqual(registry._records["tool_a"].capabilities, [])

    def test_sequential_writes_preserve_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            first = IntegrationRegistry(path)
            second = IntegrationRegistry(path)

            first.discover("tool_a")
            second.discover("tool_b")

            self.assertIsNotNone(first.get("tool_a"))
            self.assertIsNotNone(first.get("tool_b"))
            self.assertIsNotNone(second.get("tool_a"))
            self.assertIsNotNone(second.get("tool_b"))

            first.create_proposal("tool_a")
            first.approve("tool_a", ["test_capability"])
            first.mark_integrated("tool_a")
            second.disable("tool_a")

            self.assertEqual(
                first.get("tool_a").state,
                IntegrationState.DISABLED,
            )
            self.assertIsNotNone(first.get("tool_b"))

    def test_concurrent_processes_preserve_all_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "registry.json")
            process_count = 8
            context = multiprocessing.get_context("spawn")
            processes = [
                context.Process(
                    target=_discover_worker,
                    args=(path, f"tool_{index}"),
                )
                for index in range(process_count)
            ]

            for process in processes:
                process.start()
            for process in processes:
                process.join(20)

            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join()
                    self.fail("A registry writer process timed out")
                self.assertEqual(process.exitcode, 0)

            records = IntegrationRegistry(path).all()
            self.assertEqual(
                {record.name for record in records},
                {f"tool_{index}" for index in range(process_count)},
            )

    def test_malformed_json_blocks_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)
            registry.discover("tool_a")

            original = b'{"tool_a": '
            path.write_bytes(original)

            with self.assertRaises(RegistryLoadError):
                registry.discover("tool_b")

            self.assertEqual(path.read_bytes(), original)

    def test_saved_json_is_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)
            registry.discover("test_tool")

            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("test_tool", data)


    def test_rejects_record_name_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            original = {
                "tool_a": {
                    "name": "tool_b",
                    "state": "discovered",
                }
            }
            path.write_text(json.dumps(original), encoding="utf-8")

            with self.assertRaises(RegistryLoadError):
                IntegrationRegistry(path)

            self.assertEqual(json.loads(path.read_text()), original)

    def test_rejects_invalid_usage_counts(self):
        for count in [True, -1, 1.5, "2"]:
            with self.subTest(count=count):
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "registry.json"
                    path.write_text(
                        json.dumps({
                            "tool_a": {
                                "name": "tool_a",
                                "evidence": {"total_uses": count},
                            }
                        }),
                        encoding="utf-8",
                    )

                    with self.assertRaises(RegistryLoadError):
                        IntegrationRegistry(path)

    def test_rejects_invalid_confidence(self):
        for confidence in [True, float("nan"), float("inf"), -0.1, 1.1]:
            with self.subTest(confidence=confidence):
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "registry.json"
                    path.write_text(
                        json.dumps({
                            "tool_a": {
                                "name": "tool_a",
                                "confidence": confidence,
                            }
                        }),
                        encoding="utf-8",
                    )

                    with self.assertRaises(RegistryLoadError):
                        IntegrationRegistry(path)


def _hold_registry_lock(path: str, acquired, release) -> None:
    registry = IntegrationRegistry(path)
    with registry._file_lock():
        acquired.set()
        release.wait(5)


def _read_registry_worker(path: str, result_queue) -> None:
    try:
        registry = IntegrationRegistry(path)
        registry.all()
        result_queue.put("ok")
    except Exception as exc:
        result_queue.put(f"{type(exc).__name__}: {exc}")


class IntegrationRegistryLockContentionTests(unittest.TestCase):
    def test_waiter_acquires_lock_after_holder_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "registry.json")
            IntegrationRegistry(path)

            context = multiprocessing.get_context("spawn")
            acquired = context.Event()
            release = context.Event()
            result_queue = context.Queue()

            holder = context.Process(
                target=_hold_registry_lock,
                args=(path, acquired, release),
            )
            waiter = context.Process(
                target=_read_registry_worker,
                args=(path, result_queue),
            )

            holder.start()
            try:
                self.assertTrue(acquired.wait(5), "Holder did not acquire lock")
                waiter.start()
                release.set()

                holder.join(5)
                waiter.join(10)

                self.assertFalse(holder.is_alive(), "Holder did not exit")
                self.assertFalse(waiter.is_alive(), "Waiter did not exit")
                self.assertEqual(holder.exitcode, 0)
                self.assertEqual(waiter.exitcode, 0)
                self.assertEqual(result_queue.get(timeout=2), "ok")
            finally:
                release.set()
                for process in (holder, waiter):
                    if process.is_alive():
                        process.terminate()
                        process.join()

    @unittest.skipUnless(__import__("os").name == "nt", "Windows-only timeout")
    def test_windows_lock_timeout_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "registry.json")
            registry = IntegrationRegistry(path)

            context = multiprocessing.get_context("spawn")
            acquired = context.Event()
            release = context.Event()

            holder = context.Process(
                target=_hold_registry_lock,
                args=(path, acquired, release),
            )
            holder.start()
            try:
                self.assertTrue(acquired.wait(5), "Holder did not acquire lock")

                with self.assertRaises(TimeoutError):
                    with registry._file_lock(timeout=0.25):
                        self.fail("Lock unexpectedly acquired while held")
            finally:
                release.set()
                holder.join(5)
                if holder.is_alive():
                    holder.terminate()
                    holder.join()
                self.assertEqual(holder.exitcode, 0)

if __name__ == "__main__":
    unittest.main()
```

---

## `core/intent_engine.py`

```python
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
        )
    ):
        return IntentResult("general_chat", "hard", 0.98)

    # --------------------------------------------------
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
        "what information did i ask you to keep",
        "what information did i ask you to remember",
        "what did i ask you to keep",
        "what did i ask you to remember",
        "what have you stored",
        "what have you saved",
        "what have you kept",
        "remind me what you know about",
        "remind me what you remember about",
    )

    if any(
        clean.startswith(phrase)
        for phrase in memory_recall_phrases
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

    if re.fullmatch(r"(hi|hello|hey)( baxx)?[!.?]?", s):
        return IntentResult("greeting", "hard", 0.99)

    if (
        re.search(r"\bthanks\b|\bthank you\b", s)
        or "much appreciated" in s
        or "i appreciate" in s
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
        "difference between" in s
        or "difference among" in s
        or s.startswith("compare ")
        or " versus " in f" {s} "
        or " vs " in f" {s} "
        or (
            "which is better" in s
            and (
                " or " in f" {s} "
                or " versus " in f" {s} "
                or " vs " in f" {s} "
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
    except Exception:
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

        # Unknown is the clearest case for a secondary semantic check.
        if semantic_intent == "unknown":
            return True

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
            except Exception:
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

                    # Only trust a strong and clearly
                    # separated reranker result.
                    if (
                        best_score >= 0.65
                        and margin >= 0.08
                    ):
                        return IntentResult(
                            intent=best_intent,
                            source="reranker",
                            confidence=best_score,
                        )

            except Exception:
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
```

---

## `core/llm.py`

```python
import json
import time
import urllib.error
import urllib.request

from core.config import (
    LLM_COMPLETION_ENDPOINT,
    CONTEXT_SIZE,
    MAX_TOKENS,
    TEMPERATURE,
    TOP_P,
    TOP_K,
    LLM_TIMEOUT,
)
from core.telemetry import telemetry


class LLMError(Exception):
    """Raised when the local LLM server cannot process a request."""


class LLM:

    def __init__(self):
        self.endpoint = LLM_COMPLETION_ENDPOINT

    def generate(
        self,
        prompt: str,
        telemetry_request=None,
        max_tokens: int | None = None,
    ) -> str:

        if not prompt or not prompt.strip():
            raise ValueError("Prompt cannot be empty.")

        if telemetry_request is None:
            telemetry_request = telemetry.start_request()

        telemetry_request.llm_calls += 1

        generation_limit = max_tokens or MAX_TOKENS

        payload = {
            "prompt": prompt,
            "n_predict": generation_limit,
            "temperature": TEMPERATURE,
            "top_p": TOP_P,
            "top_k": TOP_K,
            "cache_prompt": True,
            "n_ctx": CONTEXT_SIZE,
            "stream": False,
        }

        data = json.dumps(payload).encode("utf-8")

        request = urllib.request.Request(
            self.endpoint,
            data=data,
            headers={
                "Content-Type": "application/json",
            },
            method="POST",
        )

        request_start = time.perf_counter()

        try:
            with urllib.request.urlopen(
                request,
                timeout=LLM_TIMEOUT,
            ) as response:

                response_body = response.read().decode("utf-8")
                status_code = response.status

        except urllib.error.URLError as exc:

            if isinstance(exc.reason, TimeoutError):
                telemetry_request.error = (
                    "LLM server timeout"
                )
                raise LLMError(
                    "The local AI server timed out."
                ) from exc

            telemetry_request.error = (
                "LLM server connection failed"
            )

            raise LLMError(
                "Could not connect to the local AI server."
            ) from exc

        except TimeoutError as exc:

            telemetry_request.error = (
                "LLM server timeout"
            )

            raise LLMError(
                "The local AI server timed out."
            ) from exc

        except OSError as exc:

            telemetry_request.error = (
                "LLM HTTP request failed"
            )

            raise LLMError(
                f"LLM request failed: {exc}"
            ) from exc

        request_time = (
            time.perf_counter()
            - request_start
        )

        if status_code != 200:

            telemetry_request.error = (
                f"LLM server returned HTTP {status_code}"
            )

            raise LLMError(
                f"LLM server returned HTTP {status_code}: "
                f"{response_body[:300]}"
            )

        try:
            result = json.loads(
                response_body
            )

        except json.JSONDecodeError as exc:

            telemetry_request.error = (
                "Invalid LLM JSON response"
            )

            raise LLMError(
                "The LLM server returned invalid JSON."
            ) from exc

        content = result.get(
            "content",
            "",
        )

        if not isinstance(content, str):
            content = str(content)

        timings = result.get(
            "timings",
            {},
        )

        prompt_tokens = (
            timings.get("prompt_n")
            or result.get(
                "tokens_evaluated",
                0,
            )
            or 0
        )

        generated_tokens = (
            timings.get("predicted_n")
            or result.get(
                "tokens_predicted",
                0,
            )
            or 0
        )

        prompt_time = timings.get(
            "prompt_ms",
            0.0,
        )

        generation_time = timings.get(
            "predicted_ms",
            0.0,
        )

        telemetry_request.prompt_tokens += int(
            prompt_tokens
        )

        telemetry_request.generated_tokens += int(
            generated_tokens
        )

        telemetry_request.prompt_time_ms += float(
            prompt_time
        )

        telemetry_request.generation_time_ms += float(
            generation_time
        )

        if (
            prompt_time == 0
            and generation_time == 0
        ):
            telemetry_request.generation_time_ms += (
                request_time * 1000
            )

        return content.strip()


def test_llm():

    request = telemetry.start_request()
    request.route = "direct_llm_test"

    llm = LLM()

    print(
        "Connecting to local LLM server..."
    )

    start = time.perf_counter()

    try:

        response = llm.generate(
            "What is the capital of France?",
            telemetry_request=request,
            max_tokens=32,
        )

        elapsed = (
            time.perf_counter()
            - start
        )

        print("\nLLM RESPONSE:")
        print(response)

        print(
            f"\nWall time: {elapsed:.3f} seconds"
        )

    except LLMError as exc:

        print(
            f"\nLLM ERROR: {exc}"
        )

    finally:

        telemetry.finish_request()
        request.print_summary()


if __name__ == "__main__":
    test_llm()
```

---

## `core/management/__init__.py`

```python

```

---

## `core/management/lifecycle.py`

```python
from __future__ import annotations

from enum import Enum


class PackageState(str, Enum):
    """Lifecycle state of a Baxx managed package."""

    DISCOVERED = "discovered"
    SELF_DECLARED = "self_declared"
    EVIDENCE_COLLECTION = "evidence_collection"
    VERIFIED = "verified"
    PROPOSED = "proposed"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    ACTIVE = "active"
    DISABLED = "disabled"
    REMOVED = "removed"


_VALID_TRANSITIONS: dict[PackageState, frozenset[PackageState]] = {
    PackageState.DISCOVERED: frozenset({
        PackageState.SELF_DECLARED,
        PackageState.REMOVED,
    }),

    PackageState.SELF_DECLARED: frozenset({
        PackageState.EVIDENCE_COLLECTION,
        PackageState.REMOVED,
    }),

    PackageState.EVIDENCE_COLLECTION: frozenset({
        PackageState.VERIFIED,
        PackageState.REMOVED,
    }),

    PackageState.VERIFIED: frozenset({
        PackageState.PROPOSED,
        PackageState.REMOVED,
    }),

    PackageState.PROPOSED: frozenset({
        PackageState.AWAITING_APPROVAL,
        PackageState.REMOVED,
    }),

    PackageState.AWAITING_APPROVAL: frozenset({
        PackageState.APPROVED,
        PackageState.REJECTED,
        PackageState.REMOVED,
    }),

    PackageState.APPROVED: frozenset({
        PackageState.ACTIVE,
        PackageState.DISABLED,
        PackageState.REMOVED,
    }),

    PackageState.REJECTED: frozenset({
        PackageState.REMOVED,
    }),

    PackageState.ACTIVE: frozenset({
        PackageState.DISABLED,
        PackageState.REMOVED,
    }),

    PackageState.DISABLED: frozenset({
        PackageState.APPROVED,
        PackageState.ACTIVE,
        PackageState.REMOVED,
    }),

    PackageState.REMOVED: frozenset(),
}


class InvalidPackageTransition(RuntimeError):
    """Raised when a package lifecycle transition is not permitted."""


def can_transition(
    current: PackageState,
    target: PackageState,
) -> bool:
    """Return whether a lifecycle transition is allowed."""

    return target in _VALID_TRANSITIONS[current]


def transition(
    current: PackageState,
    target: PackageState,
) -> PackageState:
    """Validate and return the package's next lifecycle state."""

    if not can_transition(current, target):
        raise InvalidPackageTransition(
            f"Invalid package transition: "
            f"{current.value} -> {target.value}"
        )

    return target
```

---

## `core/management/manager.py`

```python
from __future__ import annotations

from dataclasses import dataclass

from core.activation.models import ActivationState

from .lifecycle import PackageState, transition
from .manifest import PackageManifest
from .packages import PackageRecord, PackageRegistry


@dataclass(frozen=True)
class BaxxStatus:
    """Read-only snapshot of Baxx management state."""

    name: str
    version: str
    planner: str
    management: str


class ManagementManager:
    """
    Control-plane entry point for Baxx.

    Package management currently handles registration,
    inspection, and validated lifecycle transitions.

    Lifecycle transitions do not yet activate resources
    or authorize capabilities.
    """

    def __init__(
        self,
        name: str = "Baxx",
        version: str = "unknown",
        package_registry: PackageRegistry | None = None,
    ) -> None:
        self.name = name
        self.version = version

        self.packages = (
            package_registry
            or PackageRegistry()
        )

    def status(self) -> BaxxStatus:
        """Return the current management-plane status."""

        return BaxxStatus(
            name=self.name,
            version=self.version,
            planner="available",
            management="available",
        )

    def discover_package(
        self,
        manifest: PackageManifest,
    ) -> PackageRecord:
        """
        Register a discovered package.

        Discovery does not imply verification, approval,
        activation, or capability authorization.
        """

        return self.packages.register(manifest)

    def get_package(
        self,
        package_id: str,
    ) -> PackageRecord | None:
        """Return a package record by stable package ID."""

        return self.packages.get(package_id)

    def all_packages(self) -> tuple[PackageRecord, ...]:
        """Return all registered package records."""

        return self.packages.all()

    def add_package_evidence(
        self,
        package_id: str,
        evidence: str,
    ) -> PackageRecord:
        """Record evidence for a discovered package."""

        return self.packages.add_evidence(
            package_id,
            evidence,
        )

    def verify_package(
        self,
        package_id: str,
        verifier: str,
    ) -> PackageRecord:
        """
        Mark a package as verified after evidence exists.

        Verification is management metadata only.
        It does not approve or activate the package.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.EVIDENCE_COLLECTION:
            raise ValueError(
                "Package must be in evidence_collection "
                "before verification."
            )

        record = self.packages.mark_verified(
            package_id,
            verifier,
        )

        return self.packages.update_state(
            package_id,
            PackageState.VERIFIED,
        )

    def propose_package(
        self,
        package_id: str,
        capabilities: list[str],
        reason: str,
        confidence: float,
    ) -> PackageRecord:
        """
        Create an integration proposal for a verified package.

        A proposal is not approval and does not activate anything.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.VERIFIED:
            raise ValueError(
                "Package must be VERIFIED before a proposal "
                "can be created."
            )

        if not record.evidence.verified:
            raise ValueError(
                "Package verification evidence is required."
            )

        record = self.packages.create_proposal(
            package_id=package_id,
            capabilities=capabilities,
            reason=reason,
            confidence=confidence,
        )

        return self.packages.update_state(
            package_id,
            PackageState.PROPOSED,
        )

    def request_approval(
        self,
        package_id: str,
    ) -> PackageRecord:
        """
        Move a proposed package into the mandatory
        user-approval state.

        This does not approve or activate anything.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.PROPOSED:
            raise ValueError(
                "Package must be PROPOSED before "
                "approval can be requested."
            )

        return self.packages.update_state(
            package_id,
            transition(
                record.state,
                PackageState.AWAITING_APPROVAL,
            ),
        )

    def approve_package(
        self,
        package_id: str,
        decided_by: str = "user",
        note: str = "",
    ) -> PackageRecord:
        """
        Record explicit user approval.

        Approval changes management metadata only.
        It does not activate resources or register capabilities.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.AWAITING_APPROVAL:
            raise ValueError(
                "Package must be AWAITING_APPROVAL before "
                "it can be approved."
            )

        self.packages.record_decision(
            package_id=package_id,
            decision="approved",
            decided_by=decided_by,
            note=note,
        )

        return self.packages.update_state(
            package_id,
            transition(
                record.state,
                PackageState.APPROVED,
            ),
        )

    def activate_package(
        self,
        package_id: str,
        activation_manager,
    ):
        """
        Activate an explicitly approved package.

        ManagementManager owns the approval boundary.
        ActivationManager owns runtime activation.

        This method does not:
        - register capabilities
        - authorize integrations
        - start resources
        - modify integration state
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.APPROVED:
            raise ValueError(
                "Package must be APPROVED before "
                "runtime activation."
            )

        if record.decision is None:
            raise ValueError(
                "Explicit user approval is required "
                "before activation."
            )

        if record.decision.decision != "approved":
            raise ValueError(
                "Package does not have an approved "
                "user decision."
            )

        if record.proposal is None:
            raise ValueError(
                "Approved package has no capability "
                "proposal."
            )

        activation_manager.activate(record)
        return self.packages.get(package_id)

    def deactivate_package(
        self,
        package_id: str,
        activation_manager,
    ):
        """
        Deactivate a package's runtime state.

        ManagementManager remains the administrative boundary.
        ActivationManager owns runtime deactivation.

        This method does not:
        - stop resources directly
        - modify integration state
        - unregister capabilities
        - change package approval state
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.APPROVED:
            raise ValueError(
                "Package must be APPROVED before "
                "runtime deactivation."
            )

        if record.decision is None:
            raise ValueError(
                "Explicit user approval is required "
                "before deactivation."
            )

        if record.decision.decision != "approved":
            raise ValueError(
                "Package does not have an approved "
                "user decision."
            )

        activation_manager.deactivate(
            package_id
        )
        return self.packages.get(package_id)

    def reject_package(
        self,
        package_id: str,
        decided_by: str = "user",
        note: str = "",
    ) -> PackageRecord:
        """
        Record explicit user rejection.

        Rejection is durable and does not activate anything.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.AWAITING_APPROVAL:
            raise ValueError(
                "Package must be AWAITING_APPROVAL before "
                "it can be rejected."
            )

        self.packages.record_decision(
            package_id=package_id,
            decision="rejected",
            decided_by=decided_by,
            note=note,
        )

        return self.packages.update_state(
            package_id,
            transition(
                record.state,
                PackageState.REJECTED,
            ),
        )

    def remove_package(
        self,
        package_id: str,
        activation_manager=None,
    ) -> PackageRecord:
        """
        Remove a package from the active management lifecycle.

        Removal is a durable terminal lifecycle state.

        An active runtime package must be deactivated through
        ActivationManager before removal. This method therefore
        fails closed when runtime activation is present but no
        ActivationManager is supplied.

        This method does not:
        - directly stop resources
        - unregister capabilities
        - modify integration authorization
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state == PackageState.REMOVED:
            return record

        if activation_manager is None:
            raise ValueError(
                "ActivationManager is required to remove "
                "a package."
            )

        activation_record = (
            activation_manager.get_record(
                package_id
            )
        )

        if (
            activation_record is not None
            and activation_record.state
            == ActivationState.ACTIVE
        ):
            activation_manager.deactivate(
                package_id
            )

            record = self.packages.get(
                package_id
            )

            if record is None:
                raise RuntimeError(
                    "Package disappeared during runtime "
                    "deactivation."
                )

        next_state = transition(
            record.state,
            PackageState.REMOVED,
        )

        return self.packages.update_state(
            package_id,
            next_state,
        )

    def transition_package(
        self,
        package_id: str,
        target: PackageState,
    ) -> PackageRecord:
        """
        Perform one validated package lifecycle transition.

        This method changes lifecycle metadata only.
        It does not activate runtime resources or authorize
        capabilities.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if (
            target == PackageState.VERIFIED
            and not record.evidence.verified
        ):
            raise ValueError(
                "Package must be verified through "
                "verify_package() before entering VERIFIED."
            )

        next_state = transition(
            record.state,
            target,
        )

        return self.packages.update_state(
            package_id,
            next_state,
        )
```

---

## `core/management/manifest.py`

```python
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CapabilityDeclaration:
    """A capability declared by a managed package."""

    name: str
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
        }


@dataclass(frozen=True)
class PackageRequirements:
    """Runtime requirements declared by a managed package."""

    network: bool = False
    models: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "network": self.network,
            "models": self.models,
        }


@dataclass(frozen=True)
class PackageManifest:
    """
    Standard metadata describing a Baxx managed package.

    A manifest is descriptive only.

    Declaring a capability does NOT authorize or activate it.

    provider_id explicitly identifies the integration/provider
    associated with this package. Baxx must not infer this
    relationship from package id, entrypoint, or capability names.
    """

    id: str
    type: str
    version: str
    description: str = ""
    entrypoint: str = ""
    provider_id: str = ""

    capabilities: tuple[CapabilityDeclaration, ...] = field(
        default_factory=tuple
    )

    requirements: PackageRequirements = field(
        default_factory=PackageRequirements
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "version": self.version,
            "description": self.description,
            "entrypoint": self.entrypoint,
            "provider_id": self.provider_id,
            "capabilities": [
                capability.to_dict()
                for capability in self.capabilities
            ],
            "requirements": self.requirements.to_dict(),
        }
```

---

## `core/management/packages.py`

```python
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .lifecycle import PackageState
from .manifest import (
    CapabilityDeclaration,
    PackageManifest,
    PackageRequirements,
)


@dataclass
class PackageEvidence:
    """Evidence collected while evaluating a package."""

    items: list[str] = field(default_factory=list)
    verified: bool = False
    verifier: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": list(self.items),
            "verified": self.verified,
            "verifier": self.verifier,
        }


@dataclass
class PackageProposal:
    """A proposed package integration awaiting user approval."""

    capabilities: list[str] = field(default_factory=list)
    reason: str = ""
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "capabilities": list(self.capabilities),
            "reason": self.reason,
            "confidence": self.confidence,
        }


@dataclass
class PackageDecision:
    """Explicit user decision about a package proposal."""

    decision: str = ""
    decided_by: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "decided_by": self.decided_by,
            "note": self.note,
        }


@dataclass
class PackageRecord:
    """Persistent management record for one Baxx package."""

    manifest: PackageManifest
    state: PackageState = PackageState.DISCOVERED
    evidence: PackageEvidence = field(
        default_factory=PackageEvidence
    )
    proposal: PackageProposal | None = None
    decision: PackageDecision | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest": self.manifest.to_dict(),
            "state": self.state.value,
            "evidence": self.evidence.to_dict(),
            "proposal": (
                self.proposal.to_dict()
                if self.proposal is not None
                else None
            ),
            "decision": (
                self.decision.to_dict()
                if self.decision is not None
                else None
            ),
        }


class PackageRegistry:
    """
    Persistent registry of discovered Baxx packages.

    This registry stores package metadata, evidence,
    and lifecycle state.

    It does not authorize capabilities or activate resources.
    """

    def __init__(
        self,
        path: str | Path = "data/management/packages.json",
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._records: dict[str, PackageRecord] = {}
        self._load()

    @staticmethod
    def _manifest_from_dict(
        data: dict[str, Any],
    ) -> PackageManifest:
        capabilities = tuple(
            CapabilityDeclaration(
                name=item["name"],
                description=item.get(
                    "description",
                    "",
                ),
            )
            for item in data.get(
                "capabilities",
                [],
            )
        )

        requirements_data = data.get(
            "requirements",
            {},
        )

        return PackageManifest(
            id=data["id"],
            type=data["type"],
            version=data["version"],
            description=data.get(
                "description",
                "",
            ),
            entrypoint=data.get(
                "entrypoint",
                "",
            ),
            provider_id=str(
                data.get(
                    "provider_id",
                    "",
                )
            ),
            capabilities=capabilities,
            requirements=PackageRequirements(
                network=bool(
                    requirements_data.get(
                        "network",
                        False,
                    )
                ),
                models=bool(
                    requirements_data.get(
                        "models",
                        False,
                    )
                ),
            ),
        )

    def _load(self) -> None:
        if not self.path.exists():
            return

        try:
            data = json.loads(
                self.path.read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, json.JSONDecodeError):
            return

        if not isinstance(data, dict):
            return

        for package_id, raw in data.items():
            try:
                manifest = self._manifest_from_dict(
                    raw["manifest"]
                )

                state = PackageState(
                    raw.get(
                        "state",
                        PackageState.DISCOVERED.value,
                    )
                )

                evidence_data = raw.get(
                    "evidence",
                    {},
                )

                evidence = PackageEvidence(
                    items=list(
                        evidence_data.get(
                            "items",
                            [],
                        )
                    ),
                    verified=bool(
                        evidence_data.get(
                            "verified",
                            False,
                        )
                    ),
                    verifier=str(
                        evidence_data.get(
                            "verifier",
                            ""
                        )
                    ),
                )

                proposal_data = raw.get(
                    "proposal"
                )

                proposal = None

                if isinstance(
                    proposal_data,
                    dict,
                ):
                    proposal = PackageProposal(
                        capabilities=list(
                            proposal_data.get(
                                "capabilities",
                                [],
                            )
                        ),
                        reason=str(
                            proposal_data.get(
                                "reason",
                                "",
                            )
                        ),
                        confidence=float(
                            proposal_data.get(
                                "confidence",
                                0.0,
                            )
                        ),
                    )

                decision_data = raw.get(
                    "decision"
                )

                decision = None

                if isinstance(
                    decision_data,
                    dict,
                ):
                    decision = PackageDecision(
                        decision=str(
                            decision_data.get(
                                "decision",
                                "",
                            )
                        ),
                        decided_by=str(
                            decision_data.get(
                                "decided_by",
                                "",
                            )
                        ),
                        note=str(
                            decision_data.get(
                                "note",
                                "",
                            )
                        ),
                    )

                self._records[package_id] = PackageRecord(
                    manifest=manifest,
                    state=state,
                    evidence=evidence,
                    proposal=proposal,
                    decision=decision,
                )

            except (
                KeyError,
                TypeError,
                ValueError,
            ):
                continue

    def _save(self) -> None:
        payload = {
            package_id: record.to_dict()
            for package_id, record in self._records.items()
        }

        temporary = self.path.with_suffix(".tmp")

        temporary.write_text(
            json.dumps(
                payload,
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        temporary.replace(self.path)

    def register(
        self,
        manifest: PackageManifest,
    ) -> PackageRecord:
        """Register a package as discovered."""

        existing = self._records.get(manifest.id)

        if existing is not None:
            return existing

        record = PackageRecord(
            manifest=manifest,
            state=PackageState.DISCOVERED,
        )

        self._records[manifest.id] = record
        self._save()

        return record

    def get(
        self,
        package_id: str,
    ) -> PackageRecord | None:
        return self._records.get(package_id)

    def all(self) -> tuple[PackageRecord, ...]:
        return tuple(self._records.values())

    def packages_for_provider(
        self,
        provider_id: str,
    ) -> tuple[PackageRecord, ...]:
        """
        Return non-removed packages that declare the provider.
        """

        provider_id = provider_id.strip()

        if not provider_id:
            raise ValueError(
                "Provider ID cannot be empty."
            )

        return tuple(
            record
            for record in self._records.values()
            if (
                record.state != PackageState.REMOVED
                and record.manifest.provider_id
                == provider_id
            )
        )

    def create_proposal(
        self,
        package_id: str,
        capabilities: list[str],
        reason: str,
        confidence: float,
    ) -> PackageRecord:
        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        capabilities = sorted(
            set(
                capability.strip()
                for capability in capabilities
                if capability.strip()
            )
        )

        reason = reason.strip()

        if not reason:
            raise ValueError(
                "Proposal reason cannot be empty."
            )

        if not 0.0 <= confidence <= 1.0:
            raise ValueError(
                "Proposal confidence must be between 0.0 and 1.0."
            )

        record.proposal = PackageProposal(
            capabilities=capabilities,
            reason=reason,
            confidence=confidence,
        )

        self._save()

        return record

    def record_decision(
        self,
        package_id: str,
        decision: str,
        decided_by: str,
        note: str = "",
    ) -> PackageRecord:
        """Persist an explicit user decision."""

        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        decision = decision.strip().lower()
        decided_by = decided_by.strip()
        note = note.strip()

        if decision not in {"approved", "rejected"}:
            raise ValueError(
                "Decision must be 'approved' or 'rejected'."
            )

        if not decided_by:
            raise ValueError(
                "Decision maker cannot be empty."
            )

        if record.proposal is None:
            raise ValueError(
                "A package proposal is required before "
                "a user decision can be recorded."
            )

        record.decision = PackageDecision(
            decision=decision,
            decided_by=decided_by,
            note=note,
        )

        self._save()

        return record

    def update_state(
        self,
        package_id: str,
        state: PackageState,
    ) -> PackageRecord:
        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        record.state = state
        self._save()

        return record

    def add_evidence(
        self,
        package_id: str,
        evidence: str,
    ) -> PackageRecord:
        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        evidence = evidence.strip()

        if not evidence:
            raise ValueError(
                "Evidence cannot be empty."
            )

        if evidence not in record.evidence.items:
            record.evidence.items.append(evidence)

        self._save()

        return record

    def mark_verified(
        self,
        package_id: str,
        verifier: str,
    ) -> PackageRecord:
        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if not record.evidence.items:
            raise ValueError(
                "Package cannot be verified without evidence."
            )

        verifier = verifier.strip()

        if not verifier:
            raise ValueError(
                "Verifier cannot be empty."
            )

        record.evidence.verified = True
        record.evidence.verifier = verifier

        self._save()

        return record
```

---

## `core/memory.py`

```python
import json
import re
from collections import deque
from pathlib import Path

from core.config import MEMORY_FILE


class Memory:

    def __init__(
        self,
        short_limit=8,
        very_short_limit=3,
    ):
        self.short = deque(
            maxlen=short_limit
        )

        self.very_short = deque(
            maxlen=very_short_limit
        )

        self.long = self._load_long()

    # ==================================================
    # LONG-TERM STORAGE
    # ==================================================

    def _load_long(self):

        path = Path(MEMORY_FILE)

        if not path.exists():
            return []

        try:

            with path.open(
                "r",
                encoding="utf-8",
            ) as file:

                data = json.load(file)

            if isinstance(data, list):
                return data

        except (
            OSError,
            json.JSONDecodeError,
        ):
            pass

        return []

    def _save_long(self):

        path = Path(MEMORY_FILE)

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        temporary = path.with_suffix(
            ".tmp"
        )

        with temporary.open(
            "w",
            encoding="utf-8",
        ) as file:

            json.dump(
                self.long,
                file,
                indent=2,
                ensure_ascii=False,
            )

        temporary.replace(path)

    # ==================================================
    # CONVERSATION MEMORY
    # ==================================================

    def add_turn(
        self,
        user,
        assistant,
    ):

        turn = {
            "user": str(user).strip(),
            "assistant": str(assistant).strip(),
        }

        self.very_short.append(turn)
        self.short.append(turn)

    # ==================================================
    # LONG MEMORY
    # ==================================================

    def remember(
        self,
        text,
        category="general",
    ):

        text = str(text).strip()

        if not text:
            return False

        normalized = self._normalize(text)

        for item in self.long:

            existing = self._normalize(
                item.get("text", "")
            )

            if existing == normalized:
                return False

        self.long.append(
            {
                "text": text,
                "category": str(category),
            }
        )

        self._save_long()

        return True

    def forget(self, query):

        query = str(query).strip().lower()

        if not query:
            return False

        original_length = len(
            self.long
        )

        self.long = [
            item
            for item in self.long
            if query not in item.get(
                "text",
                "",
            ).lower()
        ]

        changed = (
            len(self.long)
            != original_length
        )

        if changed:
            self._save_long()

        return changed

    def clear_long(self):

        self.long.clear()
        self._save_long()

    # ==================================================
    # RETRIEVAL
    # ==================================================

    def retrieve(
        self,
        query,
        limit=3,
    ):

        query_words = self._keywords(
            query
        )

        if not query_words:
            return []

        results = []
        seen = set()

        # --------------------------------------------------
        # Very-short memory gets highest priority.
        # --------------------------------------------------

        for turn in reversed(
            self.very_short
        ):

            key = self._turn_key(turn)

            if key in seen:
                continue

            text = (
                turn.get("user", "")
                + " "
                + turn.get("assistant", "")
            )

            score = self._score(
                query_words,
                text,
            )

            if score > 0:

                results.append(
                    (
                        "very_short",
                        score + 6,
                        turn,
                    )
                )

                seen.add(key)

        # --------------------------------------------------
        # Short memory
        # --------------------------------------------------

        for turn in reversed(
            self.short
        ):

            key = self._turn_key(turn)

            if key in seen:
                continue

            text = (
                turn.get("user", "")
                + " "
                + turn.get("assistant", "")
            )

            score = self._score(
                query_words,
                text,
            )

            if score > 0:

                results.append(
                    (
                        "short",
                        score + 3,
                        turn,
                    )
                )

                seen.add(key)

        # --------------------------------------------------
        # Long memory
        # --------------------------------------------------

        for item in self.long:

            text = item.get(
                "text",
                "",
            )

            score = self._score(
                query_words,
                text,
            )

            if score > 0:

                results.append(
                    (
                        "long",
                        score + 2,
                        item,
                    )
                )

        results.sort(
            key=lambda item: item[1],
            reverse=True,
        )

        return results[:limit]

    # ==================================================
    # LLM CONTEXT
    # ==================================================

    def build_context(
        self,
        query: str,
        limit: int = 3,
        exclude_turns=None,
        long_only: bool = False,
    ) -> str:
        if long_only:
            query_words = self._keywords(query)
            scored = []

            for item in self.long:
                # Never use old conversation turns as persistent memory.
                if item.get("type") == "turn":
                    continue

                item_text = item.get("text", "")
                if not item_text:
                    continue

                item_words = self._keywords(item_text)
                score = len(query_words & item_words)

                if score > 0:
                    scored.append((score, item))

            scored.sort(key=lambda x: x[0], reverse=True)
            matches = [item for _, item in scored[:limit]]

        else:
            matches = self.retrieve(
                query,
                limit=limit,
            )

        if not matches:
            return ""

        lines = []

        for item in matches:
            # Long-term context should only contain explicit memories.
            category = item.get("category", "general")
            text = item.get("text", "").strip()

            if text:
                lines.append(
                    f"Memory ({category}): {text}"
                )

        return "\n".join(lines)

    # ==================================================
    # INSPECTION
    # ==================================================

    def current(self):

        return {
            "very_short": list(
                self.very_short
            ),
            "short": list(
                self.short
            ),
            "long": list(
                self.long
            ),
        }

    def clear_session(self):

        self.very_short.clear()
        self.short.clear()

    # ==================================================
    # HELPERS
    # ==================================================

    def _turn_key(self, turn):

        return (
            turn.get("user", ""),
            turn.get("assistant", ""),
        )

    def _normalize(self, text):

        normalized = re.sub(
            r"\s+",
            " ",
            str(text).strip().lower(),
        )

        # Ignore sentence punctuation at the end when
        # comparing persistent memories.
        normalized = re.sub(
            r"[.!?,;:]+$",
            "",
            normalized,
        ).strip()

        return normalized

    def _keywords(self, text):

        words = re.findall(
            r"[a-zA-Z0-9_]+",
            str(text).lower(),
        )

        stopwords = {
            "a",
            "an",
            "the",
            "is",
            "are",
            "was",
            "were",
            "be",
            "been",
            "being",
            "what",
            "who",
            "why",
            "how",
            "when",
            "where",
            "which",
            "do",
            "does",
            "did",
            "can",
            "could",
            "would",
            "should",
            "i",
            "me",
            "my",
            "mine",
            "you",
            "your",
            "we",
            "our",
            "to",
            "of",
            "in",
            "on",
            "for",
            "with",
            "and",
            "or",
            "this",
            "that",
            "it",
            "please",
            "tell",
            "about",
        }

        return {
            word
            for word in words
            if word not in stopwords
            and len(word) > 1
        }

    def _score(
        self,
        query_words,
        text,
    ):

        text_words = self._keywords(
            text
        )

        if not text_words:
            return 0

        common = (
            query_words
            & text_words
        )

        if not common:
            return 0

        score = len(common)

        coverage = (
            len(common)
            / len(query_words)
        )

        if coverage >= 0.75:
            score += 3

        elif coverage >= 0.50:
            score += 2

        elif coverage >= 0.25:
            score += 1

        return score


def test_memory():

    memory = Memory()

    # Session memory
    memory.add_turn(
        "I am building a swarm robot using ESP32.",
        "The ESP32 can handle the robot controller.",
    )

    memory.add_turn(
        "The robot uses LoRa for communication.",
        "LoRa can provide long-range communication.",
    )

    # Long-term memory
    memory.remember(
        "My swarm robot uses ESP32 and LoRa.",
        category="project",
    )

    print("===== MEMORY TEST =====")

    print("\nVery-short:")
    print(
        memory.current()["very_short"]
    )

    print("\nShort:")
    print(
        memory.current()["short"]
    )

    print("\nLong:")
    print(
        memory.current()["long"]
    )

    print("\nRetrieved:")
    print(
        memory.retrieve(
            "What communication hardware does my robot use?"
        )
    )

    print("\nLLM context:")
    print(
        memory.build_context(
            "What communication hardware does my robot use?"
        )
    )


if __name__ == "__main__":
    test_memory()
```

---

## `core/nlu/bir.py`

```python
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class CanonicalRequest:
    raw_text: str
    normalized_text: str

    route: str = "unknown"
    intent: str = "unknown"
    operation: str | None = None

    entities: dict[str, Any] = field(default_factory=dict)

    sources: tuple[str, ...] = ()
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "route": self.route,
            "intent": self.intent,
            "operation": self.operation,
            "entities": self.entities,
            "sources": list(self.sources),
            "confidence": self.confidence,
        }

    def __str__(self) -> str:
        return str(self.to_dict())
```

---

## `core/nlu/canonicalizer.py`

```python
import re

from core.router import Router

from .bir import CanonicalRequest
from .duckling_layer import DucklingLayer
from .normalizer import normalize, normalize_math
from .spacy_layer import get_spacy_layer


_OPERATION_MAP = {
    "time": "current_time",
    "date": "current_date",
    "calculator": "calculate",
    "memory_write": "remember",
    "memory_recall": "recall",
    "memory_delete": "forget",
    "respond": "respond",
    "llm": "generate",
    "empty": "empty",
}


class Canonicalizer:

    def __init__(
        self,
        router: Router | None = None,
    ):
        self.router = router or Router()

        self.spacy = get_spacy_layer()
        self.duckling = DucklingLayer()

    def parse(
        self,
        text: str,
        previous_user: str = "",
        previous_intent: str | None = None,
    ) -> CanonicalRequest:

        raw = str(text).strip()

        normalized = normalize(raw)

        spacy_entities = self.spacy.extract(raw)

        duckling_entities = []

        if self._needs_duckling(normalized):
            duckling_entities = self.duckling.parse(
                normalized
            )

        route, data = self.router.route(
            raw,
            previous_user=previous_user,
            previous_intent=previous_intent,
        )

        intent = (
            data.get("intent")
            if isinstance(data, dict)
            else None
        )

        confidence = (
            float(data.get("confidence", 1.0))
            if isinstance(data, dict)
            else 1.0
        )

        source = (
            data.get("source")
            if isinstance(data, dict)
            else None
        )

        if not source:
            source = "hard"

        # Canonical intent takes precedence over the
        # old execution route for structured requests.
        if intent == "calculation":
            route = "calculator"
            operation = "calculate"
        else:
            operation = _OPERATION_MAP.get(
                route
            )

        entities = {
            "spacy": spacy_entities,
            "duckling": duckling_entities,
        }

        if route == "calculator":
            entities["expression"] = data.get(
                "expression"
            ) or self._canonical_calculation(raw)

        if route == "memory_write":
            entities["memory_text"] = (
                self._canonical_memory_text(raw)
            )

        if route == "memory_delete":
            entities["memory_query"] = raw

        return CanonicalRequest(
            raw_text=raw,
            normalized_text=normalized,
            route=route,
            intent=intent or route,
            operation=operation,
            entities=entities,
            sources=(source,),
            confidence=confidence,
        )

    @staticmethod
    def _canonical_calculation(text: str) -> str:

        value = normalize_math(text).strip()

        patterns = (
            r"(?:please\s+)?multiply\s+"
            r"(-?[0-9.]+)\s+(?:by|times)\s+"
            r"(-?[0-9.]+)$",

            r"multiply\s+"
            r"(-?[0-9.]+)\s+(?:by|times)\s+"
            r"(-?[0-9.]+)$",

            r"(-?[0-9.]+)\s+times\s+"
            r"(-?[0-9.]+)$",

            r"(-?[0-9.]+)\s+multiplied\s+by\s+"
            r"(-?[0-9.]+)$",

            r"(?:please\s+)?calculate\s+"
            r"(-?[0-9.]+)\s*"
            r"([+*/-])\s*"
            r"(-?[0-9.]+)$",
        )

        for pattern in patterns:

            match = re.match(
                pattern,
                value,
                flags=re.IGNORECASE,
            )

            if not match:
                continue

            groups = match.groups()

            if len(groups) == 2:
                return (
                    f"{groups[0]} * {groups[1]}"
                )

            if len(groups) == 3:
                return (
                    f"{groups[0]} {groups[1]} "
                    f"{groups[2]}"
                )

        # Already mathematical form.
        value = re.sub(
            r"[^0-9+*/().%\- ]",
            " ",
            value,
        )

        value = re.sub(
            r"\s+",
            " ",
            value,
        ).strip()

        return value

    @staticmethod
    def _canonical_memory_text(text: str) -> str:

        value = str(text).strip()

        value = re.sub(
            r"^\s*remember(?:\s+that)?\s+",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()

        return value

    @staticmethod
    def _needs_duckling(
        normalized: str,
    ) -> bool:

        markers = (
            "today",
            "tomorrow",
            "yesterday",
            "date",
            "time",
            "am",
            "pm",
            "minute",
            "minutes",
            "hour",
            "hours",
            "percent",
            "percentage",
            "kg",
            "g",
            "meter",
            "meters",
            "km",
            "degree",
            "degrees",
        )

        return any(
            marker in normalized
            for marker in markers
        )
```

---

## `core/nlu/duckling_layer.py`

```python
import json
import os
import urllib.parse
import urllib.request


class DucklingLayer:

    def __init__(
        self,
        url: str | None = None,
        timeout: float = 0.15,
    ):
        self.url = (
            url
            or os.getenv(
                "BAXX_DUCKLING_URL",
                "http://127.0.0.1:8000/parse",
            )
        )

        self.timeout = timeout

        self.enabled = (
            os.getenv(
                "BAXX_DUCKLING_ENABLED",
                "0",
            ).lower()
            in {"1", "true", "yes"}
        )

    def parse(
        self,
        text: str,
        locale: str = "en_US",
    ) -> list[dict]:

        if not self.enabled:
            return []

        payload = urllib.parse.urlencode(
            {
                "locale": locale,
                "text": text,
            }
        ).encode()

        request = urllib.request.Request(
            self.url,
            data=payload,
            method="POST",
        )

        try:

            with urllib.request.urlopen(
                request,
                timeout=self.timeout,
            ) as response:

                raw = response.read().decode(
                    "utf-8"
                )

            data = json.loads(raw)

            if isinstance(data, list):
                return data

            return []

        except Exception:
            # Duckling is an optional accelerator.
            # Never break Baxx if it is unavailable.
            return []
```

---

## `core/nlu/normalizer.py`

```python
import re
import unicodedata


_CONTRACTIONS = {
    "what's": "what is",
    "whats": "what is",
    "what're": "what are",
    "whatre": "what are",
    "who's": "who is",
    "whos": "who is",
    "where's": "where is",
    "wheres": "where is",
    "when's": "when is",
    "whens": "when is",
    "how's": "how is",
    "hows": "how is",
    "that's": "that is",
    "thats": "that is",
    "there's": "there is",
    "theres": "there is",
    "it's": "it is",
    "its": "it is",
    "i'm": "i am",
    "im": "i am",
    "you're": "you are",
    "youre": "you are",
    "they're": "they are",
    "theyre": "they are",
    "can't": "cannot",
    "cant": "cannot",
    "don't": "do not",
    "dont": "do not",
    "didn't": "did not",
    "didnt": "did not",
    "doesn't": "does not",
    "doesnt": "does not",
    "isn't": "is not",
    "isnt": "is not",
    "aren't": "are not",
    "arent": "are not",
    "wasn't": "was not",
    "wasnt": "was not",
    "weren't": "were not",
    "werent": "were not",
    "couldn't": "could not",
    "couldnt": "could not",
    "wouldn't": "would not",
    "wouldnt": "would not",
    "shouldn't": "should not",
    "shouldnt": "should not",
}


_SYMBOLS = str.maketrans(
    {
        "×": "*",
        "÷": "/",
        "−": "-",
        "–": "-",
        "—": "-",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
    }
)


def normalize(text: str) -> str:
    text = unicodedata.normalize(
        "NFKC",
        str(text),
    )

    text = text.translate(_SYMBOLS)

    text = text.strip().casefold()

    for source, target in _CONTRACTIONS.items():
        text = re.sub(
            rf"\b{re.escape(source)}\b",
            target,
            text,
        )

    text = re.sub(
        r"\s+",
        " ",
        text,
    ).strip()

    return text


def normalize_math(text: str) -> str:
    value = normalize(text)

    value = value.replace("plus", "+")
    value = value.replace("minus", "-")
    value = value.replace("times", "*")
    value = value.replace("multiplied by", "*")
    value = value.replace("divided by", "/")

    value = re.sub(
        r"\s+",
        " ",
        value,
    )

    return value.strip()
```

---

## `core/nlu/reranker.py`

```python
from __future__ import annotations

from functools import lru_cache

from core.intent_engine import ROUTE_SEEDS


MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


DEFAULT_CANDIDATES = (
    "factual_question",
    "explanation",
    "comparison",
    "coding",
    "follow_up",
    "general_chat",
    "clarification",
)


# Dedicated semantic anchors.
#
# These are intentionally different from the normal
# Semantic Router seeds. Their job is to give the
# embedding model strong examples of the meaning
# represented by each canonical intent.
RERANK_ANCHORS = {
    "factual_question": [
        "what is UART",
        "what is SPI",
        "what is CAN",
        "what is an ESP32",
        "what does GPIO mean",
        "define this technology",
        "what does this component do",
        "tell me what this is",
    ],

    "explanation": [
        "explain how UART works",
        "how does SPI work",
        "how does CAN work",
        "explain how this technology works",
        "how does this system operate",
        "how is this implemented",
        "walk me through how it works",
        "teach me how this works",
    ],

    "comparison": [
        "compare CAN and UART",
        "compare UART and SPI",
        "what is the difference between CAN and UART",
        "what is the difference between UART and SPI",
        "how are CAN and UART different",
        "how are these two technologies different",
        "CAN versus UART",
        "which is better, CAN or UART",
        "what are the differences between these two",
    ],

    "coding": [
        "write C code for UART",
        "write code for SPI",
        "show me code for this",
        "implement this in C",
        "write Python code for this",
        "generate Verilog for this",
        "how do I implement this in code",
        "give me an example program",
    ],

    "follow_up": [
        "what about SPI",
        "how about CAN",
        "what about that",
        "tell me more about it",
        "explain more",
        "go into more detail",
        "continue from your previous answer",
        "what about the other one",
        "and what about this",
    ],

    "general_chat": [
        "how are you",
        "how are you doing",
        "how is it going",
        "let's talk",
        "I just want to chat",
        "talk with me",
        "say something interesting",
    ],

    "clarification": [
        "what do you mean by that",
        "can you clarify that",
        "what exactly do you mean",
        "which part do you mean",
        "can you explain what you meant",
        "can you rephrase that",
        "I don't understand what you mean",
    ],
}


@lru_cache(maxsize=1)
def _load_model():
    import torch
    from sentence_transformers import SentenceTransformer

    device = (
        "cuda"
        if torch.cuda.is_available()
        else "cpu"
    )

    print(
        f"[RERANKER] Loading {MODEL_NAME} on {device}"
    )

    return SentenceTransformer(
        MODEL_NAME,
        device=device,
    )


@lru_cache(maxsize=1)
def _seed_data():
    intent_names = []
    seed_texts = []

    for intent in DEFAULT_CANDIDATES:

        anchors = RERANK_ANCHORS.get(
            intent,
            ROUTE_SEEDS.get(intent, []),
        )

        for seed in anchors:
            intent_names.append(intent)
            seed_texts.append(seed)

    return (
        tuple(intent_names),
        tuple(seed_texts),
    )


@lru_cache(maxsize=1)
def _seed_embeddings():
    model = _load_model()

    intent_names, seed_texts = _seed_data()

    embeddings = model.encode(
        list(seed_texts),
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )

    return (
        intent_names,
        embeddings,
    )


def rerank(
    text: str,
    candidates: tuple[str, ...] = DEFAULT_CANDIDATES,
    top_k: int = 3,
) -> list[tuple[str, float]]:

    model = _load_model()

    all_intents, all_embeddings = (
        _seed_embeddings()
    )

    allowed = set(candidates)

    selected = [
        i
        for i, intent in enumerate(all_intents)
        if intent in allowed
    ]

    if not selected:
        return []

    query_embedding = model.encode(
        [text],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )[0]

    scores = (
        all_embeddings[selected]
        @ query_embedding
    )

    best_by_intent = {}

    for index, score in zip(
        selected,
        scores,
    ):

        intent = all_intents[index]
        score = float(score)

        previous = best_by_intent.get(
            intent
        )

        if previous is None or score > previous:
            best_by_intent[intent] = score

    ranked = sorted(
        best_by_intent.items(),
        key=lambda item: item[1],
        reverse=True,
    )

    return ranked[:top_k]


def best_match(
    text: str,
    candidates: tuple[str, ...] = DEFAULT_CANDIDATES,
) -> tuple[str | None, float]:

    ranked = rerank(
        text,
        candidates=candidates,
        top_k=1,
    )

    if not ranked:
        return None, 0.0

    return ranked[0]
```

---

## `core/nlu/spacy_layer.py`

```python
from __future__ import annotations

import re


class SpacyLayer:
    """
    Compatibility entity layer for Baxx.

    The class name/API are intentionally kept as SpacyLayer so the rest
    of the NLU pipeline does not need to change.

    spaCy/EntityRuler was previously used here, but its first extraction
    incurred ~1.9 s of cold-start latency. Baxx currently needs only a
    small fixed set of hardware/protocol/platform/device entities, so
    deterministic precompiled regex matching is sufficient.
    """

    PATTERNS = (
        # MCU
        ("MCU", "Raspberry Pi Pico"),
        ("MCU", "Pico 2W"),
        ("MCU", "ESP8266"),
        ("MCU", "ESP32"),
        ("MCU", "STM32"),
        ("MCU", "Arduino"),

        # Protocol
        ("PROTOCOL", "RS485"),
        ("PROTOCOL", "Bluetooth"),
        ("PROTOCOL", "Wi-Fi"),
        ("PROTOCOL", "WiFi"),
        ("PROTOCOL", "I2C"),
        ("PROTOCOL", "UART"),
        ("PROTOCOL", "SPI"),
        ("PROTOCOL", "LoRa"),
        ("PROTOCOL", "BLE"),
        ("PROTOCOL", "CAN"),
        ("PROTOCOL", "MQTT"),

        # Language
        ("LANGUAGE", "C++"),
        ("LANGUAGE", "Verilog"),
        ("LANGUAGE", "Python"),
        ("LANGUAGE", "VHDL"),
        ("LANGUAGE", "C"),

        # Platform
        ("PLATFORM", "Raspberry Pi"),
        ("PLATFORM", "Buildroot"),
        ("PLATFORM", "Linux"),
        ("PLATFORM", "WSL"),
        ("PLATFORM", "Termux"),

        # Device
        ("DEVICE", "swarm robot"),
        ("DEVICE", "music player"),
        ("DEVICE", "robot"),
        ("DEVICE", "phone"),
    )

    def __init__(self) -> None:
        # Compile once when the module/class is instantiated.
        # Custom boundaries work for terms such as C++.
        self._patterns = tuple(
            (
                label,
                term,
                re.compile(
                    rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])",
                    re.IGNORECASE,
                ),
            )
            for label, term in self.PATTERNS
        )

    def extract(self, text: str) -> list[dict]:
        if not text:
            return []

        matches: list[tuple[int, int, str, str]] = []

        for label, term, pattern in self._patterns:
            for match in pattern.finditer(text):
                matches.append(
                    (
                        match.start(),
                        match.end(),
                        label,
                        match.group(0),
                    )
                )

        # Prefer:
        # 1. earliest position
        # 2. longer entity when two entities begin at the same position
        matches.sort(
            key=lambda item: (
                item[0],
                -(item[1] - item[0]),
            )
        )

        selected: list[tuple[int, int, str, str]] = []

        for candidate in matches:
            start, end, label, value = candidate

            # Prevent overlapping entities.
            overlap = False
            for old_start, old_end, _, _ in selected:
                if start < old_end and end > old_start:
                    overlap = True
                    break

            if not overlap:
                selected.append(candidate)

        selected.sort(key=lambda item: item[0])

        return [
            {
                "text": value,
                "label": label,
                "start": start,
                "end": end,
            }
            for start, end, label, value in selected
        ]


# Singleton entity layer.
# Keeps the same API expected by canonicalizer.py while avoiding
# repeated regex compilation.
_LAYER = None


def get_spacy_layer() -> SpacyLayer:
    global _LAYER

    if _LAYER is None:
        _LAYER = SpacyLayer()

    return _LAYER
```

---

## `core/planner/planner.py`

```python
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .validator import PlannerValidator


class PlannerError(RuntimeError):
    """Raised when the planner cannot produce a valid plan."""


class Planner:
    """Qwen 1.5B planner for Baxx request classification."""

    def __init__(
        self,
        endpoint: str = "http://127.0.0.1:18080/v1/chat/completions",
        model: str = "Qwen2.5-1.5B-Instruct-Q4_K_M",
        schema_path: str | Path = "core/planner/schema.json",
        validator: PlannerValidator | None = None,
        timeout: float = 120.0,
    ) -> None:
        self.endpoint = endpoint
        self.model = model
        self.timeout = timeout

        self.schema_path = Path(schema_path)

        try:
            self.schema = json.loads(
                self.schema_path.read_text(
                    encoding="utf-8"
                )
            )
        except (
            OSError,
            json.JSONDecodeError,
        ) as exc:
            raise RuntimeError(
                f"Unable to load planner schema: "
                f"{self.schema_path}"
            ) from exc

        self.validator = (
            validator
            or PlannerValidator(
                schema_path=self.schema_path
            )
        )

    def _system_prompt(self) -> str:
        schema_text = json.dumps(
            self.schema,
            indent=2,
            ensure_ascii=False,
        )

        return (
            "You are the Baxx request planner.\n\n"
            "Your job is ONLY to classify the user's request "
            "and select capabilities.\n\n"
            "Rules:\n"
            "1. Return ONLY one valid JSON object.\n"
            "2. Follow the supplied JSON schema exactly.\n"
            "3. Do not answer the user's question.\n"
            "4. Do not generate code.\n"
            "5. Do not invent capabilities.\n"
            "6. Capabilities must be selected only when clearly "
            "needed for the request.\n"
            "7. If no approved capability is needed, return "
            "an empty capabilities array.\n"
            "8. Do not name concrete models, tools, resources, "
            "or providers in the capabilities field.\n\n"
            "JSON schema:\n"
            f"{schema_text}"
        )

    @staticmethod
    def _extract_content(response: dict[str, Any]) -> str:
        try:
            choices = response["choices"]

            if not isinstance(choices, list) or not choices:
                raise PlannerError(
                    "Planner response contains no choices"
                )

            message = choices[0]["message"]
            content = message["content"]

        except (
            KeyError,
            IndexError,
            TypeError,
        ) as exc:
            raise PlannerError(
                "Invalid planner response structure"
            ) from exc

        if not isinstance(content, str):
            raise PlannerError(
                "Planner response content is not a string"
            )

        return content.strip()

    @staticmethod
    def _parse_json(content: str) -> dict[str, Any]:
        try:
            payload = json.loads(content)
        except json.JSONDecodeError as exc:
            raise PlannerError(
                "Planner returned invalid JSON"
            ) from exc

        if not isinstance(payload, dict):
            raise PlannerError(
                "Planner JSON must be an object"
            )

        return payload

    def plan(self, user_request: str) -> dict[str, Any]:
        user_request = user_request.strip()

        if not user_request:
            raise ValueError(
                "Planner request cannot be empty"
            )

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": self._system_prompt(),
                },
                {
                    "role": "user",
                    "content": user_request,
                },
            ],
            "temperature": 0,
            "max_tokens": 160,
            "stream": False,
        }

        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json"
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout,
            ) as response:
                raw = response.read().decode(
                    "utf-8"
                )

        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
        ) as exc:
            raise PlannerError(
                "Unable to contact planner model"
            ) from exc

        try:
            response_data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PlannerError(
                "Planner server returned invalid JSON"
            ) from exc

        content = self._extract_content(
            response_data
        )

        planner_output = self._parse_json(
            content
        )

        return self.validator.validate(
            planner_output
        )
```

---

## `core/planner/validator.py`

```python
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.resources.capabilities import CapabilityRegistry


class PlannerValidationError(ValueError):
    """Raised when planner output violates the Baxx planner contract."""


class PlannerValidator:
    """Validate and sanitize output produced by the 1.5B planner."""

    def __init__(
        self,
        schema_path: str | Path = "core/planner/schema.json",
        capability_registry: CapabilityRegistry | None = None,
    ) -> None:
        self.schema_path = Path(schema_path)

        try:
            self.schema = json.loads(
                self.schema_path.read_text(
                    encoding="utf-8"
                )
            )
        except (
            OSError,
            json.JSONDecodeError,
        ) as exc:
            raise RuntimeError(
                f"Unable to load planner schema: "
                f"{self.schema_path}"
            ) from exc

        self.capability_registry = (
            capability_registry
            or CapabilityRegistry()
        )

        self._validate_schema_definition()

    def _validate_schema_definition(self) -> None:
        """Validate the parts of schema.json used by this validator."""

        required = self.schema.get("required")
        properties = self.schema.get("properties")

        if not isinstance(required, list):
            raise RuntimeError(
                "Planner schema has invalid 'required' definition"
            )

        if not isinstance(properties, dict):
            raise RuntimeError(
                "Planner schema has invalid 'properties' definition"
            )

    @staticmethod
    def _require_string(
        value: Any,
        field: str,
    ) -> str:
        if not isinstance(value, str):
            raise PlannerValidationError(
                f"Planner field '{field}' must be a string"
            )

        if not value.strip():
            raise PlannerValidationError(
                f"Planner field '{field}' cannot be empty"
            )

        return value.strip()

    @staticmethod
    def _require_string_list(
        value: Any,
        field: str,
        max_items: int,
    ) -> list[str]:
        if not isinstance(value, list):
            raise PlannerValidationError(
                f"Planner field '{field}' must be an array"
            )

        if len(value) > max_items:
            raise PlannerValidationError(
                f"Planner field '{field}' exceeds "
                f"maximum size of {max_items}"
            )

        result: list[str] = []

        for item in value:
            if not isinstance(item, str):
                raise PlannerValidationError(
                    f"Planner field '{field}' must contain "
                    "only strings"
                )

            item = item.strip()

            if not item:
                raise PlannerValidationError(
                    f"Planner field '{field}' contains "
                    "an empty string"
                )

            result.append(item)

        return result

    def validate(
        self,
        payload: Any,
    ) -> dict[str, Any]:

        if not isinstance(payload, dict):
            raise PlannerValidationError(
                "Planner output must be a JSON object"
            )

        required = self.schema["required"]
        properties = self.schema["properties"]

        missing = [
            field
            for field in required
            if field not in payload
        ]

        if missing:
            raise PlannerValidationError(
                "Planner output is missing required fields: "
                + ", ".join(missing)
            )

        unexpected = [
            field
            for field in payload
            if field not in properties
        ]

        if unexpected:
            raise PlannerValidationError(
                "Planner output contains unexpected fields: "
                + ", ".join(unexpected)
            )

        intent = self._require_string(
            payload["intent"],
            "intent",
        )

        operation = self._require_string(
            payload["operation"],
            "operation",
        )

        complexity = self._require_string(
            payload["complexity"],
            "complexity",
        )

        allowed_intents = set(
            properties["intent"]["enum"]
        )

        if intent not in allowed_intents:
            raise PlannerValidationError(
                f"Invalid planner intent: {intent}"
            )

        allowed_operations = set(
            properties["operation"]["enum"]
        )

        if operation not in allowed_operations:
            raise PlannerValidationError(
                f"Invalid planner operation: {operation}"
            )

        allowed_complexities = set(
            properties["complexity"]["enum"]
        )

        if complexity not in allowed_complexities:
            raise PlannerValidationError(
                f"Invalid planner complexity: {complexity}"
            )

        entities = self._require_string_list(
            payload["entities"],
            "entities",
            properties["entities"]["maxItems"],
        )

        capabilities = self._require_string_list(
            payload["capabilities"],
            "capabilities",
            properties["capabilities"]["maxItems"],
        )

        if len(capabilities) != len(set(capabilities)):
            raise PlannerValidationError(
                "Planner capabilities must be unique"
            )

        approved_capabilities = {
            binding.capability
            for binding in self.capability_registry.all()
        }

        unknown_capabilities = sorted(
            set(capabilities)
            - approved_capabilities
        )

        if unknown_capabilities:
            raise PlannerValidationError(
                "Planner requested unregistered capabilities: "
                + ", ".join(unknown_capabilities)
            )

        return {
            "intent": intent,
            "operation": operation,
            "entities": entities,
            "capabilities": capabilities,
            "complexity": complexity,
        }
```

---

## `core/research/__init__.py`

```python
from __future__ import annotations

from importlib import import_module


__all__ = [
    "GroundedResearch",
    "GroundedSource",
    "ResearchBundle",
    "ResearchManager",
    "ResearchMode",
    "SearchResult",
    "ClaimCheck",
    "EvidenceVerifier",
    "VerificationReport",
    "CompressedPassage",
    "CompressedResearch",
    "CompressedSource",
    "EvidenceCompressor",
    "HybridResearchPipeline",
    "HybridResearchResult",
    "RetrievedClaimCheck",
    "RetrievedEvidenceVerifier",
    "RetrievedVerificationReport",
    "ResearchAnswer",
    "ResearchSynthesizer",
    "DeepResearchResult",
    "DeepResearchManager",
]


_LAZY_IMPORTS = {
    "GroundedResearch": (".grounding", "GroundedResearch"),
    "GroundedSource": (".grounding", "GroundedSource"),
    "ResearchBundle": (".types", "ResearchBundle"),
    "SearchResult": (".types", "SearchResult"),
    "ResearchMode": (".policy", "ResearchMode"),
    "ResearchManager": (".manager", "ResearchManager"),

    # Legacy verifier API.
    "ClaimCheck": (".verifier", "ClaimCheck"),
    "EvidenceVerifier": (".verifier", "EvidenceVerifier"),
    "VerificationReport": (".verifier", "VerificationReport"),

    # Legacy compressor API.
    "CompressedPassage": (
        ".compressor",
        "CompressedPassage",
    ),
    "CompressedResearch": (
        ".compressor",
        "CompressedResearch",
    ),
    "CompressedSource": (
        ".compressor",
        "CompressedSource",
    ),
    "EvidenceCompressor": (
        ".compressor",
        "EvidenceCompressor",
    ),

    # Current hybrid research API.
    "HybridResearchPipeline": (
        ".hybrid_pipeline",
        "HybridResearchPipeline",
    ),
    "HybridResearchResult": (
        ".hybrid_pipeline",
        "HybridResearchResult",
    ),

    # Current verification API.
    "RetrievedClaimCheck": (
        ".retrieved_verifier",
        "RetrievedClaimCheck",
    ),
    "RetrievedEvidenceVerifier": (
        ".retrieved_verifier",
        "RetrievedEvidenceVerifier",
    ),
    "RetrievedVerificationReport": (
        ".retrieved_verifier",
        "RetrievedVerificationReport",
    ),

    # Current synthesis API.
    "ResearchAnswer": (
        ".synthesizer",
        "ResearchAnswer",
    ),
    "ResearchSynthesizer": (
        ".synthesizer",
        "ResearchSynthesizer",
    ),
    "DeepResearchResult": (
        ".deep_research",
        "DeepResearchResult",
    ),
    "DeepResearchManager": (
        ".deep_research",
        "DeepResearchManager",
    ),
}


def __getattr__(name: str):
    try:
        module_name, attribute_name = _LAZY_IMPORTS[name]
    except KeyError as exc:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}"
        ) from exc

    module = import_module(
        module_name,
        __name__,
    )

    value = getattr(
        module,
        attribute_name,
    )

    globals()[name] = value

    return value
```

---

## `core/research/cache.py`

```python
from __future__ import annotations

import sqlite3
from pathlib import Path

from .types import SearchResult


class ResearchCache:
    def __init__(
        self,
        path: str | Path,
    ):
        self.path = Path(path)
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._initialize()

    def _connect(self):
        return sqlite3.connect(
            self.path
        )

    def _initialize(self):
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS search_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query TEXT NOT NULL,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    snippet TEXT NOT NULL,
                    source TEXT NOT NULL,
                    fetched_at TEXT NOT NULL
                )
                """
            )

            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS
                idx_search_query
                ON search_results(query)
                """
            )

            conn.commit()

    def save(
        self,
        query: str,
        results: list[SearchResult],
    ):
        with self._connect() as conn:
            for result in results:
                conn.execute(
                    """
                    INSERT INTO search_results (
                        query,
                        title,
                        url,
                        snippet,
                        source,
                        fetched_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        query,
                        result.title,
                        result.url,
                        result.snippet,
                        result.source,
                        result.fetched_at,
                    ),
                )

            conn.commit()

    def get(
        self,
        query: str,
        limit: int = 5,
    ) -> list[SearchResult]:

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    title,
                    url,
                    snippet,
                    source,
                    fetched_at
                FROM search_results
                WHERE query = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (query, limit),
            ).fetchall()

        return [
            SearchResult(
                title=row[0],
                url=row[1],
                snippet=row[2],
                source=row[3],
                fetched_at=row[4],
            )
            for row in rows
        ]
```

---

## `core/research/compressor.py`

```python
from __future__ import annotations

import re
from dataclasses import dataclass

from .grounding import GroundedResearch


@dataclass(frozen=True)
class CompressedPassage:
    text: str
    source_index: int
    original_chars: int
    compressed_chars: int


@dataclass(frozen=True)
class CompressedSource:
    source_index: int
    title: str
    url: str
    passages: tuple[CompressedPassage, ...]


@dataclass(frozen=True)
class CompressedResearch:
    query: str
    sources: tuple[CompressedSource, ...]

    def context(self, max_chars: int = 10000) -> str:
        sections: list[str] = []
        used = 0

        for source in self.sources:
            header = (
                f"[S{source.source_index}] "
                f"{source.title}\n"
                f"URL: {source.url}\n"
            )

            if used + len(header) > max_chars:
                break

            sections.append(header)
            used += len(header)

            for index, passage in enumerate(
                source.passages,
                start=1,
            ):
                block = (
                    f"Evidence {index}:\n"
                    f"{passage.text}\n"
                )

                if used + len(block) > max_chars:
                    break

                sections.append(block)
                used += len(block)

        return "\n".join(sections)


class EvidenceCompressor:
    """
    Deterministic evidence cleanup.

    Goal:
    - preserve factual explanatory sentences
    - remove logs, shell output, generated CLI dumps,
      progress bars and implementation fragments
    - keep only sentences relevant to the query
    """

    MAX_SENTENCES_PER_PASSAGE = 4
    MIN_SENTENCE_LENGTH = 45
    MAX_SENTENCE_LENGTH = 420

    LOG_MARKERS = (
        "ggml_",
        "llama_params_fit:",
        "llama_params_fit_impl:",
        "build:",
        "loading weights:",
        "warning:",
        "main:",
        "srv ",
        "server is listening",
        "operator ():",
        "cleaning up",
        "starting the main loop",
    )

    TECHNICAL_QUERY_TERMS = {
        "memory",
        "gpu",
        "vram",
        "ram",
        "device",
        "cuda",
        "model",
        "context",
        "layer",
        "fit",
        "offload",
        "cpu",
        "mmap",
        "disk",
    }

    def compress(
        self,
        research: GroundedResearch,
    ) -> CompressedResearch:

        compressed_sources = []

        for source_index, grounded_source in enumerate(
            research.sources,
            start=1,
        ):
            compressed_passages = []

            for passage in grounded_source.passages:

                original = passage.text.strip()

                compressed = self._compress_text(
                    original,
                    research.query,
                )

                if not compressed:
                    continue

                compressed_passages.append(
                    CompressedPassage(
                        text=compressed,
                        source_index=source_index,
                        original_chars=len(original),
                        compressed_chars=len(compressed),
                    )
                )

            if compressed_passages:
                compressed_sources.append(
                    CompressedSource(
                        source_index=source_index,
                        title=grounded_source.source.title,
                        url=grounded_source.source.url,
                        passages=tuple(
                            compressed_passages
                        ),
                    )
                )

        return CompressedResearch(
            query=research.query,
            sources=tuple(
                compressed_sources
            ),
        )

    def _compress_text(
        self,
        text: str,
        query: str,
    ) -> str:

        fragments = self._split_into_fragments(
            text
        )

        query_terms = self._terms(query)

        candidates = []

        for fragment in fragments:

            if self._is_machine_generated(
                fragment
            ):
                continue

            sentences = self._split_sentences(
                fragment
            )

            for sentence in sentences:

                sentence = self._clean_sentence(
                    sentence
                )

                if not self._valid_sentence(
                    sentence
                ):
                    continue

                overlap = (
                    self._query_overlap(
                        sentence,
                        query_terms,
                    )
                )

                if overlap == 0:
                    continue

                score = self._sentence_score(
                    sentence,
                    query_terms,
                    overlap,
                )

                candidates.append(
                    (
                        score,
                        sentence,
                    )
                )

        if not candidates:
            return ""

        candidates.sort(
            key=lambda item: item[0],
            reverse=True,
        )

        selected: list[str] = []

        for _, sentence in candidates:
            if sentence in selected:
                continue

            selected.append(sentence)

            if len(selected) >= (
                self.MAX_SENTENCES_PER_PASSAGE
            ):
                break

        # Return roughly source order where possible.
        candidate_text = {
            sentence
            for _, sentence in candidates
        }

        ordered = [
            sentence
            for sentence in self._split_sentences(
                " ".join(fragments)
            )
            if sentence.strip() in candidate_text
            and sentence.strip() in selected
        ]

        if not ordered:
            ordered = selected

        return " ".join(ordered)

    def _split_into_fragments(
        self,
        text: str,
    ) -> list[str]:

        # Split before common llama.cpp diagnostics.
        pattern = (
            r"(?="
            r"(?:ggml_[A-Za-z0-9_]+:|"
            r"llama_params_fit(?:_impl)?:|"
            r"build:|"
            r"main:|"
            r"srv\s|"
            r"warning:|"
            r"loading weights:)"
            r")"
        )

        fragments = re.split(
            pattern,
            text,
            flags=re.IGNORECASE,
        )

        # Also break around shell prompts.
        expanded = []

        for fragment in fragments:

            parts = re.split(
                r"(?=[>$]\s)",
                fragment,
            )

            expanded.extend(parts)

        return [
            fragment.strip()
            for fragment in expanded
            if fragment.strip()
        ]

    def _split_sentences(
        self,
        text: str,
    ) -> list[str]:

        # Break on sentence punctuation and obvious
        # diagnostic boundaries.
        parts = re.split(
            r"(?<=[.!?])\s+|"
            r"(?=\b(?:ggml_|llama_params_fit|"
            r"build:|main:|srv\s))",
            text,
            flags=re.IGNORECASE,
        )

        return [
            part.strip()
            for part in parts
            if part.strip()
        ]

    def _clean_sentence(
        self,
        sentence: str,
    ) -> str:

        sentence = re.sub(
            r"\s+",
            " ",
            sentence,
        ).strip()

        # Remove shell prompt prefixes.
        sentence = re.sub(
            r"^[>$]\s*",
            "",
            sentence,
        )

        # Remove terminal progress fragments.
        sentence = re.sub(
            r"\d+%\s*\|.*?\|",
            "",
            sentence,
        )

        return sentence.strip()

    def _valid_sentence(
        self,
        sentence: str,
    ) -> bool:

        if len(sentence) < (
            self.MIN_SENTENCE_LENGTH
        ):
            return False

        if len(sentence) > (
            self.MAX_SENTENCE_LENGTH
        ):
            return False

        alphanumeric = sum(
            char.isalnum()
            for char in sentence
        )

        if alphanumeric < 30:
            return False

        # Generated command lines.
        if sentence.count("--") >= 2:
            return False

        # Code-like fragments.
        code_markers = (
            "{",
            "}",
            "=>",
            "->",
            "::",
            ";",
        )

        if sum(
            marker in sentence
            for marker in code_markers
        ) >= 3:
            return False

        return True

    def _is_machine_generated(
        self,
        text: str,
    ) -> bool:

        lower = text.lower()

        # Explicit diagnostics.
        if any(
            marker in lower
            for marker in self.LOG_MARKERS
        ):
            # A real explanatory sentence can contain
            # "memory" or "device", but diagnostic
            # lines should be discarded.
            if (
                lower.startswith("ggml_")
                or lower.startswith(
                    "llama_params_fit"
                )
                or lower.startswith("build:")
                or lower.startswith("main:")
                or lower.startswith("srv ")
                or lower.startswith("warning:")
            ):
                return True

        # Large generated command dumps.
        if text.count("--") >= 3:
            return True

        # Excessive escaped regex/path content.
        if text.count("\\") >= 8:
            return True

        # Shell-heavy fragments.
        if (
            text.count("=") >= 8
            and text.count("$") >= 2
        ):
            return True

        return False

    def _sentence_score(
        self,
        sentence: str,
        query_terms: set[str],
        overlap: int,
    ) -> float:

        score = float(overlap) * 2.0

        lower = sentence.lower()

        for term in (
            self.TECHNICAL_QUERY_TERMS
        ):
            if (
                term in query_terms
                and term in lower
            ):
                score += 0.4

        # Prefer explanatory language.
        explanatory = (
            "automatically",
            "adjusts",
            "reduces",
            "distributes",
            "fits",
            "uses",
            "allows",
            "handles",
            "determines",
            "calculates",
            "estimates",
        )

        for word in explanatory:
            if word in lower:
                score += 0.25

        # Slight preference for medium-length factual text.
        score += min(
            len(sentence) / 400.0,
            1.0,
        )

        return score

    def _query_overlap(
        self,
        sentence: str,
        query_terms: set[str],
    ) -> int:

        sentence_terms = self._terms(
            sentence
        )

        return len(
            sentence_terms & query_terms
        )

    def _terms(
        self,
        text: str,
    ) -> set[str]:

        words = re.findall(
            r"[A-Za-z0-9_.-]{3,}",
            text.lower(),
        )

        stopwords = {
            "the",
            "and",
            "for",
            "that",
            "with",
            "this",
            "from",
            "into",
            "about",
            "using",
            "what",
            "how",
            "does",
            "are",
            "was",
            "were",
            "which",
            "when",
            "where",
            "than",
            "then",
            "have",
            "has",
            "will",
            "can",
            "only",
            "also",
            "their",
            "they",
            "them",
            "your",
            "you",
            "its",
            "available",
        }

        return {
            word
            for word in words
            if word not in stopwords
        }
```

---

## `core/research/deep_research.py`

```python
from __future__ import annotations

from dataclasses import dataclass, replace
from urllib.parse import urlparse

from .hybrid_client import RetrievedEvidence
from .hybrid_pipeline import (
    HybridResearchPipeline,
    HybridResearchResult,
)
from .retrieved_verifier import (
    RetrievedEvidenceVerifier,
    RetrievedVerificationReport,
)
from .storm_planner import (
    DeepResearchPlan,
    StormResearchPlanner,
)
from .synthesizer import (
    ResearchAnswer,
    ResearchSynthesizer,
)


@dataclass(frozen=True)
class DeepResearchResult:
    topic: str
    plan: DeepResearchPlan

    question_results: tuple[
        HybridResearchResult,
        ...
    ]

    evidence: tuple[
        RetrievedEvidence,
        ...
    ]

    verification: RetrievedVerificationReport

    answer: ResearchAnswer


class DeepResearchManager:

    def __init__(
        self,
        max_personas: int = 3,
        max_sources_per_question: int = 3,
        max_evidence: int = 6,
    ):
        self.planner = StormResearchPlanner(
            max_personas=max_personas,
        )

        self.pipeline = HybridResearchPipeline()
        self.pipeline.client.timeout = 180.0

        self.verifier = (
            RetrievedEvidenceVerifier()
        )

        self.synthesizer = (
            ResearchSynthesizer()
        )

        self.max_sources_per_question = (
            max_sources_per_question
        )

        self.max_evidence = max(
            3,
            max_evidence,
        )

    @staticmethod
    def _canonical_url(
        url: str,
    ) -> str:
        try:
            parsed = urlparse(url)

            return (
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                parsed.path.rstrip("/"),
            )

        except Exception:
            return (
                url.strip().lower(),
            )

    @staticmethod
    def _evidence_quality(
        item: RetrievedEvidence,
    ) -> tuple:
        level_weight = {
            "primary_or_official": 4,
            "research": 3,
            "vendor_or_primary": 2,
            "secondary": 1,
            "community": 0,
            "low": -1,
        }

        authority = level_weight.get(
            item.evidence_level,
            0,
        )

        score = (
            item.final_score
            if item.final_score is not None
            else item.retrieval_score
        )

        if score is None:
            score = item.score

        if score is None:
            score = 0.0

        return (
            authority,
            float(score),
        )

    def _merge_evidence(
        self,
        results: list[HybridResearchResult],
    ) -> list[RetrievedEvidence]:

        # Keep the strongest evidence for each URL.
        unique = {}

        for result in results:
            for item in result.evidence:

                key = self._canonical_url(
                    item.url
                )

                existing = unique.get(key)

                if existing is None:
                    unique[key] = item
                    continue

                if (
                    self._evidence_quality(item)
                    > self._evidence_quality(existing)
                ):
                    unique[key] = item

        candidates = list(
            unique.values()
        )

        # Authority-first global ordering.
        candidates.sort(
            key=self._evidence_quality,
            reverse=True,
        )

        selected = candidates[
            : self.max_evidence
        ]

        # Give every final source a unique global S#.
        normalized = []

        for source_rank, item in enumerate(
            selected,
            start=1,
        ):
            normalized.append(
                replace(
                    item,
                    rank=source_rank,
                    source_rank=source_rank,
                )
            )

        return normalized

    def research(
        self,
        topic: str,
    ) -> DeepResearchResult:

        topic = topic.strip()

        if not topic:
            raise ValueError(
                "Deep research topic cannot be empty."
            )

        # -------------------------------------------------
        # 1. STORM planning
        # -------------------------------------------------

        plan = self.planner.plan(
            topic
        )

        if not plan.questions:
            raise RuntimeError(
                "STORM produced no usable research questions."
            )

        # -------------------------------------------------
        # 2. Baxx research for each STORM question
        # -------------------------------------------------

        question_results = []

        for question_index, question in enumerate(
            plan.questions,
            start=1,
        ):
            print(
                f"[deep] research question {question_index}/{len(plan.questions)}: {question}"
            )

            try:
                result = self.pipeline.research(
                    query=question,
                    max_sources=(
                        self.max_sources_per_question
                    ),
                    top_k=4,
                )
            except (TimeoutError, OSError, RuntimeError) as exc:
                print(
                    f"[deep] skipped question {question_index}: {exc}"
                )
                continue

            question_results.append(
                result
            )

        if not question_results:
            raise RuntimeError(
                "Deep research failed: every STORM question retrieval failed."
            )

        # -------------------------------------------------
        # 3. Merge and globally rank evidence
        # -------------------------------------------------

        evidence = self._merge_evidence(
            question_results
        )

        if not evidence:
            raise RuntimeError(
                "Deep research produced no evidence."
            )

        # -------------------------------------------------
        # 4. Global cross-source verification
        # -------------------------------------------------

        verification = self.verifier.verify(
            query=topic,
            evidence=evidence,
        )

        # -------------------------------------------------
        # 5. ONE final Qwen synthesis call
        # -------------------------------------------------

        research_prompt = (
            f"{topic}\n\n"
            "The topic was decomposed into these deep-research "
            "questions:\n"
            + "\n".join(
                f"- {question}"
                for question in plan.questions
            )
        )

        answer = self.synthesizer.synthesize(
            query=research_prompt,
            evidence=evidence,
            verification=verification,
        )

        return DeepResearchResult(
            topic=topic,
            plan=plan,
            question_results=tuple(
                question_results
            ),
            evidence=tuple(
                evidence
            ),
            verification=verification,
            answer=answer,
        )
```

---

## `core/research/evidence.py`

```python
from __future__ import annotations

import re
from dataclasses import dataclass

from core.compute import (
    ComputeManager,
    ComputeRequest,
    TaskKind,
)


@dataclass(frozen=True)
class EvidencePassage:
    text: str
    score: float
    index: int


class EvidenceSelector:
    """
    Extract and rank passages relevant to a research question.

    Uses the Baxx compute policy:
    - CUDA when available
    - CPU fallback otherwise

    The semantic model is loaded lazily.
    """

    MODEL_NAME = (
        "sentence-transformers/"
        "all-MiniLM-L6-v2"
    )

    def __init__(
        self,
        max_passages: int = 5,
        min_chars: int = 120,
        max_chars: int = 1800,
    ):
        self.max_passages = max_passages
        self.min_chars = min_chars
        self.max_chars = max_chars

        self.compute = ComputeManager()
        self._model = None
        self._device = None

    def select(
        self,
        query: str,
        text: str,
    ) -> list[EvidencePassage]:

        query = query.strip()
        text = text.strip()

        if not query or not text:
            return []

        passages = self._build_passages(text)

        if not passages:
            return []

        try:
            scores = self._semantic_scores(
                query,
                passages,
            )
        except Exception as exc:
            print(
                "Evidence semantic ranking unavailable; "
                f"using lexical fallback: {exc}"
            )
            scores = self._lexical_scores(
                query,
                passages,
            )

        ranked = [
            EvidencePassage(
                text=passage,
                score=float(score),
                index=index,
            )
            for index, (passage, score) in enumerate(
                zip(passages, scores)
            )
        ]

        ranked.sort(
            key=lambda item: item.score,
            reverse=True,
        )

        return ranked[
            : self.max_passages
        ]

    def _build_passages(
        self,
        text: str,
    ) -> list[str]:

        paragraphs = [
            self._clean_paragraph(part)
            for part in re.split(
                r"\n\s*\n+",
                text,
            )
        ]

        paragraphs = [
            paragraph
            for paragraph in paragraphs
            if len(paragraph) >= self.min_chars
        ]

        if not paragraphs:
            paragraphs = [
                self._clean_paragraph(line)
                for line in text.splitlines()
            ]

            paragraphs = [
                paragraph
                for paragraph in paragraphs
                if len(paragraph) >= self.min_chars
            ]

        passages = []
        current = ""

        for paragraph in paragraphs:
            if not current:
                current = paragraph
                continue

            candidate = (
                current
                + "\n\n"
                + paragraph
            )

            if len(candidate) <= self.max_chars:
                current = candidate
            else:
                passages.append(current)
                current = paragraph

        if current:
            passages.append(current)

        return passages

    def _semantic_scores(
        self,
        query: str,
        passages: list[str],
    ) -> list[float]:

        model = self._get_model()

        embeddings = model.encode(
            [query] + passages,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

        query_vector = embeddings[0]
        passage_vectors = embeddings[1:]

        return [
            float(query_vector @ passage_vector)
            for passage_vector in passage_vectors
        ]

    def _get_model(self):
        if self._model is not None:
            return self._model

        try:
            from sentence_transformers import (
                SentenceTransformer,
            )
        except ImportError as exc:
            raise RuntimeError(
                "sentence-transformers is not installed"
            ) from exc

        plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.ML,
                preferred_accelerator="auto",
            )
        )

        self._device = (
            "cuda"
            if plan.accelerator.value == "cuda"
            else "cpu"
        )

        print(
            "Evidence model device:",
            self._device,
        )

        self._model = SentenceTransformer(
            self.MODEL_NAME,
            device=self._device,
        )

        return self._model

    @staticmethod
    def _lexical_scores(
        query: str,
        passages: list[str],
    ) -> list[float]:

        terms = {
            term
            for term in re.findall(
                r"[a-zA-Z0-9_.-]{3,}",
                query.lower(),
            )
        }

        if not terms:
            return [0.0] * len(passages)

        scores = []

        for passage in passages:
            words = set(
                re.findall(
                    r"[a-zA-Z0-9_.-]{3,}",
                    passage.lower(),
                )
            )

            overlap = (
                len(terms & words)
                / len(terms)
            )

            scores.append(overlap)

        return scores

    @staticmethod
    def _clean_paragraph(
        paragraph: str,
    ) -> str:

        paragraph = paragraph.strip()

        paragraph = re.sub(
            r"\s+",
            " ",
            paragraph,
        )

        return paragraph
```

---

## `core/research/extractor.py`

```python
from __future__ import annotations

import re
from dataclasses import dataclass

from lxml import html


@dataclass(frozen=True)
class ExtractedContent:
    title: str
    text: str
    source_selector: str
    word_count: int


class ContentExtractor:
    """
    Extract readable document content from fetched HTML.

    This is deliberately separate from PageFetcher:
    PageFetcher = network
    ContentExtractor = document structure
    """

    REMOVE_XPATH = (
        "//script",
        "//style",
        "//noscript",
        "//svg",
        "//canvas",
        "//template",
        "//nav",
        "//footer",
        "//header",
        "//aside",
        "//form",
    )

    CANDIDATE_XPATHS = (
        ("article", "//article"),
        ("markdown-body", '//*[contains(concat(" ", normalize-space(@class), " "), " markdown-body ")]'),
        ("main", "//main"),
        ("role-main", '//*[@role="main"]'),
        ("post-content", '//*[contains(@class, "post-content")]'),
        ("article-content", '//*[contains(@class, "article-content")]'),
        ("content", '//*[contains(@class, "content")]'),
    )

    def extract(
        self,
        raw_html: str,
        fallback_title: str = "",
        max_chars: int = 60_000,
    ) -> ExtractedContent:

        if not raw_html.strip():
            return ExtractedContent(
                title=fallback_title,
                text="",
                source_selector="empty",
                word_count=0,
            )

        document = html.fromstring(raw_html)

        for xpath in self.REMOVE_XPATH:
            for node in document.xpath(xpath):
                parent = node.getparent()

                if parent is not None:
                    parent.remove(node)

        title = self._extract_title(
            document,
            fallback_title,
        )

        candidate = None
        selector_name = "document"

        for name, xpath in self.CANDIDATE_XPATHS:
            matches = document.xpath(xpath)

            if not matches:
                continue

            best = max(
                matches,
                key=lambda node: len(
                    " ".join(node.itertext())
                ),
            )

            text = self._clean(
                " ".join(best.itertext())
            )

            if len(text) > 200:
                candidate = text
                selector_name = name
                break

        if candidate is None:
            candidate = self._clean(
                " ".join(document.itertext())
            )
            selector_name = "document"

        if len(candidate) > max_chars:
            candidate = candidate[:max_chars]

            # Avoid returning half a word/URL where possible.
            candidate = candidate.rsplit(
                " ",
                1,
            )[0]

        return ExtractedContent(
            title=title,
            text=candidate,
            source_selector=selector_name,
            word_count=len(
                candidate.split()
            ),
        )

    @staticmethod
    def _extract_title(
        document,
        fallback: str,
    ) -> str:

        headings = document.xpath(
            "//h1"
        )

        if headings:
            text = ContentExtractor._clean(
                " ".join(
                    headings[0].itertext()
                )
            )

            if text:
                return text

        titles = document.xpath(
            "//title"
        )

        if titles:
            text = ContentExtractor._clean(
                " ".join(
                    titles[0].itertext()
                )
            )

            if text:
                return text

        return fallback.strip()

    @staticmethod
    def _clean(text: str) -> str:
        text = text.replace("\xa0", " ")

        text = re.sub(
            r"[ \t\r\f\v]+",
            " ",
            text,
        )

        text = re.sub(
            r"\n\s*\n+",
            "\n\n",
            text,
        )

        return text.strip()
```

---

## `core/research/fetcher.py`

```python
from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


@dataclass(frozen=True)
class FetchedPage:
    url: str
    title: str
    text: str
    status_code: int
    content_type: str
    raw_html: str = ""


class _HTMLTextExtractor(HTMLParser):
    SKIP_TAGS = {
        "script",
        "style",
        "noscript",
        "svg",
        "canvas",
        "template",
    }

    BLOCK_TAGS = {
        "p",
        "div",
        "section",
        "article",
        "main",
        "header",
        "footer",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "br",
    }

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self.skip_depth = 0
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()

        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
            return

        if tag == "title":
            self.in_title = True

        if self.skip_depth == 0 and tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()

        if tag in self.SKIP_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return

        if tag == "title":
            self.in_title = False

        if self.skip_depth == 0 and tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.skip_depth:
            return

        text = data.strip()

        if not text:
            return

        if self.in_title:
            self.title_parts.append(text)

        self.parts.append(text)


class PageFetcher:
    USER_AGENT = (
        "Baxx/ResearchBot "
        "(local research assistant; "
        "fetches user-requested public pages)"
    )

    def __init__(
        self,
        timeout: float = 15.0,
        max_bytes: int = 5_000_000,
    ):
        self.timeout = timeout
        self.max_bytes = max_bytes

    def fetch(self, url: str) -> FetchedPage:
        url = url.strip()

        if not url.startswith(("http://", "https://")):
            raise ValueError(
                f"Unsupported URL: {url}"
            )

        request = Request(
            url,
            headers={
                "User-Agent": self.USER_AGENT,
                "Accept": (
                    "text/html,"
                    "application/xhtml+xml,"
                    "application/pdf;"
                    "q=0.8,*/*;q=0.5"
                ),
            },
        )

        try:
            with urlopen(
                request,
                timeout=self.timeout,
            ) as response:

                status = response.status
                content_type = (
                    response.headers.get(
                        "Content-Type",
                        "",
                    ).lower()
                )

                data = response.read(
                    self.max_bytes + 1
                )

        except HTTPError as exc:
            raise RuntimeError(
                f"HTTP {exc.code} while fetching {url}"
            ) from exc

        except URLError as exc:
            raise RuntimeError(
                f"Network error while fetching {url}: {exc.reason}"
            ) from exc

        if len(data) > self.max_bytes:
            raise RuntimeError(
                f"Page exceeds {self.max_bytes} byte limit: {url}"
            )

        if "text/html" not in content_type and (
            "application/xhtml+xml"
            not in content_type
        ):
            raise RuntimeError(
                f"Unsupported content type for HTML extractor: "
                f"{content_type}"
            )

        charset = self._charset(
            content_type
        )

        html = data.decode(
            charset,
            errors="replace",
        )

        parser = _HTMLTextExtractor()
        parser.feed(html)
        parser.close()

        text = self._clean_text(
            "\n".join(parser.parts)
        )

        title = self._clean_text(
            " ".join(parser.title_parts)
        )

        return FetchedPage(
            url=url,
            title=title,
            text=text,
            status_code=status,
            content_type=content_type,
            raw_html=html,
        )

    @staticmethod
    def _charset(content_type: str) -> str:
        match = re.search(
            r"charset=([^\s;]+)",
            content_type,
            flags=re.IGNORECASE,
        )

        return (
            match.group(1).strip('"')
            if match
            else "utf-8"
        )

    @staticmethod
    def _clean_text(text: str) -> str:
        text = re.sub(
            r"[ \t]+",
            " ",
            text,
        )

        text = re.sub(
            r"\n\s*\n\s*\n+",
            "\n\n",
            text,
        )

        return text.strip()
```

---

## `core/research/grounding.py`

```python
from __future__ import annotations

from dataclasses import dataclass

from .evidence import EvidencePassage
from .types import SearchResult


@dataclass(frozen=True)
class GroundedSource:
    source: SearchResult
    passages: tuple[EvidencePassage, ...]


@dataclass(frozen=True)
class GroundedResearch:
    query: str
    sources: tuple[GroundedSource, ...]
    search_from_cache: bool

    @property
    def empty(self) -> bool:
        return not self.sources

    def context(
        self,
        max_chars: int = 12_000,
    ) -> str:
        lines = [
            "GROUNDED RESEARCH EVIDENCE",
            f"Question: {self.query}",
            "",
        ]

        used_chars = 0

        for source_index, grounded in enumerate(
            self.sources,
            1,
        ):
            source = grounded.source

            lines.extend(
                [
                    f"[SOURCE {source_index}]",
                    f"Title: {source.title}",
                    f"URL: {source.url}",
                    f"Evidence level: {source.evidence_level}",
                    f"Source score: {source.relevance_score:.3f}",
                    "",
                ]
            )

            for passage_index, passage in enumerate(
                grounded.passages,
                1,
            ):
                block = (
                    f"[PASSAGE {source_index}.{passage_index}] "
                    f"score={passage.score:.3f}\n"
                    f"{passage.text}\n\n"
                )

                if (
                    used_chars
                    + len(block)
                    > max_chars
                ):
                    return "\n".join(lines)

                lines.append(block)
                used_chars += len(block)

        return "\n".join(lines)
```

---

## `core/research/hybrid_client.py`

```python
from __future__ import annotations

import json
from dataclasses import dataclass
from urllib.request import Request, urlopen


DEFAULT_ENDPOINT = (
    "http://127.0.0.1:8091/retrieve"
)


@dataclass(frozen=True)
class RetrievedEvidence:

    rank: int
    score: float | None
    final_score: float | None
    retrieval_score: float | None
    authority_score: float | None

    source_index: int | None
    source_rank: int | None

    title: str
    url: str
    domain: str

    evidence_level: str

    header: str | None
    parent_headers: list[str]

    content: str


class HybridResearchClient:

    def __init__(
        self,
        endpoint: str = DEFAULT_ENDPOINT,
        timeout: float = 90.0,
    ):
        self.endpoint = endpoint
        self.timeout = timeout

    def health(self):

        health_url = self.endpoint.replace(
            "/retrieve",
            "/health",
        )

        request = Request(
            health_url,
            method="GET",
        )

        with urlopen(
            request,
            timeout=self.timeout,
        ) as response:

            return json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

    def retrieve(
        self,
        query: str,
        sources: list[dict],
        top_k: int = 5,
    ):

        payload = {
            "query": query,
            "sources": sources,
            "top_k": top_k,
        }

        body = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")

        request = Request(
            self.endpoint,
            data=body,
            headers={
                "Content-Type":
                    "application/json",
            },
            method="POST",
        )

        with urlopen(
            request,
            timeout=self.timeout,
        ) as response:

            return json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

    def retrieve_evidence(
        self,
        query: str,
        sources: list[dict],
        top_k: int = 5,
    ):

        result = self.retrieve(
            query,
            sources,
            top_k,
        )

        return [
            RetrievedEvidence(
                rank=item["rank"],
                score=item.get("score"),
                final_score=item.get(
                    "final_score"
                ),
                retrieval_score=item.get(
                    "retrieval_score"
                ),
                authority_score=item.get(
                    "authority_score"
                ),
                source_index=item.get(
                    "source_index"
                ),
                source_rank=item.get(
                    "source_rank"
                ),
                title=item.get(
                    "title",
                    "",
                ),
                url=item.get(
                    "url",
                    "",
                ),
                domain=item.get(
                    "domain",
                    "",
                ),
                evidence_level=item.get(
                    "evidence_level",
                    "secondary",
                ),
                header=item.get(
                    "header"
                ),
                parent_headers=item.get(
                    "parent_headers",
                    [],
                ),
                content=item.get(
                    "content",
                    "",
                ),
            )
            for item in result.get(
                "documents",
                [],
            )
        ]
```

---

## `core/research/hybrid_pipeline.py`

```python
from __future__ import annotations

import logging
from dataclasses import dataclass

from .hybrid_client import (
    HybridResearchClient,
    RetrievedEvidence,
)
from .ranker import SourceRanker
from .retrieved_verifier import RetrievedEvidenceVerifier
from .web import WebSearchProvider


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HybridResearchResult:
    query: str
    search_results: list
    ranked_sources: list
    evidence: list[RetrievedEvidence]
    verification: object


class HybridResearchPipeline:

    # Targeted official-source discovery for common ecosystems.
    #
    # This is deliberately small and deterministic. It supplements ordinary
    # web search; it does not replace it.
    OFFICIAL_SITE_HINTS = (
        (
            "llama.cpp",
            "site:github.com/ggml-org/llama.cpp",
        ),
        (
            "pytorch",
            "site:pytorch.org/docs",
        ),
        (
            "tensorflow",
            "site:tensorflow.org",
        ),
        (
            "hugging face",
            "site:huggingface.co/docs",
        ),
        (
            "transformers",
            "site:huggingface.co/docs/transformers",
        ),
        (
            "cuda",
            "site:docs.nvidia.com/cuda",
        ),
        (
            "nvidia",
            "site:docs.nvidia.com",
        ),
        (
            "kubernetes",
            "site:kubernetes.io/docs",
        ),
        (
            "docker",
            "site:docs.docker.com",
        ),
        (
            "git",
            "site:git-scm.com/docs",
        ),
        (
            "cmake",
            "site:cmake.org/cmake/help",
        ),
        (
            "python",
            "site:docs.python.org",
        ),
        (
            "c++",
            "site:en.cppreference.com",
        ),
    )

    def __init__(
        self,
        endpoint: str = (
            "http://127.0.0.1:8091/retrieve"
        ),
    ):
        self.search = WebSearchProvider()
        self.ranker = SourceRanker()

        self.verifier = (
            RetrievedEvidenceVerifier()
        )

        self.client = HybridResearchClient(
            endpoint=endpoint
        )

    def _official_search_queries(
        self,
        query: str,
    ) -> list[str]:
        lowered = query.lower()

        queries = []

        for keyword, site_filter in self.OFFICIAL_SITE_HINTS:
            if keyword in lowered:
                queries.append(
                    f"{site_filter} {query}"
                )

        if "llama.cpp" in lowered:
            queries.extend(
                [
                    "site:github.com/ggml-org/llama.cpp/tools/fit-params "
                    "llama_params_fit fit params GPU memory",
                    "site:github.com/ggml-org/llama.cpp "
                    "llama_params_fit GPU memory fitting",
                    "site:github.com/ggml-org/llama.cpp "
                    "fit-params README GPU memory",
                ]
            )

        return queries

    @staticmethod
    def _canonical_url(
        url: str,
    ) -> str:
        return (
            url.strip()
            .lower()
            .rstrip("/")
        )

    def _deduplicate_results(
        self,
        results: list,
    ) -> list:
        seen = set()
        unique = []

        for result in results:
            key = self._canonical_url(
                result.url
            )

            if not key:
                continue

            if key in seen:
                continue

            seen.add(key)
            unique.append(result)

        return unique

    def _collect_search_results(
        self,
        query: str,
        max_sources: int,
    ) -> list:
        # -----------------------------------------------------
        # Normal search
        # -----------------------------------------------------

        try:
            normal_results = self.search.search(
                query,
                max_results=max_sources * 2,
            )
        except Exception as exc:
            # Normal web search is best-effort. Continue to targeted
            # official-source discovery even when every DDGS backend fails.
            logger.warning(
                "Normal web search unavailable; continuing with "
                "official-source discovery: %s",
                exc,
            )
            normal_results = []

        combined = list(normal_results)

        # -----------------------------------------------------
        # Targeted official-source discovery
        # -----------------------------------------------------

        official_queries = (
            self._official_search_queries(
                query
            )
        )

        for official_query in official_queries:

            try:
                official_results = (
                    self.search.search(
                        official_query,
                        max_results=max_sources,
                    )
                )

                logger.info(
                    "Official-source discovery: "
                    "query=%r results=%d",
                    official_query,
                    len(official_results),
                )

                combined.extend(
                    official_results
                )

            except Exception as exc:
                # Official discovery is supplementary.
                # A failure here must never kill normal research.
                logger.warning(
                    "Official-source discovery failed: "
                    "query=%r error=%s",
                    official_query,
                    exc,
                )

        # -----------------------------------------------------
        # Merge + URL deduplication
        # -----------------------------------------------------

        return self._deduplicate_results(
            combined
        )

    @staticmethod
    def _source_domain(result) -> str:
        url = str(getattr(result, "url", "") or "").strip()

        if "://" not in url:
            return ""

        return (
            url.split("://", 1)[1]
            .split("/", 1)[0]
            .lower()
            .split(":", 1)[0]
            .removeprefix("www.")
        )

    def _select_diverse_sources(
        self,
        ranked_sources: list,
        max_sources: int,
    ) -> list:
        if len(ranked_sources) <= max_sources:
            return ranked_sources

        selected = []
        used_domains = set()

        # Pass 1:
        # Keep the highest-ranked source from each distinct domain.
        for result in ranked_sources:
            domain = self._source_domain(result)

            if domain and domain in used_domains:
                continue

            selected.append(result)

            if domain:
                used_domains.add(domain)

            if len(selected) >= max_sources:
                return selected

        # Pass 2:
        # If there are not enough distinct domains, fill remaining slots
        # using the original authority ranking.
        selected_ids = {id(item) for item in selected}

        for result in ranked_sources:
            if id(result) in selected_ids:
                continue

            selected.append(result)

            if len(selected) >= max_sources:
                break

        return selected

    def research(
        self,
        query: str,
        max_sources: int = 5,
        top_k: int = 5,
    ) -> HybridResearchResult:

        # -----------------------------------------------------
        # 1. Search
        # -----------------------------------------------------

        search_results = (
            self._collect_search_results(
                query,
                max_sources,
            )
        )

        if not search_results:
            raise RuntimeError(
                "No web search results were available. "
                "DDGS backends may be temporarily unavailable."
            )

        # -----------------------------------------------------
        # 2. Baxx source ranking
        #
        # official/research/vendor sources are ranked before
        # generic secondary sources.
        # -----------------------------------------------------

        ranked_sources = self.ranker.rank(
            query,
            search_results,
        )

        ranked_sources = self._select_diverse_sources(
            ranked_sources,
            max_sources,
        )

        # -----------------------------------------------------
        # 3. Convert SearchResult objects into service payload
        # -----------------------------------------------------

        sources = []

        for source_rank, result in enumerate(
            ranked_sources,
            start=1,
        ):

            sources.append(
                {
                    "url": result.url,
                    "title": result.title,

                    "domain": getattr(
                        result,
                        "domain",
                        "",
                    ),

                    "snippet": getattr(
                        result,
                        "snippet",
                        "",
                    ),

                    "relevance_score":
                        getattr(
                            result,
                            "relevance_score",
                            None,
                        ),

                    "evidence_level":
                        getattr(
                            result,
                            "evidence_level",
                            "secondary",
                        ),

                    # Preserve Baxx's source ranking.
                    "source_rank":
                        source_rank,
                }
            )

        # -----------------------------------------------------
        # 4. Crawl + hybrid retrieval
        # -----------------------------------------------------

        evidence = self.client.retrieve_evidence(
            query=query,
            sources=sources,
            top_k=top_k,
        )

        verification = self.verifier.verify(
            query=query,
            evidence=evidence,
        )

        return HybridResearchResult(
            query=query,
            search_results=search_results,
            ranked_sources=ranked_sources,
            evidence=evidence,
            verification=verification,
        )
```

---

## `core/research/manager.py`

```python
from __future__ import annotations

from pathlib import Path

from .cache import ResearchCache
from .grounding import (
    GroundedResearch,
    GroundedSource,
)
from .hybrid_pipeline import (
    HybridResearchPipeline,
)
from .synthesizer import (
    ResearchAnswer,
    ResearchSynthesizer,
)
from .policy import (
    ResearchMode,
    ResearchPolicy,
)
from .ranker import SourceRanker
from .types import (
    ResearchBundle,
    SearchResult,
)
from .web import WebSearchProvider
from .evidence import EvidencePassage


class ResearchManager:

    def __init__(
        self,
        cache_path: str | Path = "data/research.db",
    ):
        self.policy = ResearchPolicy()

        # Existing lightweight search/cache path remains available through
        # ResearchManager.search().
        self.web = WebSearchProvider()

        self.cache = ResearchCache(
            cache_path
        )

        self.ranker = SourceRanker()

        # New production research path.
        self.hybrid = HybridResearchPipeline()
        self.synthesizer = ResearchSynthesizer()

        # Most recent hybrid result is retained so higher-level callers can
        # inspect evidence/verification without changing gather()'s return
        # type.
        self.last_hybrid_result = None
        self.last_answer = None

    def mode(
        self,
        query: str,
    ) -> ResearchMode:
        return self.policy.classify(query)

    def search(
        self,
        query: str,
        max_results: int = 5,
        use_cache: bool = True,
    ) -> ResearchBundle:

        query = query.strip()

        if not query:
            return ResearchBundle(
                query="",
                results=(),
            )

        cached = []

        if use_cache:
            cached = self.cache.get(
                query,
                limit=max_results * 3,
            )

        if cached:
            ranked = self.ranker.rank(
                query,
                cached,
            )[:max_results]

            return ResearchBundle(
                query=query,
                results=tuple(ranked),
                from_cache=True,
            )

        raw_results = self.web.search(
            query,
            max_results=max_results * 3,
        )

        self.cache.save(
            query,
            raw_results,
        )

        ranked = self.ranker.rank(
            query,
            raw_results,
        )[:max_results]

        return ResearchBundle(
            query=query,
            results=tuple(ranked),
            from_cache=False,
        )

    def research(
        self,
        query: str,
        max_sources: int = 5,
        top_k: int = 5,
    ) -> ResearchAnswer:
        """
        Run the normal grounded research path.

        Exactly one local LLM synthesis call is made after retrieval
        and cross-source verification.
        """

        query = query.strip()

        if not query:
            raise ValueError(
                "Research query cannot be empty."
            )

        result = self.hybrid.research(
            query=query,
            max_sources=max_sources,
            top_k=top_k,
        )

        self.last_hybrid_result = result

        answer = self.synthesizer.synthesize(
            query=query,
            evidence=result.evidence,
            verification=result.verification,
        )

        self.last_answer = answer

        return answer

    @staticmethod
    def _to_search_result(
        evidence,
    ) -> SearchResult:
        score = (
            evidence.final_score
            if evidence.final_score is not None
            else evidence.retrieval_score
        )

        if score is None:
            score = 0.0

        return SearchResult(
            title=evidence.title,
            url=evidence.url,
            snippet=evidence.content[:1000],
            source="hybrid",
            relevance_score=float(score),
            evidence_level=evidence.evidence_level,
        )

    @staticmethod
    def _to_evidence_passage(
        evidence,
        index: int,
    ) -> EvidencePassage:
        score = (
            evidence.retrieval_score
            if evidence.retrieval_score is not None
            else evidence.score
        )

        if score is None:
            score = 0.0

        return EvidencePassage(
            text=evidence.content,
            score=float(score),
            index=index,
        )

    def gather(
        self,
        query: str,
        max_sources: int = 5,
        passages_per_source: int = 3,
        max_chars: int = 12_000,
    ) -> GroundedResearch:

        query = query.strip()

        if not query:
            return GroundedResearch(
                query="",
                sources=(),
                search_from_cache=False,
            )

        # Preserve the old gather() signature while using the new hybrid
        # research stack internally.
        top_k = max(
            max_sources,
            max_sources * max(
                1,
                passages_per_source,
            ),
        )

        result = self.hybrid.research(
            query=query,
            max_sources=max_sources,
            top_k=top_k,
        )

        self.last_hybrid_result = result

        grounded_sources = []

        for index, evidence in enumerate(
            result.evidence,
            start=1,
        ):
            source = self._to_search_result(
                evidence
            )

            passage = self._to_evidence_passage(
                evidence,
                index,
            )

            grounded_sources.append(
                GroundedSource(
                    source=source,
                    passages=(passage,),
                )
            )

        grounded = GroundedResearch(
            query=query,
            sources=tuple(
                grounded_sources
            ),
            search_from_cache=False,
        )

        # Preserve the existing context-budget behavior.
        grounded.context(
            max_chars=max_chars
        )

        return grounded
```

---

## `core/research/policy.py`

```python
from __future__ import annotations

from enum import Enum


class ResearchMode(str, Enum):
    DIRECT = "direct"
    VERIFY = "verify"
    WEB = "web"


WEB_TRIGGERS = (
    "latest",
    "today",
    "current",
    "recent",
    "news",
    "release",
    "version",
    "price",
    "pricing",
    "specification",
    "specifications",
    "official",
    "search",
    "look up",
    "look it up",
    "research",
    "find papers",
    "find paper",
    "paper",
    "papers",
    "sources",
    "source",
    "citation",
    "citations",
    "verify",
    "what happened",
    "this year",
    "2026",
)


VERIFY_TRIGGERS = (
    "compare",
    "comparison",
    "technically",
    "accurate",
    "is it true",
    "correct",
    "difference between",
)


class ResearchPolicy:

    def classify(
        self,
        text: str,
    ) -> ResearchMode:

        normalized = text.lower().strip()

        if not normalized:
            return ResearchMode.DIRECT

        for trigger in WEB_TRIGGERS:
            if trigger in normalized:
                return ResearchMode.WEB

        for trigger in VERIFY_TRIGGERS:
            if trigger in normalized:
                return ResearchMode.VERIFY

        return ResearchMode.DIRECT
```

---

## `core/research/ranker.py`

```python
from __future__ import annotations

from dataclasses import replace
from urllib.parse import urlparse

from .types import SearchResult


# Highest-trust domains for technical/current information.
TIER_1 = {
    "gov",
    "edu",
    "ietf.org",
    "rfc-editor.org",
    "w3.org",
    "nist.gov",
    "nasa.gov",
    "who.int",
    "docs.python.org",
    "developer.mozilla.org",
    "docs.github.com",
    "github.com",
}

# Academic/research sources.
TIER_2 = {
    "ieee.org",
    "acm.org",
    "arxiv.org",
    "doi.org",
    "nature.com",
    "science.org",
    "sciencedirect.com",
    "springer.com",
    "researchgate.net",
}

# Official vendor/manufacturer sources.
TIER_3 = {
    "nvidia.com",
    "amd.com",
    "intel.com",
    "qualcomm.com",
    "st.com",
    "ti.com",
    "nxp.com",
    "microchip.com",
    "silabs.com",
    "espressif.com",
    "raspberrypi.com",
    "arduino.cc",
    "arm.com",
    "python.org",
    "rust-lang.org",
    "nodejs.org",
}

# Useful community/secondary sources.
TIER_4 = {
    "stackoverflow.com",
    "superuser.com",
    "serverfault.com",
    "reddit.com",
    "dev.to",
    "medium.com",
}

LOW_TRUST = {
    "pinterest.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
}


# GitHub repositories that are explicitly recognized as the
# upstream/official repository for the corresponding project.
#
# Do not treat github.com itself as an official source: forks,
# mirrors, personal repositories and unrelated projects also live there.
GITHUB_OFFICIAL_REPOS = {
    "ggml-org/llama.cpp",
}


class SourceRanker:
    """
    Rank search results by authority, relevance and source type.

    This is a ranking signal, not a truth detector.
    Actual evidence verification will come later.
    """

    def rank(
        self,
        query: str,
        results: list[SearchResult],
    ) -> list[SearchResult]:

        query_terms = self._terms(query)

        candidates = []

        for result in results:
            url = result.url.strip()

            if not url:
                continue

            score = self._score(
                query_terms,
                result,
            )

            candidates.append(
                replace(
                    result,
                    relevance_score=round(score, 4),
                    evidence_level=self._evidence_level(
                        self._domain(result.url),
                        result.url,
                    ),
                )
            )

        candidates.sort(
            key=lambda item: item.relevance_score,
            reverse=True,
        )

        return self._deduplicate(candidates)


    def _evidence_level(
        self,
        domain: str,
        url: str = "",
    ) -> str:

        if domain == "github.com":
            if self._is_official_github_repo(url):
                return "primary_or_official"

            return "secondary"

        if domain in TIER_1:
            return "primary_or_official"

        if domain in TIER_2:
            return "research"

        if domain in TIER_3:
            return "vendor_or_primary"

        if domain in TIER_4:
            return "community"

        if domain in LOW_TRUST:
            return "low"

        return "secondary"

    def _score(
        self,
        query_terms: set[str],
        result: SearchResult,
    ) -> float:

        domain = self._domain(result.url)

        score = self._authority_score(
            domain,
            result.url,
        )

        text = (
            f"{result.title} "
            f"{result.snippet}"
        ).lower()

        matching_terms = sum(
            1
            for term in query_terms
            if term in text
        )

        if query_terms:
            relevance = (
                matching_terms
                / len(query_terms)
            )
        else:
            relevance = 0.0

        score += relevance * 3.0

        query_lower = " ".join(query_terms)

        # Research intent.
        if any(
            word in query_lower
            for word in (
                "paper",
                "papers",
                "research",
                "study",
                "journal",
                "algorithm",
            )
        ):
            if domain in TIER_2:
                score += 3.0

        # Official/current/software intent.
        if any(
            word in query_lower
            for word in (
                "official",
                "documentation",
                "docs",
                "api",
                "release",
                "version",
                "github",
            )
        ):
            if (
                domain in TIER_1
                or (
                    domain == "github.com"
                    and self._is_official_github_repo(
                        result.url
                    )
                )
            ):
                score += 3.0

        # Manufacturer / hardware intent.
        if any(
            word in query_lower
            for word in (
                "stm32",
                "esp32",
                "nvidia",
                "amd",
                "intel",
                "microcontroller",
                "datasheet",
                "gpu",
            )
        ):
            if domain in TIER_3:
                score += 3.0

        return score

    @staticmethod
    def _terms(query: str) -> set[str]:
        return {
            word.strip(".,:;!?()[]{}\"'")
            for word in query.lower().split()
            if len(word.strip()) >= 3
        }

    @staticmethod
    def _domain(url: str) -> str:
        try:
            host = urlparse(url).netloc.lower()
        except Exception:
            return ""

        if host.startswith("www."):
            host = host[4:]

        # Reduce subdomains to their registrable-looking suffix
        # for our simple source policy.
        parts = host.split(".")

        if len(parts) >= 2:
            return ".".join(parts[-2:])

        return host

    def _authority_score(
        self,
        domain: str,
        url: str = "",
    ) -> float:

        if domain == "github.com":
            if self._is_official_github_repo(url):
                return 10.0

            return 3.0

        if domain in TIER_1:
            return 10.0

        if domain in TIER_2:
            return 8.5

        if domain in TIER_3:
            return 8.0

        if domain in TIER_4:
            return 4.0

        if domain in LOW_TRUST:
            return 1.0

        # Unknown sources remain usable, but start below
        # recognized authoritative sources.
        return 3.0

    @staticmethod
    def _is_official_github_repo(
        url: str,
    ) -> bool:

        try:
            parsed = urlparse(url)

            if parsed.netloc.lower() not in {
                "github.com",
                "www.github.com",
            }:
                return False

            parts = [
                part
                for part in parsed.path.strip("/").split("/")
                if part
            ]

            if len(parts) < 2:
                return False

            repo = (
                f"{parts[0]}/{parts[1]}"
            ).lower()

            return repo in {
                item.lower()
                for item in GITHUB_OFFICIAL_REPOS
            }

        except Exception:
            return False

    @staticmethod
    def _deduplicate(
        results: list[SearchResult],
    ) -> list[SearchResult]:

        seen = set()
        unique = []

        for result in results:
            try:
                parsed = urlparse(result.url)

                canonical = (
                    f"{parsed.scheme.lower()}://"
                    f"{parsed.netloc.lower()}"
                    f"{parsed.path.rstrip('/')}"
                )
            except Exception:
                canonical = result.url.strip().lower()

            if canonical in seen:
                continue

            seen.add(canonical)
            unique.append(result)

        return unique
```

---

## `core/research/retrieved_verifier.py`

```python
from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from sentence_transformers import CrossEncoder, SentenceTransformer

from core.compute import (
    ComputeManager,
    ComputeRequest,
    TaskKind,
)

from .hybrid_client import RetrievedEvidence


@dataclass(frozen=True)
class RetrievedClaimCheck:
    left_source_rank: int
    right_source_rank: int

    left_title: str
    right_title: str

    semantic_similarity: float

    contradiction_score: float
    entailment_score: float
    neutral_score: float

    relation: str


@dataclass(frozen=True)
class RetrievedVerificationReport:
    checks: tuple[RetrievedClaimCheck, ...]

    @property
    def contradictions(
        self,
    ) -> tuple[RetrievedClaimCheck, ...]:
        return tuple(
            check
            for check in self.checks
            if check.relation == "contradiction"
        )

    @property
    def has_contradictions(self) -> bool:
        return bool(self.contradictions)


class RetrievedEvidenceVerifier:

    EMBEDDING_MODEL = (
        "sentence-transformers/"
        "all-MiniLM-L6-v2"
    )

    NLI_MODEL = (
        "cross-encoder/"
        "nli-MiniLM2-L6-H768"
    )

    SEMANTIC_THRESHOLD = 0.50
    CONTRADICTION_THRESHOLD = 0.80

    def __init__(self):
        self.compute = ComputeManager()

        self._embedding_model = None
        self._nli_model = None

        self.device = self._select_device()

    def _select_device(self) -> str:

        plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.ML,
                preferred_accelerator="auto",
            )
        )

        if plan.accelerator.value == "cuda":
            return "cuda"

        return "cpu"

    def _load_models(self):

        if self._embedding_model is None:

            print(
                "Retrieved verifier embedding device:",
                self.device,
            )

            self._embedding_model = (
                SentenceTransformer(
                    self.EMBEDDING_MODEL,
                    device=self.device,
                )
            )

        if self._nli_model is None:

            print(
                "Retrieved verifier NLI device:",
                self.device,
            )

            self._nli_model = CrossEncoder(
                self.NLI_MODEL,
                device=self.device,
            )

    def verify(
        self,
        query: str,
        evidence: list[RetrievedEvidence],
    ) -> RetrievedVerificationReport:

        if len(evidence) < 2:
            return RetrievedVerificationReport(
                checks=()
            )

        self._load_models()

        # One evidence passage per source.
        unique = {}

        for item in evidence:

            source_key = (
                item.source_rank
                if item.source_rank is not None
                else item.source_index
            )

            if source_key is None:
                source_key = id(item)

            if source_key not in unique:
                unique[source_key] = item

        selected = list(
            unique.values()
        )

        snippets = [
            self._clean_evidence(
                item.content,
                query,
            )
            for item in selected
        ]

        embeddings = self._embedding_model.encode(
            snippets,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

        checks = []

        for left_index in range(
            len(selected)
        ):

            for right_index in range(
                left_index + 1,
                len(selected),
            ):

                similarity = float(
                    np.dot(
                        embeddings[left_index],
                        embeddings[right_index],
                    )
                )

                if similarity < self.SEMANTIC_THRESHOLD:
                    continue

                left_text = snippets[left_index]
                right_text = snippets[right_index]

                forward = self._predict(
                    left_text,
                    right_text,
                )

                reverse = self._predict(
                    right_text,
                    left_text,
                )

                contradiction = min(
                    forward[0],
                    reverse[0],
                )

                entailment = max(
                    forward[1],
                    reverse[1],
                )

                neutral = (
                    forward[2]
                    +
                    reverse[2]
                ) / 2.0

                if (
                    contradiction
                    >= self.CONTRADICTION_THRESHOLD
                    and contradiction > entailment
                    and contradiction > neutral
                ):
                    relation = "contradiction"

                elif entailment >= 0.80:
                    relation = "entailment"

                else:
                    relation = "neutral"

                left = selected[left_index]
                right = selected[right_index]

                checks.append(
                    RetrievedClaimCheck(
                        left_source_rank=(
                            left.source_rank
                            or left.source_index
                            or 0
                        ),
                        right_source_rank=(
                            right.source_rank
                            or right.source_index
                            or 0
                        ),
                        left_title=left.title,
                        right_title=right.title,
                        semantic_similarity=similarity,
                        contradiction_score=contradiction,
                        entailment_score=entailment,
                        neutral_score=neutral,
                        relation=relation,
                    )
                )

        return RetrievedVerificationReport(
            checks=tuple(checks)
        )

    def _predict(
        self,
        left: str,
        right: str,
    ) -> list[float]:

        result = self._nli_model.predict(
            [(left, right)],
            apply_softmax=True,
        )

        return [
            float(value)
            for value in result[0]
        ]

    def _clean_evidence(
        self,
        text: str,
        query: str,
    ) -> str:

        # Remove fenced code blocks.
        text = re.sub(
            r"```.*?```",
            "",
            text,
            flags=re.DOTALL,
        )

        lines = []

        for line in text.splitlines():

            stripped = line.strip()

            if not stripped:
                continue

            lower = stripped.lower()

            noise_prefixes = (
                "ggml_",
                "llama_params_fit:",
                "llama_params_fit_impl:",
                "build:",
                "warning:",
                "server is listening",
                "operator ():",
            )

            if lower.startswith(
                noise_prefixes
            ):
                continue

            if stripped.startswith(">"):
                continue

            if stripped.count("--") >= 3:
                continue

            if stripped.count("\\") >= 6:
                continue

            lines.append(stripped)

        text = " ".join(lines)

        text = re.sub(
            r"\s+",
            " ",
            text,
        ).strip()

        sentences = re.split(
            r"(?<=[.!?])\s+",
            text,
        )

        query_terms = self._terms(
            query
        )

        scored = []

        for sentence in sentences:

            sentence = sentence.strip()

            if len(sentence) < 35:
                continue

            if len(sentence) > 500:
                continue

            terms = self._terms(
                sentence
            )

            overlap = len(
                terms & query_terms
            )

            score = float(
                overlap
            )

            technical_terms = (
                "memory",
                "gpu",
                "vram",
                "cuda",
                "model",
                "context",
                "layer",
                "fit",
                "offload",
                "device",
            )

            lower = sentence.lower()

            for term in technical_terms:
                if (
                    term in query_terms
                    and term in lower
                ):
                    score += 0.25

            scored.append(
                (
                    score,
                    sentence,
                )
            )

        scored.sort(
            key=lambda item: item[0],
            reverse=True,
        )

        selected = [
            sentence
            for _, sentence in scored[:4]
        ]

        if not selected:
            return text[:1200]

        return " ".join(
            selected
        )

    def _terms(
        self,
        text: str,
    ) -> set[str]:

        words = re.findall(
            r"[A-Za-z0-9_.-]{3,}",
            text.lower(),
        )

        stopwords = {
            "the",
            "and",
            "for",
            "that",
            "with",
            "this",
            "from",
            "into",
            "about",
            "using",
            "what",
            "how",
            "does",
            "are",
            "was",
            "were",
            "which",
            "when",
            "where",
            "than",
            "then",
            "have",
            "has",
            "will",
            "can",
            "only",
            "also",
            "their",
            "they",
            "them",
            "your",
            "you",
        }

        return {
            word
            for word in words
            if word not in stopwords
        }
```

---

## `core/research/storm_planner.py`

```python
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path


DEFAULT_MODEL = "openai/baxx-local-qwen2.5-7b"
DEFAULT_API_BASE = "http://127.0.0.1:8080/v1"


@dataclass(frozen=True)
class DeepResearchPlan:
    topic: str
    personas: tuple[str, ...]
    questions: tuple[str, ...]


class StormResearchPlanner:
    """
    Lightweight Baxx-side proxy for the isolated STORM worker.

    knowledge-storm remains installed only in .venv-storm.
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_base: str = DEFAULT_API_BASE,
        max_tokens: int = 256,
        max_personas: int = 3,
        python_executable: str | None = None,
    ):
        self.model = model
        self.api_base = api_base
        self.max_tokens = max_tokens
        self.max_personas = max_personas

        repo_root = Path(
            __file__
        ).resolve().parents[2]

        self.python_executable = (
            python_executable
            or str(
                repo_root
                / ".venv-storm"
                / "bin"
                / "python"
            )
        )

        self.worker = (
            repo_root
            / "services"
            / "storm_planner_worker.py"
        )

    def plan(
        self,
        topic: str,
        max_personas: int | None = None,
    ) -> DeepResearchPlan:

        topic = topic.strip()

        if not topic:
            raise ValueError(
                "Deep research topic cannot be empty."
            )

        persona_count = (
            max_personas
            if max_personas is not None
            else self.max_personas
        )

        persona_count = max(
            1,
            min(persona_count, 8),
        )

        payload = {
            "topic": topic,
            "model": self.model,
            "api_base": self.api_base,
            "max_tokens": self.max_tokens,
            "max_personas": persona_count,
        }

        completed = subprocess.run(
            [
                self.python_executable,
                str(self.worker),
            ],
            input=json.dumps(
                payload
            ),
            text=True,
            capture_output=True,
            check=False,
            cwd=str(
                self.worker.parent.parent
            ),
        )

        if completed.returncode != 0:
            stderr = (
                completed.stderr.strip()
            )

            raise RuntimeError(
                "STORM worker failed"
                + (
                    f": {stderr}"
                    if stderr
                    else "."
                )
            )

        # STORM/LiteLLM may emit logging text.
        # Find the JSON response among stdout lines.
        result = None

        for line in reversed(
            completed.stdout.splitlines()
        ):
            line = line.strip()

            if not line:
                continue

            try:
                candidate = json.loads(
                    line
                )
            except json.JSONDecodeError:
                continue

            if isinstance(candidate, dict):
                result = candidate
                break

        if result is None:
            raise RuntimeError(
                "STORM worker returned no valid JSON."
            )

        if not result.get("ok"):
            raise RuntimeError(
                result.get(
                    "error",
                    "Unknown STORM worker error.",
                )
            )

        return DeepResearchPlan(
            topic=result["topic"],
            personas=tuple(
                result.get(
                    "personas",
                    [],
                )
            ),
            questions=tuple(
                result.get(
                    "questions",
                    [],
                )
            ),
        )
```

---

## `core/research/synthesizer.py`

```python
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from urllib.request import Request, urlopen

from .hybrid_client import RetrievedEvidence
from .retrieved_verifier import (
    RetrievedVerificationReport,
)
from core.telemetry import telemetry


DEFAULT_ENDPOINT = (
    "http://127.0.0.1:8080/v1/chat/completions"
)

DEFAULT_MODEL = (
    "baxx-local-qwen2.5-7b"
)


@dataclass(frozen=True)
class ResearchAnswer:

    answer: str

    evidence: tuple[
        RetrievedEvidence,
        ...
    ]

    verification: RetrievedVerificationReport


class ResearchSynthesizer:

    def __init__(
        self,
        endpoint: str | None = None,
        model: str | None = None,
        timeout: float = 180.0,
    ):

        self.endpoint = (
            endpoint
            or os.getenv(
                "BAXX_LLM_ENDPOINT",
                DEFAULT_ENDPOINT,
            )
        )

        self.model = (
            model
            or os.getenv(
                "BAXX_LLM_MODEL",
                DEFAULT_MODEL,
            )
        )

        self.timeout = timeout

    def synthesize(
        self,
        query: str,
        evidence: list[RetrievedEvidence],
        verification: RetrievedVerificationReport,
    ) -> ResearchAnswer:

        prompt = self._build_prompt(
            query,
            evidence,
            verification,
        )

        answer = self._call_llm(
            prompt
        )

        answer = self._normalize_answer(
            answer
        )

        # Qwen may occasionally ignore the citation-format instruction.
        # Repair citations deterministically without making another LLM call.
        answer = self._repair_citations(
            answer,
            evidence,
        )

        answer = self._append_sources_section(
            answer,
            evidence,
        )

        self._validate_answer(
            answer,
            evidence,
        )

        return ResearchAnswer(
            answer=answer,
            evidence=tuple(
                evidence
            ),
            verification=verification,
        )

    def _build_prompt(
        self,
        query: str,
        evidence: list[RetrievedEvidence],
        verification: RetrievedVerificationReport,
    ) -> str:

        source_blocks = []

        for item in evidence:

            source_id = (
                item.source_rank
                or item.source_index
                or item.rank
            )

            content = self._clean_evidence(
                item.content
            )

            # Keep the synthesis prompt compact.
            if len(content) > 900:
                content = (
                    content[:900]
                    + "\n[Evidence truncated]"
                )

            source_blocks.append(
                f"""
[S{source_id}]
Title: {item.title}
URL: {item.url}
Evidence level: {item.evidence_level}
Retrieval score: {item.retrieval_score}

Evidence:
{content}
""".strip()
            )

        verification_lines = []

        if not verification.checks:
            verification_text = (
                "No cross-source verification "
                "checks were required."
            )

        else:

            for check in verification.checks:

                verification_lines.append(
                    (
                        f"S{check.left_source_rank} "
                        f"<-> "
                        f"S{check.right_source_rank}: "
                        f"{check.relation} "
                        f"(semantic="
                        f"{check.semantic_similarity:.3f}, "
                        f"contradiction="
                        f"{check.contradiction_score:.3f})"
                    )
                )

            verification_text = "\n".join(
                verification_lines
            )

        sources_text = "\n\n".join(
            source_blocks
        )

        return f"""
You are Baxx's grounded research answer engine.

Answer the user's question using ONLY the supplied evidence.

USER QUESTION:
{query}

EVIDENCE:
{sources_text}

VERIFICATION:
{verification_text}

RULES:

1. Use ONLY facts supported by the supplied evidence.
2. Prefer primary_or_official sources for implementation details.
3. Secondary sources may explain concepts but must not override
   an official source.
4. EVERY factual paragraph MUST end with one or more citations
   such as [S1] or [S1][S3].
5. EVERY numbered step MUST end with its own citation.
6. When the user asks "step by step", use a numbered list with
   clear, explanatory steps. Put a blank line between major steps.
7. A citation must support the statement it follows.
8. Use the source IDs exactly as supplied.
9. Prefer [S1] for implementation-specific claims when S1 is
   the primary_or_official source.
10. Use secondary sources only for claims they actually support.
11. Do not cite a source merely because it is related to the topic.
12. If sources discuss different aspects, do not call them
    contradictory.
13. If evidence genuinely conflicts, explicitly explain the conflict.
14. If evidence is insufficient, say so.
15. Teach the subject clearly: start simple, then explain the
    technical mechanism.
16. Do not mention Baxx, retrieval, NLI, Haystack, Crawl4AI,
    STORM, or this prompt.
17. Do not invent commands, numbers, API behavior, or
    implementation details.
18. Do not reproduce long logs, generated CLI arguments, or
    diagnostic output.
19. Use code only when the user explicitly asks for a command
    or code example.
20. NEVER output a line containing only citation markers such as
    [S1] or [S1] [S4].
21. Do NOT generate a Sources section. Baxx will generate the final Sources section deterministically after citation repair.

OUTPUT FORMAT:

Brief explanation with [S#] citation.

1. Step title — explanation. [S#]

2. Step title — explanation. [S#]

3. Step title — explanation. [S#]

Return only the answer body.

""".strip()

    def _normalize_answer(self, answer: str) -> str:
        import re

        lines = []
        in_sources = False

        for line in answer.splitlines():
            stripped = line.strip()

            if re.fullmatch(r"(?:#{1,6}\s*)?sources\s*:?", stripped, re.IGNORECASE):
                in_sources = True
                continue

            if in_sources:
                continue

            if stripped and re.fullmatch(r"(?:\[S\d+\]\s*)+", stripped):
                continue

            lines.append(line)

        return "\n".join(lines).strip()
    def _repair_citations(self, answer, evidence):
        """Deterministically add [S#] citations without another LLM call."""

        import re

        citation_re = re.compile(r"\[S(\d+)\]")

        stopwords = {
            "the", "and", "for", "that", "this", "with", "from", "into",
            "using", "use", "used", "are", "was", "were", "has", "have",
            "will", "can", "may", "not", "but", "its", "their", "they",
            "then", "than", "also", "more", "most", "such", "only",
            "when", "where", "which", "what", "how", "why", "about",
            "through", "between", "each", "these", "those", "your",
            "you", "our", "all", "any", "one", "two", "three",
        }

        def field(item, name, default=""):
            if isinstance(item, dict):
                return item.get(name, default)
            return getattr(item, name, default)

        def tokens(text):
            words = re.findall(
                r"[A-Za-z0-9_./-]{3,}",
                str(text).lower(),
            )
            return {
                word
                for word in words
                if word not in stopwords
                and not word.isdigit()
            }

        sources = []

        for index, item in enumerate(evidence, 1):
            source_id = (
                field(item, "source_rank", None)
                or field(item, "source_index", None)
                or field(item, "rank", None)
                or index
            )

            content = self._clean_evidence(
                field(item, "content", "")
            )

            title = field(item, "title", "")
            url = field(item, "url", "")

            source_text = (
                f"{title} {url} {content}"
            )

            sources.append(
                {
                    "id": int(source_id),
                    "title": str(title),
                    "url": str(url),
                    "tokens": tokens(source_text),
                }
            )

        if not sources:
            return answer

        repaired = []

        # Split actual paragraphs while preserving blank-line separators.
        paragraphs = re.split(
            r"(\n\s*\n)",
            answer,
        )

        for block in paragraphs:
            stripped = block.strip()

            if not stripped:
                repaired.append(block)
                continue

            # Already cited.
            if citation_re.search(stripped):
                repaired.append(block)
                continue

            # Markdown heading.
            if re.match(
                r"^#{1,6}\s+",
                stripped,
            ):
                repaired.append(block)
                continue

            # Sources/references heading.
            if re.match(
                r"^(sources|references)\s*:?\s*$",
                stripped,
                re.IGNORECASE,
            ):
                repaired.append(block)
                continue

            paragraph_tokens = tokens(stripped)

            if not paragraph_tokens:
                repaired.append(block)
                continue

            scored = []

            for source in sources:
                overlap = (
                    paragraph_tokens
                    & source["tokens"]
                )

                if not overlap:
                    score = 0.0
                else:
                    precision = (
                        len(overlap)
                        / max(len(paragraph_tokens), 1)
                    )

                    density = min(
                        len(overlap) / 12.0,
                        1.0,
                    )

                    score = (
                        0.75 * precision
                        + 0.25 * density
                    )

                scored.append(
                    (
                        score,
                        source["id"],
                    )
                )

            scored.sort(
                key=lambda item: (
                    item[0],
                    -item[1],
                ),
                reverse=True,
            )

            best_score, best_id = scored[0]

            chosen = [best_id]

            # Add a second citation only when there is meaningful
            # independent lexical support.
            if len(scored) > 1:
                second_score, second_id = scored[1]

                if (
                    second_score >= 0.10
                    and second_score >= best_score * 0.65
                    and second_id != best_id
                ):
                    chosen.append(second_id)

            citation = "".join(
                f"[S{source_id}]"
                for source_id in sorted(chosen)
            )

            repaired.append(
                block.rstrip()
                + " "
                + citation
            )

        repaired_answer = "".join(
            repaired
        ).strip()

        return repaired_answer

    def _append_sources_section(
        self,
        answer: str,
        evidence: list[RetrievedEvidence],
    ) -> str:
        import re

        cited_ids = {
            int(source_id)
            for source_id in re.findall(
                r"\[S(\d+)\]",
                answer,
            )
        }

        source_map = {}

        for index, item in enumerate(evidence, start=1):
            source_id = (
                getattr(item, "source_rank", None)
                or getattr(item, "source_index", None)
                or getattr(item, "rank", None)
                or index
            )
            url = str(getattr(item, "url", "")).strip()
            source_map[int(source_id)] = url

        output = [
            answer.strip(),
            "",
            "### Sources",
        ]

        for source_id in sorted(cited_ids):
            url = source_map.get(source_id)
            if url:
                output.append(f"- [S{source_id}] {url}")

        return "\n".join(output)
    def _validate_answer(
        self,
        answer: str,
        evidence: list[RetrievedEvidence],
    ) -> None:

        import re

        available_ids = {
            (
                item.source_rank
                or item.source_index
                or item.rank
            )
            for item in evidence
        }

        citations = {
            int(value)
            for value in re.findall(
                r"\[S(\d+)\]",
                answer,
            )
        }

        if not citations:
            raise RuntimeError(
                "Research answer contains no "
                "[S#] citations. Refusing to return "
                "an ungrounded answer."
            )

        invalid = citations - available_ids

        if invalid:
            raise RuntimeError(
                "Research answer referenced "
                f"invalid sources: {sorted(invalid)}"
            )

    def _clean_evidence(
        self,
        text: str,
    ) -> str:

        import re

        # Remove fenced code blocks.
        text = re.sub(
            r"```.*?```",
            "",
            text,
            flags=re.DOTALL,
        )

        lines = []

        for line in text.splitlines():

            line = line.strip()

            if not line:
                continue

            lower = line.lower()

            # Runtime diagnostics.
            if lower.startswith(
                (
                    "ggml_",
                    "llama_params_fit:",
                    "llama_params_fit_impl:",
                    "build:",
                    "warning:",
                    "server is listening",
                    "loading weights:",
                    "srv ",
                )
            ):
                continue

            # Shell commands / generated CLI dumps.
            if line.startswith(">"):
                continue

            if line.count("--") >= 3:
                continue

            if line.count("\\") >= 6:
                continue

            # Extremely long generated lines.
            if len(line) > 900:
                continue

            lines.append(line)

        cleaned = " ".join(lines)

        cleaned = re.sub(
            r"\s+",
            " ",
            cleaned,
        ).strip()

        return cleaned


    def _call_llm(
        self,
        prompt: str,
    ) -> str:

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a precise, "
                        "source-grounded technical "
                        "teacher."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0.2,
            "max_tokens": 1400,
        }

        body = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")

        request = Request(
            self.endpoint,
            data=body,
            headers={
                "Content-Type":
                    "application/json",
            },
            method="POST",
        )

        started = time.perf_counter()

        current_telemetry = telemetry.get_current()

        if current_telemetry is not None:
            current_telemetry.llm_calls += 1

        with urlopen(
            request,
            timeout=self.timeout,
        ) as response:

            result = json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

        elapsed_ms = (
            time.perf_counter() - started
        ) * 1000

        if current_telemetry is not None:
            usage = result.get("usage") or {}

            current_telemetry.prompt_tokens += int(
                usage.get("prompt_tokens", 0) or 0
            )

            current_telemetry.generated_tokens += int(
                usage.get("completion_tokens", 0) or 0
            )

            if (
                usage.get("prompt_tokens")
                or usage.get("completion_tokens")
            ):
                current_telemetry.generation_time_ms += (
                    elapsed_ms
                )

        choices = result.get(
            "choices",
            [],
        )

        if not choices:
            raise RuntimeError(
                "Local LLM returned no choices"
            )

        message = choices[0].get(
            "message",
            {},
        )

        content = message.get(
            "content"
        )

        if not content:
            raise RuntimeError(
                "Local LLM returned empty content"
            )

        return str(content).strip()
```

---

## `core/research/types.py`

```python
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str
    source: str = "web"
    fetched_at: str = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        ).isoformat()
    )
    relevance_score: float = 0.0
    evidence_level: str = "unknown"


@dataclass(frozen=True)
class ResearchBundle:
    query: str
    results: tuple[SearchResult, ...]
    from_cache: bool = False

    @property
    def empty(self) -> bool:
        return not self.results

    def context(self) -> str:
        if not self.results:
            return ""

        lines = [
            "WEB RESEARCH EVIDENCE",
            f"Query: {self.query}",
            "",
        ]

        for index, result in enumerate(
            self.results,
            1,
        ):
            lines.extend(
                [
                    f"[{index}] {result.title}",
                    f"URL: {result.url}",
                    f"Evidence level: {result.evidence_level}",
                    (
                        "Relevance score: "
                        f"{result.relevance_score:.2f}"
                    ),
                    f"Snippet: {result.snippet}",
                    "",
                ]
            )

        return "\n".join(lines)
```

---

## `core/research/verifier.py`

```python
from __future__ import annotations

import re
from dataclasses import dataclass

from sentence_transformers import CrossEncoder, SentenceTransformer

from core.compute import (
    ComputeManager,
    ComputeRequest,
    TaskKind,
)

from .grounding import GroundedResearch


@dataclass(frozen=True)
class ClaimCheck:
    left_source: int
    right_source: int
    left_passage: int
    right_passage: int

    semantic_similarity: float

    contradiction_score: float
    entailment_score: float
    neutral_score: float

    relation: str


@dataclass(frozen=True)
class VerificationReport:
    checks: tuple[ClaimCheck, ...]
    candidate_pairs: int = 0
    skipped_pairs: int = 0

    @property
    def contradictions(self) -> tuple[ClaimCheck, ...]:
        return tuple(
            check
            for check in self.checks
            if check.relation == "contradiction"
        )

    @property
    def has_contradictions(self) -> bool:
        return bool(self.contradictions)


class EvidenceVerifier:
    """
    Claim-aware evidence verifier.

    NLI is only applied when passages first pass a
    semantic/technical relevance gate.

    This avoids treating unrelated technical passages
    as contradictions.
    """

    NLI_MODEL = (
        "cross-encoder/"
        "nli-MiniLM2-L6-H768"
    )

    EMBEDDING_MODEL = (
        "sentence-transformers/"
        "all-MiniLM-L6-v2"
    )

    CONTRADICTION_THRESHOLD = 0.75
    SEMANTIC_THRESHOLD = 0.52
    STRONG_SEMANTIC_THRESHOLD = 0.72

    def __init__(
        self,
        contradiction_threshold: float = CONTRADICTION_THRESHOLD,
        semantic_threshold: float = SEMANTIC_THRESHOLD,
        strong_semantic_threshold: float = STRONG_SEMANTIC_THRESHOLD,
    ):
        self.contradiction_threshold = (
            contradiction_threshold
        )
        self.semantic_threshold = (
            semantic_threshold
        )
        self.strong_semantic_threshold = (
            strong_semantic_threshold
        )

        self.compute = ComputeManager()

        self._nli_model = None
        self._embedding_model = None

        self._nli_device = None
        self._embedding_device = None

    def verify(
        self,
        research: GroundedResearch,
    ) -> VerificationReport:

        # ---------------------------------------------------------
        # Build passage list
        # ---------------------------------------------------------

        passages = []

        for source_index, source in enumerate(
            research.sources,
            start=1,
        ):
            for passage_index, passage in enumerate(
                source.passages,
                start=1,
            ):
                passages.append(
                    {
                        "source": source_index,
                        "passage": passage_index,
                        "text": passage.text,
                    }
                )

        if len(passages) < 2:
            return VerificationReport(
                checks=(),
                candidate_pairs=0,
                skipped_pairs=0,
            )

        # ---------------------------------------------------------
        # Generate cross-source pairs only
        # ---------------------------------------------------------

        raw_pairs = []

        for left_index in range(len(passages)):
            left = passages[left_index]

            for right_index in range(
                left_index + 1,
                len(passages),
            ):
                right = passages[right_index]

                if left["source"] == right["source"]:
                    continue

                raw_pairs.append(
                    (left, right)
                )

        # ---------------------------------------------------------
        # Semantic prefilter
        # ---------------------------------------------------------

        semantic_scores = self._semantic_scores(
            [
                (pair[0]["text"], pair[1]["text"])
                for pair in raw_pairs
            ]
        )

        candidate_pairs = []
        skipped_pairs = 0

        for pair, similarity in zip(
            raw_pairs,
            semantic_scores,
        ):
            left, right = pair

            anchors = self._shared_technical_anchors(
                left["text"],
                right["text"],
            )

            relevant = (
                similarity
                >= self.strong_semantic_threshold
            ) or (
                similarity
                >= self.semantic_threshold
                and bool(anchors)
            )

            if not relevant:
                skipped_pairs += 1
                continue

            candidate_pairs.append(
                (
                    left,
                    right,
                    similarity,
                )
            )

        if not candidate_pairs:
            return VerificationReport(
                checks=(),
                candidate_pairs=0,
                skipped_pairs=skipped_pairs,
            )

        # ---------------------------------------------------------
        # NLI
        # ---------------------------------------------------------

        nli_model = self._get_nli_model()

        checks = []

        for left, right, similarity in candidate_pairs:

            forward = self._predict(
                nli_model,
                left["text"],
                right["text"],
            )

            reverse = self._predict(
                nli_model,
                right["text"],
                left["text"],
            )

            contradiction_score = min(
                forward[0],
                reverse[0],
            )

            entailment_score = max(
                forward[1],
                reverse[1],
            )

            neutral_score = (
                forward[2] +
                reverse[2]
            ) / 2.0

            # -----------------------------------------------------
            # Strong contradiction rule
            #
            # Contradiction must survive BOTH NLI directions.
            # -----------------------------------------------------

            if (
                contradiction_score
                >= self.contradiction_threshold
                and contradiction_score
                > entailment_score
                and contradiction_score
                > neutral_score
            ):
                relation = "contradiction"

            elif entailment_score >= 0.75:
                relation = "entailment"

            else:
                relation = "neutral"

            checks.append(
                ClaimCheck(
                    left_source=left["source"],
                    right_source=right["source"],
                    left_passage=left["passage"],
                    right_passage=right["passage"],
                    semantic_similarity=similarity,
                    contradiction_score=contradiction_score,
                    entailment_score=entailment_score,
                    neutral_score=neutral_score,
                    relation=relation,
                )
            )

        return VerificationReport(
            checks=tuple(checks),
            candidate_pairs=len(
                candidate_pairs
            ),
            skipped_pairs=skipped_pairs,
        )

    # =============================================================
    # Semantic model
    # =============================================================

    def _semantic_scores(
        self,
        pairs: list[tuple[str, str]],
    ) -> list[float]:

        if not pairs:
            return []

        model = self._get_embedding_model()

        texts = []

        for left, right in pairs:
            texts.append(left)
            texts.append(right)

        embeddings = model.encode(
            texts,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

        scores = []

        for index in range(0, len(embeddings), 2):
            left_embedding = embeddings[index]
            right_embedding = embeddings[index + 1]

            similarity = float(
                left_embedding @ right_embedding
            )

            scores.append(similarity)

        return scores

    def _get_embedding_model(self):
        if self._embedding_model is not None:
            return self._embedding_model

        plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.ML,
                preferred_accelerator="auto",
            )
        )

        self._embedding_device = (
            "cuda"
            if plan.accelerator.value == "cuda"
            else "cpu"
        )

        print(
            "Verifier embedding device:",
            self._embedding_device,
        )

        self._embedding_model = (
            SentenceTransformer(
                self.EMBEDDING_MODEL,
                device=self._embedding_device,
            )
        )

        return self._embedding_model

    # =============================================================
    # NLI model
    # =============================================================

    def _get_nli_model(self):

        if self._nli_model is not None:
            return self._nli_model

        plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.ML,
                preferred_accelerator="auto",
            )
        )

        self._nli_device = (
            "cuda"
            if plan.accelerator.value == "cuda"
            else "cpu"
        )

        print(
            "Verifier NLI device:",
            self._nli_device,
        )

        self._nli_model = CrossEncoder(
            self.NLI_MODEL,
            device=self._nli_device,
        )

        return self._nli_model

    # =============================================================
    # NLI prediction
    # =============================================================

    def _predict(
        self,
        model,
        left: str,
        right: str,
    ) -> list[float]:

        prediction = model.predict(
            [(left, right)],
            apply_softmax=True,
        )

        values = [
            float(value)
            for value in prediction[0]
        ]

        if len(values) != 3:
            raise RuntimeError(
                "Unexpected NLI output size: "
                f"{len(values)}"
            )

        return values

    # =============================================================
    # Technical anchor extraction
    # =============================================================

    def _technical_anchors(
        self,
        text: str,
    ) -> set[str]:

        anchors: set[str] = set()

        # CLI flags
        anchors.update(
            re.findall(
                r"--[a-zA-Z0-9_-]+",
                text,
            )
        )

        # Identifiers / API names
        anchors.update(
            re.findall(
                r"\b[a-zA-Z_][a-zA-Z0-9_]{4,}\b",
                text,
            )
        )

        # File paths / source files
        anchors.update(
            re.findall(
                r"\b[a-zA-Z0-9_.-]+\.(?:cpp|h|c|py|yaml|json)\b",
                text,
            )
        )

        stopwords = {
            "about",
            "after",
            "again",
            "available",
            "because",
            "between",
            "could",
            "device",
            "during",
            "first",
            "from",
            "given",
            "using",
            "which",
            "while",
            "would",
            "their",
            "there",
            "these",
            "those",
            "where",
            "model",
            "models",
            "memory",
            "system",
            "source",
            "example",
            "total",
            "value",
            "used",
            "uses",
            "with",
        }

        normalized = set()

        for token in anchors:
            token = token.lower()

            if token in stopwords:
                continue

            if len(token) < 5:
                continue

            normalized.add(token)

        return normalized

    def _shared_technical_anchors(
        self,
        left: str,
        right: str,
    ) -> set[str]:

        return (
            self._technical_anchors(left)
            &
            self._technical_anchors(right)
        )
```

---

## `core/research/web.py`

```python
from __future__ import annotations

import logging

from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from .types import SearchResult


logger = logging.getLogger(__name__)


class WebSearchProvider:
    """
    Thin abstraction around DDGS.

    Baxx does not depend on DDGS directly anywhere else.
    This lets us replace it later with SearXNG or another provider.
    """

    # Ordered fallback list.
    #
    # Google is deliberately not first because it timed out in the previous
    # run. Each backend is queried independently so one failure cannot discard
    # results from another backend.
    BACKENDS = (
        "bing",
        "brave",
        "duckduckgo",
        "mojeek",
        "startpage",
        "yahoo",
        "google",
    )

    def __init__(self) -> None:
        self.timeout = 10

    def _search_backend(
        self,
        backend: str,
        query: str,
        max_results: int,
    ) -> list[dict]:
        client = DDGS(timeout=self.timeout)

        return client.text(
            query,
            max_results=max_results,
            backend=backend,
        )

    def _search_with_fallback(
        self,
        query: str,
        max_results: int,
    ) -> list[dict]:
        last_error: Exception | None = None

        for backend in self.BACKENDS:
            try:
                logger.info(
                    "DDGS search: backend=%s query=%r",
                    backend,
                    query,
                )

                raw_results = self._search_backend(
                    backend,
                    query,
                    max_results,
                )

                if raw_results:
                    logger.info(
                        "DDGS search succeeded: backend=%s results=%d",
                        backend,
                        len(raw_results),
                    )
                    return raw_results

                logger.warning(
                    "DDGS backend returned no results: %s",
                    backend,
                )

            except TimeoutException as exc:
                last_error = exc
                logger.warning(
                    "DDGS backend timed out: %s: %s",
                    backend,
                    exc,
                )

            except DDGSException as exc:
                last_error = exc
                logger.warning(
                    "DDGS backend failed: %s: %s",
                    backend,
                    exc,
                )

            except Exception as exc:
                # Protect Baxx from provider-specific exceptions changing in
                # future DDGS versions.
                last_error = exc
                logger.warning(
                    "Unexpected DDGS backend error: %s: %s",
                    backend,
                    exc,
                )

        if last_error is not None:
            raise last_error

        return []

    def search(
        self,
        query: str,
        max_results: int = 5,
    ) -> list[SearchResult]:

        query = query.strip()

        if not query:
            return []

        raw_results = self._search_with_fallback(
            query,
            max_results,
        )

        results: list[SearchResult] = []

        for item in raw_results:
            title = str(
                item.get("title") or ""
            ).strip()

            url = str(
                item.get("href") or ""
            ).strip()

            snippet = str(
                item.get("body") or ""
            ).strip()

            if not title or not url:
                continue

            results.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=snippet,
                    source="ddgs",
                )
            )

        return results
```

---

## `core/resources/__init__.py`

```python

```

---

## `core/resources/adapters.py`

```python
from __future__ import annotations

import os
import signal
import subprocess
import time
from abc import ABC, abstractmethod


class ResourceAdapter(ABC):
    @abstractmethod
    def start(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def stop(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def is_ready(self) -> bool:
        raise NotImplementedError


class InMemoryAdapter(ResourceAdapter):
    def __init__(self) -> None:
        self.running = False

    def start(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False

    def is_ready(self) -> bool:
        return self.running


class ProcessAdapter(ResourceAdapter):
    def __init__(
        self,
        command: list[str],
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        health_command: list[str] | None = None,
        startup_timeout: float = 30.0,
        stop_timeout: float = 5.0,
    ) -> None:
        self.command = command
        self.cwd = cwd
        self.env = env
        self.health_command = health_command
        self.startup_timeout = startup_timeout
        self.stop_timeout = stop_timeout
        self.process: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        if self.process is not None:
            if self.process.poll() is None:
                return

        self.process = subprocess.Popen(
            self.command,
            cwd=self.cwd,
            env=self.env,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        deadline = time.monotonic() + self.startup_timeout

        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(
                    "Resource process exited during startup."
                )

            if self.health_command is None:
                return

            health = subprocess.run(
                self.health_command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

            if health.returncode == 0:
                return

            time.sleep(0.25)

        raise TimeoutError(
            "Resource did not become ready before timeout."
        )

    def stop(self) -> None:
        if self.process is None:
            return

        if self.process.poll() is not None:
            self.process = None
            return

        try:
            os.killpg(
                self.process.pid,
                signal.SIGTERM,
            )
        except ProcessLookupError:
            self.process = None
            return

        try:
            self.process.wait(
                timeout=self.stop_timeout
            )
        except subprocess.TimeoutExpired:
            try:
                os.killpg(
                    self.process.pid,
                    signal.SIGKILL,
                )
            except ProcessLookupError:
                pass

            self.process.wait()

        self.process = None

    def is_ready(self) -> bool:
        if self.process is None:
            return False

        if self.process.poll() is not None:
            self.process = None
            return False

        if self.health_command is None:
            return True

        health = subprocess.run(
            self.health_command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

        return health.returncode == 0
```

---

## `core/resources/builtins.py`

```python
from __future__ import annotations

from pathlib import Path

from core.config import BASE_DIR
from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry

from .capabilities import CapabilityRegistry
from .llama import LlamaModelAdapter, LlamaRouterAdapter
from .manager import ResourceManager
from .models import ResourceSpec
from .registry import ResourceRegistry


def _ensure_builtin_tool(
    registry: IntegrationRegistry,
    name: str,
    description: str,
    capabilities: list[str],
) -> None:

    record = registry.get(name)

    if record is None:
        registry.discover(
            name=name,
            version="builtin",
            description=description,
        )
        registry.create_proposal(name)
        registry.approve(
            name,
            capabilities,
        )
        registry.mark_integrated(name)
        return

    if record.state == IntegrationState.DISABLED:
        raise RuntimeError(
            f"Built-in resource is disabled: {name}"
        )

    if record.state == IntegrationState.APPROVED:
        registry.mark_integrated(name)
        return

    if record.state != IntegrationState.INTEGRATED:
        registry.create_proposal(name)
        registry.approve(
            name,
            capabilities,
        )
        registry.mark_integrated(name)


def build_default_resource_manager(
    router_port: int = 18080,
) -> ResourceManager:

    root = BASE_DIR

    integration_registry = (
        IntegrationRegistry()
    )

    _ensure_builtin_tool(
        integration_registry,
        "baxx_qwen7b",
        "Built-in Qwen 2.5 7B local reasoning model.",
        [
            "large_model_synthesis",
            "complex_reasoning",
            "coding",
            "summarization",
        ],
    )

    capability_registry = CapabilityRegistry(
        integration_registry
    )

    capability_registry.register(
        capability="large_model_synthesis",
        tool_name="baxx_qwen7b",
        resource_name="qwen7b",
        priority=100,
    )

    capability_registry.register(
        capability="complex_reasoning",
        tool_name="baxx_qwen7b",
        resource_name="qwen7b",
        priority=100,
    )

    capability_registry.register(
        capability="coding",
        tool_name="baxx_qwen7b",
        resource_name="qwen7b",
        priority=100,
    )

    capability_registry.register(
        capability="summarization",
        tool_name="baxx_qwen7b",
        resource_name="qwen7b",
        priority=100,
    )

    resources = ResourceRegistry()

    manager = ResourceManager(
        registry=resources,
        capability_registry=capability_registry,
    )

    router = LlamaRouterAdapter(
        llama_bin=str(
            BASE_DIR.parent
            / "llama.cpp"
            / "build-popos-cuda"
            / "bin"
            / "llama-server"
        ),
        models_dir=str(
            root / "models"
        ),
        port=router_port,
        models_max=1,
        sleep_idle_seconds=180,
        log_path=str(
            root
            / "logs"
            / "llama-router.log"
        ),
    )

    qwen = LlamaModelAdapter(
        router=router,
        model_id="baxx-qwen2.5-7b",
    )

    manager.register_resource(
        ResourceSpec(
            name="llama_router",
            capabilities=frozenset({
                "model_hosting",
            }),
            idle_prompt_limit=3,
            idle_timeout_seconds=180,
            memory_estimate_mb=300,
        ),
        router,
    )

    manager.register_resource(
        ResourceSpec(
            name="qwen7b",
            capabilities=frozenset({
                "large_model_synthesis",
                "complex_reasoning",
                "coding",
                "summarization",
            }),
            idle_prompt_limit=3,
            idle_timeout_seconds=180,
            memory_estimate_mb=5000,
            dependencies=(
                "llama_router",
            ),
        ),
        qwen,
    )

    return manager
```

---

## `core/resources/capabilities.py`

```python
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry


@dataclass(frozen=True)
class CapabilityBinding:
    capability: str
    tool_name: str
    resource_name: str
    priority: int = 0


class CapabilityRegistry:
    def __init__(
        self,
        integration_registry: IntegrationRegistry | None = None,
        path: str | Path = "data/integrations/capabilities.json",
    ) -> None:
        self.integration_registry = (
            integration_registry
            or IntegrationRegistry()
        )

        self.path = Path(path)
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._bindings: list[CapabilityBinding] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return

        try:
            data = json.loads(
                self.path.read_text(
                    encoding="utf-8"
                )
            )
        except (
            OSError,
            json.JSONDecodeError,
        ):
            return

        self._bindings = [
            CapabilityBinding(
                capability=item["capability"],
                tool_name=item["tool_name"],
                resource_name=item["resource_name"],
                priority=int(
                    item.get("priority", 0)
                ),
            )
            for item in data
        ]

    def _save(self) -> None:
        temporary = self.path.with_suffix(
            ".tmp"
        )

        temporary.write_text(
            json.dumps(
                [
                    asdict(binding)
                    for binding in self._bindings
                ],
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        temporary.replace(self.path)

    def register(
        self,
        capability: str,
        tool_name: str,
        resource_name: str,
        priority: int = 0,
    ) -> CapabilityBinding:

        record = self.integration_registry.get(
            tool_name
        )

        if record is None:
            raise ValueError(
                f"Unknown tool: {tool_name}"
            )

        if record.state != IntegrationState.INTEGRATED:
            raise ValueError(
                f"Tool is not integrated: {tool_name}"
            )

        binding = CapabilityBinding(
            capability=capability,
            tool_name=tool_name,
            resource_name=resource_name,
            priority=priority,
        )

        if binding not in self._bindings:
            self._bindings.append(binding)
            self._save()

        return binding

    def providers(
        self,
        capability: str,
    ) -> tuple[CapabilityBinding, ...]:

        matches = []

        for binding in self._bindings:
            if binding.capability != capability:
                continue

            record = self.integration_registry.get(
                binding.tool_name
            )

            if record is None:
                continue

            if record.state != IntegrationState.INTEGRATED:
                continue

            matches.append(binding)

        return tuple(
            sorted(
                matches,
                key=lambda item: item.priority,
                reverse=True,
            )
        )

    def resolve(
        self,
        capabilities: set[str],
    ) -> list[CapabilityBinding]:

        selected: list[CapabilityBinding] = []

        for capability in sorted(capabilities):
            providers = self.providers(
                capability
            )

            if not providers:
                raise RuntimeError(
                    "No integrated provider for "
                    f"capability: {capability}"
                )

            selected.append(
                providers[0]
            )

        return selected

    def remove_tool_bindings(
        self,
        tool_name: str,
    ) -> tuple[CapabilityBinding, ...]:
        """
        Remove all capability bindings belonging to a tool.

        Returns the bindings that were removed.

        This method only modifies capability bindings. It does
        not change integration authorization or resource state.
        """

        removed = tuple(
            binding
            for binding in self._bindings
            if binding.tool_name == tool_name
        )

        if not removed:
            return ()

        self._bindings = [
            binding
            for binding in self._bindings
            if binding.tool_name != tool_name
        ]

        self._save()

        return removed

    def all(
        self,
    ) -> tuple[CapabilityBinding, ...]:
        return tuple(self._bindings)
```

---

## `core/resources/llama.py`

```python
from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path
from urllib.request import Request, urlopen

from core.config import BASE_DIR


class LlamaRouterAdapter:
    def __init__(
        self,
        llama_bin: str,
        models_dir: str,
        host: str = "127.0.0.1",
        port: int = 8080,
        threads: int = 6,
        context_size: int = 4096,
        models_max: int = 1,
        sleep_idle_seconds: int = 180,
        log_path: str = "logs/llama-router.log",
    ) -> None:
        self.llama_bin = llama_bin
        self.models_dir = models_dir
        self.host = host
        self.port = port
        self.threads = threads
        self.context_size = context_size
        self.models_max = models_max
        self.sleep_idle_seconds = sleep_idle_seconds
        self.log_path = Path(log_path)
        self.process: subprocess.Popen | None = None
        self.started_by_adapter = False

    @property
    def base_url(self) -> str:
        return (
            f"http://{self.host}:{self.port}"
        )

    def _health(self) -> bool:
        try:
            with urlopen(
                f"{self.base_url}/health",
                timeout=1.5,
            ) as response:
                return response.status == 200
        except Exception:
            return False

    def start(self) -> None:
        if self._health():
            return

        if self.process is not None:
            if self.process.poll() is None:
                raise RuntimeError(
                    "llama.cpp router process exists "
                    "but is not ready"
                )

        self.log_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        env = os.environ.copy()

        wsl_lib = "/usr/lib/wsl/lib"

        if Path(wsl_lib).exists():
            current = env.get(
                "LD_LIBRARY_PATH",
                "",
            )
            env["LD_LIBRARY_PATH"] = (
                f"{wsl_lib}:{current}"
                if current
                else wsl_lib
            )

        command = [
            self.llama_bin,
            "--models-dir",
            self.models_dir,
            "--models-max",
            str(self.models_max),
            "--no-models-autoload",
            "--sleep-idle-seconds",
            str(self.sleep_idle_seconds),
            "-t",
            str(self.threads),
            "-c",
            str(self.context_size),
            "--fit",
            "on",
            "--gpu-layers",
            "auto",
            "--flash-attn",
            "on",
            "--host",
            self.host,
            "--port",
            str(self.port),
        ]

        log = self.log_path.open(
            "ab"
        )

        self.process = subprocess.Popen(
            command,
            cwd=str(BASE_DIR),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

        self.started_by_adapter = True

        deadline = (
            time.monotonic()
            + 30.0
        )

        while time.monotonic() < deadline:
            if self._health():
                return

            if self.process.poll() is not None:
                raise RuntimeError(
                    "llama.cpp router exited during startup. "
                    f"See {self.log_path}"
                )

            time.sleep(0.25)

        raise TimeoutError(
            "llama.cpp router did not become ready. "
            f"See {self.log_path}"
        )

    def stop(self) -> None:
        if not self.started_by_adapter:
            return

        if self.process is None:
            return

        pid = self.process.pid

        if self.process.poll() is not None:
            self.process = None
            return

        try:
            os.killpg(
                pid,
                signal.SIGTERM,
            )
            self.process.wait(
                timeout=10
            )
        except (
            ProcessLookupError,
            subprocess.TimeoutExpired,
        ):
            try:
                os.killpg(
                    pid,
                    signal.SIGKILL,
                )
            except ProcessLookupError:
                pass

            try:
                self.process.wait(
                    timeout=5
                )
            except subprocess.TimeoutExpired:
                pass

        self.process = None

    def is_ready(self) -> bool:
        return self._health()


class LlamaModelAdapter:
    def __init__(
        self,
        router: LlamaRouterAdapter,
        model_id: str,
    ) -> None:
        self.router = router
        self.model_id = model_id

    def _request(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
    ) -> dict:

        body = None
        headers = {}

        if payload is not None:
            body = json.dumps(
                payload
            ).encode("utf-8")
            headers["Content-Type"] = (
                "application/json"
            )

        request = Request(
            self.router.base_url + path,
            data=body,
            headers=headers,
            method=method,
        )

        with urlopen(
            request,
            timeout=10,
        ) as response:
            return json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

    def _status(self) -> str:
        result = self._request(
            "GET",
            "/models",
        )

        for item in result.get(
            "data",
            [],
        ):
            if str(
                item.get("id")
            ) != self.model_id:
                continue

            status = item.get(
                "status"
            ) or {}

            return str(
                status.get(
                    "value",
                    "unloaded",
                )
            )

        raise RuntimeError(
            "Model was not found by llama.cpp router: "
            f"{self.model_id}"
        )

    def start(self) -> None:
        self.router.start()

        status = self._status()

        if status in {
            "loaded",
            "sleeping",
        }:
            return

        if status != "loading":
            self._request(
                "POST",
                "/models/load",
                {
                    "model": self.model_id,
                },
            )

        deadline = (
            time.monotonic()
            + 120.0
        )

        while time.monotonic() < deadline:

            status = self._status()

            if status in {
                "loaded",
                "sleeping",
            }:
                return

            time.sleep(0.5)

        raise TimeoutError(
            "Qwen model did not become ready "
            "through llama.cpp router."
        )

    def generate(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 256,
        temperature: float = 0.2,
    ) -> str:

        if not self.is_ready():
            raise RuntimeError(
                "Qwen resource is not loaded."
            )

        payload = {
            "model": self.model_id,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        body = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")

        request = Request(
            self.router.base_url
            + "/v1/chat/completions",
            data=body,
            headers={
                "Content-Type":
                    "application/json",
            },
            method="POST",
        )

        with urlopen(
            request,
            timeout=180,
        ) as response:

            result = json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

        choices = result.get(
            "choices",
            [],
        )

        if not choices:
            raise RuntimeError(
                "Qwen returned no choices."
            )

        message = choices[0].get(
            "message",
            {},
        )

        content = message.get(
            "content"
        )

        if not content:
            raise RuntimeError(
                "Qwen returned an empty response."
            )

        return str(content).strip()

    def stop(self) -> None:
        if not self.router.is_ready():
            return

        try:
            status = self._status()
        except Exception:
            return

        if status not in {
            "loaded",
            "loading",
            "sleeping",
        }:
            return

        try:
            self._request(
                "POST",
                "/models/unload",
                {
                    "model": self.model_id,
                },
            )
        except Exception:
            return

    def is_ready(self) -> bool:
        if not self.router.is_ready():
            return False

        try:
            return (
                self._status()
                in {
                    "loaded",
                    "sleeping",
                }
            )
        except Exception:
            return False
```

---

## `core/resources/manager.py`

```python
from __future__ import annotations

from time import monotonic

from .adapters import ResourceAdapter
from .capabilities import CapabilityRegistry
from .models import ResourceRuntime, ResourceState, ResourceSpec
from .registry import ResourceRegistry


class ResourceManager:
    def __init__(
        self,
        registry: ResourceRegistry,
        capability_registry: CapabilityRegistry | None = None,
    ) -> None:
        self.registry = registry
        self.capability_registry = (
            capability_registry
            or CapabilityRegistry()
        )
        self.adapters: dict[str, ResourceAdapter] = {}

        # Runtime ownership:
        # resource name -> package IDs currently using it.
        #
        # ResourceManager owns this runtime relationship.
        # ActivationManager owns package activation state.
        self._resource_users: dict[str, set[str]] = {}

        self.prompt_number = 0

    def register_resource(
        self,
        spec: ResourceSpec,
        adapter: ResourceAdapter,
    ) -> None:
        self.registry.register(spec)
        self.adapters[spec.name] = adapter

    def begin_prompt(self) -> int:
        self.prompt_number += 1

        for runtime in self.registry.all():
            if runtime.state == ResourceState.ACTIVE:
                runtime.state = ResourceState.IDLE

            if runtime.state in {
                ResourceState.READY,
                ResourceState.IDLE,
            }:
                runtime.idle_prompt_count += 1

        return self.prompt_number

    def _ensure_ready(
        self,
        name: str,
        stack: set[str] | None = None,
    ) -> ResourceRuntime:

        if stack is None:
            stack = set()

        if name in stack:
            cycle = " -> ".join(
                [*stack, name]
            )
            raise RuntimeError(
                "Resource dependency cycle detected: "
                f"{cycle}"
            )

        runtime = self.registry.get(name)

        adapter = self.adapters.get(name)

        if adapter is None:
            raise RuntimeError(
                "No adapter registered for resource: "
                f"{name}"
            )

        if runtime.state in {
            ResourceState.READY,
            ResourceState.ACTIVE,
            ResourceState.IDLE,
        }:
            if adapter.is_ready():
                runtime.mark_used(
                    self.prompt_number
                )
                return runtime

            runtime.state = ResourceState.OFF

        next_stack = set(stack)
        next_stack.add(name)

        for dependency in runtime.spec.dependencies:
            self._ensure_ready(
                dependency,
                next_stack,
            )

        runtime.state = ResourceState.STARTING
        started = False

        try:
            adapter.start()
            started = True

            if not adapter.is_ready():
                try:
                    adapter.stop()
                finally:
                    runtime.state = ResourceState.OFF
                    started = False

                raise RuntimeError(
                    "Resource started but is not ready: "
                    f"{name}"
                )

            runtime.state = ResourceState.READY
            runtime.mark_used(
                self.prompt_number
            )

        except Exception:
            try:
                if started:
                    adapter.stop()
            finally:
                runtime.state = ResourceState.OFF
            raise

        return runtime

    def acquire(
        self,
        capabilities: set[str],
    ) -> list[ResourceRuntime]:
        """Acquire resources for generically resolved capabilities."""

        bindings = (
            self.capability_registry.resolve(
                capabilities
            )
        )

        return self._acquire_bindings(bindings)

    def acquire_bindings(
        self,
        bindings,
    ) -> list[ResourceRuntime]:
        """Acquire resources from already-resolved bindings."""

        return self._acquire_bindings(bindings)

    def _acquire_bindings(
        self,
        bindings,
    ) -> list[ResourceRuntime]:

        selected: list[ResourceRuntime] = []
        selected_names: set[str] = set()

        # Resources that were OFF before this acquisition and
        # became ready/active because of this acquisition.
        #
        # These are the only resources that may be rolled back
        # if a later resource or dependency fails.
        started_by_acquire: list[str] = []

        def snapshot_states() -> dict[str, ResourceState]:
            return {
                runtime.spec.name: runtime.state
                for runtime in self.registry.all()
            }

        before_states = snapshot_states()

        try:
            for binding in bindings:
                if binding.resource_name in selected_names:
                    continue

                runtime = self.registry.get(
                    binding.resource_name
                )

                if binding.capability not in runtime.spec.capabilities:
                    raise RuntimeError(
                        "Resource does not provide bound capability: "
                        f"{binding.capability} -> "
                        f"{binding.resource_name}"
                    )

                runtime = self._ensure_ready(
                    binding.resource_name
                )

                after_states = snapshot_states()

                for name, state in after_states.items():
                    if (
                        before_states.get(name)
                        == ResourceState.OFF
                        and state
                        in {
                            ResourceState.READY,
                            ResourceState.ACTIVE,
                            ResourceState.IDLE,
                        }
                        and name not in started_by_acquire
                    ):
                        started_by_acquire.append(name)

                selected.append(runtime)
                selected_names.add(
                    runtime.spec.name
                )

            return selected

        except Exception:
            # _ensure_ready() may fail after starting one or more
            # dependencies. Therefore, resources started during
            # this acquisition must also be detected from their
            # current runtime state here.
            current_states = {
                runtime.spec.name: runtime.state
                for runtime in self.registry.all()
            }

            for name, before_state in before_states.items():
                if (
                    before_state == ResourceState.OFF
                    and current_states.get(name)
                    in {
                        ResourceState.READY,
                        ResourceState.ACTIVE,
                        ResourceState.IDLE,
                    }
                    and name not in started_by_acquire
                ):
                    started_by_acquire.append(name)

            # Roll back only resources that this acquisition
            # started. Stop dependents before dependencies.
            remaining = set(started_by_acquire)

            while remaining:
                progress = False

                for name in list(remaining):
                    runtime = self.registry.get(name)

                    dependent_exists = any(
                        name in other.spec.dependencies
                        and other.spec.name in remaining
                        for other in self.registry.all()
                    )

                    if dependent_exists:
                        continue

                    adapter = self.adapters.get(name)

                    runtime.state = ResourceState.STOPPING

                    try:
                        if adapter is not None:
                            adapter.stop()
                    finally:
                        runtime.state = ResourceState.OFF

                    remaining.remove(name)
                    progress = True

                if not progress:
                    raise RuntimeError(
                        "Could not resolve resource rollback dependencies."
                    )

            raise

    def claim(
        self,
        resources: list[ResourceRuntime],
        owner_id: str,
    ) -> None:
        """
        Record runtime ownership for an active consumer.

        ResourceManager owns resource-consumer relationships.
        ActivationManager remains responsible for package
        activation state.

        Multiple owners may claim the same resource.
        """

        owner_id = owner_id.strip()

        if not owner_id:
            raise ValueError(
                "Resource ownership requires a non-empty owner_id."
            )

        for runtime in resources:
            users = self._resource_users.setdefault(
                runtime.spec.name,
                set(),
            )

            users.add(owner_id)

    def release(
        self,
        resources: list[ResourceRuntime],
        owner_id: str,
    ) -> None:
        """
        Remove runtime ownership for a consumer.

        Releasing one owner never stops the resource directly.
        Resource shutdown remains controlled by ResourceManager's
        idle/release policy.
        """

        owner_id = owner_id.strip()

        if not owner_id:
            raise ValueError(
                "Resource ownership requires a non-empty owner_id."
            )

        for runtime in resources:
            users = self._resource_users.get(
                runtime.spec.name
            )

            if users is None:
                continue

            users.discard(owner_id)

            if not users:
                self._resource_users.pop(
                    runtime.spec.name,
                    None,
                )

    def users(
        self,
        resource_name: str,
    ) -> tuple[str, ...]:
        """Return current runtime owners of a resource."""

        return tuple(
            sorted(
                self._resource_users.get(
                    resource_name,
                    set(),
                )
            )
        )

    def _has_active_dependents(
        self,
        resource_name: str,
    ) -> bool:

        for runtime in self.registry.all():

            if (
                resource_name
                not in runtime.spec.dependencies
            ):
                continue

            if runtime.state != ResourceState.OFF:
                return True

        return False

    def get_adapter(
        self,
        resource_name: str,
    ) -> ResourceAdapter:

        runtime = self.registry.get(
            resource_name
        )

        if runtime.state not in {
            ResourceState.READY,
            ResourceState.ACTIVE,
        }:
            raise RuntimeError(
                "Resource is not active: "
                f"{resource_name}"
            )

        adapter = self.adapters.get(
            resource_name
        )

        if adapter is None:
            raise RuntimeError(
                "No adapter registered for resource: "
                f"{resource_name}"
            )

        return adapter

    def release_idle(self) -> list[str]:
        stopped: list[str] = []
        now = monotonic()

        runtimes = sorted(
            self.registry.all(),
            key=lambda runtime: len(
                runtime.spec.dependencies
            ),
            reverse=True,
        )

        for runtime in runtimes:

            if runtime.state not in {
                ResourceState.READY,
                ResourceState.IDLE,
            }:
                continue

            # An owned resource must never be reclaimed by idle policy.
            if self._resource_users.get(runtime.spec.name):
                continue

            if self._has_active_dependents(
                runtime.spec.name
            ):
                continue

            prompt_idle = (
                self.prompt_number
                - runtime.last_used_prompt
            )

            time_idle = (
                now
                - runtime.last_used_at
            )

            if not (
                prompt_idle
                >= runtime.spec.idle_prompt_limit
                or time_idle
                >= runtime.spec.idle_timeout_seconds
            ):
                continue

            adapter = self.adapters.get(
                runtime.spec.name
            )

            runtime.state = ResourceState.STOPPING

            try:
                if adapter is not None:
                    adapter.stop()
            finally:
                runtime.state = ResourceState.OFF

            stopped.append(
                runtime.spec.name
            )

        return stopped

    def stop_all(self) -> list[str]:
        stopped: list[str] = []

        remaining = {
            runtime.spec.name
            for runtime in self.registry.all()
        }

        while remaining:

            progress = False

            for name in list(remaining):

                dependent_exists = any(
                    name
                    in other.spec.dependencies
                    and other.spec.name
                    in remaining
                    for other
                    in self.registry.all()
                )

                if dependent_exists:
                    continue

                runtime = self.registry.get(name)
                adapter = self.adapters.get(name)

                if (
                    adapter is not None
                    and runtime.state
                    != ResourceState.OFF
                ):
                    runtime.state = (
                        ResourceState.STOPPING
                    )

                    try:
                        adapter.stop()
                    finally:
                        runtime.state = (
                            ResourceState.OFF
                        )

                    stopped.append(name)

                else:
                    runtime.state = (
                        ResourceState.OFF
                    )

                remaining.remove(name)
                progress = True

            if not progress:
                raise RuntimeError(
                    "Could not resolve resource "
                    "shutdown dependencies."
                )

        # Global shutdown invalidates all runtime ownership.
        self._resource_users.clear()

        return stopped
```

---

## `core/resources/models.py`

```python
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from time import monotonic


class ResourceState(str, Enum):
    OFF = "off"
    STARTING = "starting"
    READY = "ready"
    ACTIVE = "active"
    IDLE = "idle"
    STOPPING = "stopping"


@dataclass
class ResourceSpec:
    name: str
    capabilities: frozenset[str]
    idle_prompt_limit: int = 3
    idle_timeout_seconds: float = 180.0
    memory_estimate_mb: int = 0
    dependencies: tuple[str, ...] = ()


@dataclass
class ResourceRuntime:
    spec: ResourceSpec
    state: ResourceState = ResourceState.OFF
    last_used_at: float = field(default_factory=monotonic)
    last_used_prompt: int = 0
    idle_prompt_count: int = 0

    def mark_used(self, prompt_number: int) -> None:
        self.state = ResourceState.ACTIVE
        self.last_used_at = monotonic()
        self.last_used_prompt = prompt_number
        self.idle_prompt_count = 0

    def mark_idle(self) -> None:
        if self.state in {
            ResourceState.READY,
            ResourceState.ACTIVE,
        }:
            self.state = ResourceState.IDLE
```

---

## `core/resources/registry.py`

```python
from __future__ import annotations

from .models import ResourceRuntime, ResourceSpec


class ResourceRegistry:
    def __init__(self) -> None:
        self._resources: dict[str, ResourceRuntime] = {}

    def register(self, spec: ResourceSpec) -> None:
        if spec.name in self._resources:
            raise ValueError(
                f"Resource already registered: {spec.name}"
            )

        self._resources[spec.name] = ResourceRuntime(
            spec=spec
        )

    def get(self, name: str) -> ResourceRuntime:
        try:
            return self._resources[name]
        except KeyError as exc:
            raise KeyError(
                f"Unknown resource: {name}"
            ) from exc

    def all(self) -> tuple[ResourceRuntime, ...]:
        return tuple(self._resources.values())

    def find_for_capabilities(
        self,
        capabilities: set[str],
    ) -> list[ResourceRuntime]:
        matches = []

        for runtime in self._resources.values():
            if capabilities.issubset(
                runtime.spec.capabilities
            ):
                matches.append(runtime)

        return matches
```

---

## `core/resources/test_builtins.py`

```python
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry
from core.resources.builtins import _ensure_builtin_tool


class BuiltinIntegrationTests(unittest.TestCase):
    def make_registry(self, tmp):
        return IntegrationRegistry(Path(tmp) / "registry.json")

    def test_new_builtin_follows_approval_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self.make_registry(tmp)

            _ensure_builtin_tool(
                registry,
                "test_builtin",
                "Test builtin resource",
                ["capability_a", "capability_b"],
            )

            record = registry.get("test_builtin")
            self.assertIsNotNone(record)
            self.assertEqual(record.state, IntegrationState.INTEGRATED)
            self.assertEqual(
                record.capabilities,
                ["capability_a", "capability_b"],
            )

    def test_disabled_builtin_remains_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self.make_registry(tmp)
            registry.discover("test_builtin")
            registry.disable("test_builtin")

            with self.assertRaisesRegex(
                RuntimeError, "Built-in resource is disabled"
            ):
                _ensure_builtin_tool(
                    registry,
                    "test_builtin",
                    "Test builtin resource",
                    ["capability_a"],
                )

            self.assertEqual(
                registry.get("test_builtin").state,
                IntegrationState.DISABLED,
            )

    def test_approved_builtin_finishes_integration_without_reproposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self.make_registry(tmp)
            registry.discover("test_builtin")
            registry.create_proposal("test_builtin")
            registry.approve("test_builtin", ["capability_a"])

            with patch.object(
                registry,
                "create_proposal",
                wraps=registry.create_proposal,
            ) as proposal:
                _ensure_builtin_tool(
                    registry,
                    "test_builtin",
                    "Test builtin resource",
                    ["capability_a"],
                )
                proposal.assert_not_called()

            record = registry.get("test_builtin")
            self.assertEqual(record.state, IntegrationState.INTEGRATED)
            self.assertEqual(record.capabilities, ["capability_a"])

    def test_repeated_initialization_does_not_repropose(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self.make_registry(tmp)

            _ensure_builtin_tool(
                registry,
                "test_builtin",
                "Test builtin resource",
                ["capability_a"],
            )

            before = registry.get("test_builtin")

            with patch.object(
                registry,
                "create_proposal",
                wraps=registry.create_proposal,
            ) as proposal:
                _ensure_builtin_tool(
                    registry,
                    "test_builtin",
                    "Test builtin resource",
                    ["capability_a"],
                )
                proposal.assert_not_called()

            after = registry.get("test_builtin")
            self.assertEqual(after.state, IntegrationState.INTEGRATED)
            self.assertEqual(after.capabilities, before.capabilities)


if __name__ == "__main__":
    unittest.main()
```

---

## `core/router.py`

```python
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
        )

        date_patterns = (
            r"^what'?s today'?s date\??$",
            r"^what'?s today date\??$",
            r"^what is today'?s date\??$",
            r"^what is today date\??$",
            r"^what date is it\??$",
            r"^what day is today\??$",
            r"^today'?s date\??$",
            r"^today date\??$",
            r"^date today\??$",
            r"^current date\??$",
            r"^tell me today'?s date\??$",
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
            r"\btoday's date\b",
            r"\btodays date\b",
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
        )

        for pattern, replacement in replacements:
            expression = re.sub(
                pattern,
                replacement,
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
            r"[+\-*/]",
            expression,
        ):
            return False

        return bool(
            re.fullmatch(
                r"[0-9\s.+\-*/()]+",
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
```

---

## `core/runtime.py`

```python
import os
import shutil
import subprocess
import time
import urllib.request
from urllib.error import URLError

from core.config import (
    BASE_DIR,
    LLM_SERVER_URL,
    CONTEXT_SIZE,
)


class RuntimeErrorBaxx(Exception):
    """Raised when the local LLM runtime cannot be started or stopped."""


from core.compute import (
    ComputeManager,
    ComputeRequest,
    TaskKind,
)
from core.compute.backends.llama_cpp import (
    server_arguments,
)

class LLMRuntime:

    def __init__(
        self,
        model_path=None,
        server_path=None,
        threads=6,
        context_size=None,
        startup_timeout=90,
        gpu_layers=None,
        flash_attention=True,
    ):
        self.model_path = (
            BASE_DIR / "model.gguf"
            if model_path is None
            else model_path
        )

        self.server_path = (
            shutil.which("llama-server")
            if server_path is None
            else server_path
        )

        self.threads = threads
        self.gpu_layers = gpu_layers
        self.flash_attention = flash_attention
        self.compute = ComputeManager()

        self.context_size = (
            context_size
            if context_size is not None
            else CONTEXT_SIZE
        )

        self.startup_timeout = startup_timeout
        self.process = None

        if not self.server_path:
            raise RuntimeErrorBaxx(
                "llama-server was not found in PATH."
            )

        if not self.model_path.exists():
            raise RuntimeErrorBaxx(
                f"Model not found: {self.model_path}"
            )

        self._host, self._port = self._parse_server_url(
            LLM_SERVER_URL
        )

    def _parse_server_url(self, url):
        from urllib.parse import urlparse

        parsed = urlparse(url)

        if parsed.scheme != "http":
            raise RuntimeErrorBaxx(
                "Only HTTP local LLM servers are supported."
            )

        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 8080

        return host, port

    @property
    def health_url(self):
        return f"{LLM_SERVER_URL}/health"

    def is_healthy(self):
        try:
            with urllib.request.urlopen(
                self.health_url,
                timeout=0.5,
            ) as response:
                return response.status == 200

        except (
            URLError,
            TimeoutError,
            OSError,
        ):
            return False

    def start(self):

        if self.process is not None:

            if self.process.poll() is None:
                return

            self.process = None

        # Do not silently attach to an unrelated
        # llama-server. Baxx should own its runtime.
        if self.is_healthy():
            raise RuntimeErrorBaxx(
                "Port 8080 already has a running llama-server. "
                "Stop it before starting Baxx."
            )

        compute_plan = self.compute.plan(
            ComputeRequest(
                kind=TaskKind.LLM,
                preferred_accelerator="auto",
                allow_cpu_fallback=True,
            )
        )

        compute_args = server_arguments(
            compute_plan,
            explicit_gpu_layers=self.gpu_layers,
        )

        command = [
            self.server_path,
            "-m",
            str(self.model_path),
            "--alias",
            "baxx-local-qwen2.5-7b",
            "--jinja",
            "-t",
            str(self.threads),
            "-c",
            str(self.context_size),
            "-np",
            "1",
        ]

        command.extend(compute_args)

        if compute_plan.device_ids:
            command.extend([
                "--device",
                ",".join(compute_plan.device_ids),
            ])

        if self.flash_attention:
            command.extend([
                "--flash-attn",
                "on",
            ])

        command.extend([
            "--host",
            self._host,
            "--port",
            str(self._port),
        ])

        print("Compute plan:", compute_plan.summary())

        print("Starting local LLM runtime...")

        start_time = time.perf_counter()

        env = os.environ.copy()

        wsl_cuda_path = "/usr/lib/wsl/lib"

        if os.path.isdir(wsl_cuda_path):
            current_ld = env.get("LD_LIBRARY_PATH", "")

            env["LD_LIBRARY_PATH"] = (
                wsl_cuda_path
                if not current_ld
                else f"{wsl_cuda_path}:{current_ld}"
            )

        self.process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            env=env,
        )

        while time.perf_counter() - start_time < self.startup_timeout:

            if self.process.poll() is not None:
                self.process = None

                raise RuntimeErrorBaxx(
                    "llama-server exited before becoming ready."
                )

            if self.is_healthy():

                elapsed = time.perf_counter() - start_time

                print(
                    f"Local LLM ready in {elapsed:.2f}s"
                )

                return

            time.sleep(0.1)

        self.stop()

        raise RuntimeErrorBaxx(
            "Timed out waiting for llama-server."
        )

    def stop(self):

        if self.process is None:
            return

        print("Stopping local LLM runtime...")

        try:
            self.process.terminate()
            self.process.wait(timeout=5)

        except subprocess.TimeoutExpired:

            self.process.kill()
            self.process.wait()

        finally:
            self.process = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(
        self,
        exc_type,
        exc_value,
        traceback,
    ):
        self.stop()
```

---

## `core/subsystem_commands.py`

```python
"""CLI dispatcher for subsystems not wired into baxx.py's main handler.
Single-line hook in baxx.handle() → this. Nothing else changes."""
from __future__ import annotations
import json
from pathlib import Path


def handle_subsystem_command(baxx, user_input: str) -> bool:
    text = user_input.strip()
    if not text.startswith("/"):
        return False
    parts = text.split(maxsplit=1)
    cmd = parts[0].lower()
    rest = parts[1] if len(parts) > 1 else ""

    handlers = {
        "/subsystems": _cmd_subsystems,
        "/resources":  _cmd_resources,
        "/plan":       _cmd_plan,
        "/agents":     _cmd_agents,
        "/research":   _cmd_research,
        "/nlu":        _cmd_nlu,
    }
    fn = handlers.get(cmd)
    if fn is None:
        return False
    try:
        fn(baxx, rest)
    except Exception as exc:
        print(f"[{cmd}] error: {type(exc).__name__}: {exc}")
    return True


def _cmd_subsystems(baxx, rest):
    print()
    print("=== SUBSYSTEMS ===")
    checks = [
        ("integration",   "from core.integration.manager import IntegrationManager; print(f'{len(IntegrationManager().registry.all())} records')"),
        ("resources",     "from core.resources.builtins import build_default_resource_manager; m=build_default_resource_manager(); print([r.spec.name for r in m.registry.all()])"),
        ("activation",    "from core.activation.manager import ActivationManager; print('importable')"),
        ("planner",       "from core.planner.validator import PlannerValidator; PlannerValidator(); print('schema OK')"),
        ("agents",        "from core.agents.orchestrator import CodingFeedbackLoop; print('importable')"),
        ("research",      "from core.research.manager import ResearchManager; print('importable')"),
        ("management",    "from core.management import lifecycle, manager, manifest, packages; print('all 4 OK')"),
        ("compute",       "from core.compute import ComputeManager, ComputeRequest, TaskKind; p=ComputeManager().plan(ComputeRequest(kind=TaskKind.LLM, preferred_accelerator='auto')); print(p.accelerator)"),
    ]
    for name, code in checks:
        try:
            exec(code)
        except Exception as e:
            print(f"  [FAIL] {name}: {type(e).__name__}: {e}")
    print()


def _cmd_resources(baxx, rest):
    from core.resources.builtins import build_default_resource_manager
    mgr = build_default_resource_manager()
    print()
    print("=== RESOURCES ===")
    for r in mgr.registry.all():
        print(f"  {r.spec.name}: state={r.state.name} deps={r.spec.dependencies}")
    print()


def _cmd_plan(baxx, rest):
    if not rest:
        print("Usage: /plan <task description>"); return
    from core.planner.planner import Planner
    from core.planner.validator import PlannerValidator
    raw = Planner().plan(rest)
    validated = PlannerValidator().validate(raw)
    print(); print("=== PLAN ==="); print(json.dumps(validated, indent=2)); print()


def _cmd_agents(baxx, rest):
    if not rest or "|" not in rest:
        print("Usage: /agents <task> | <test command>"); return
    task, test_cmd = [p.strip() for p in rest.split("|", 1)]
    from core.agents.orchestrator import CodingFeedbackLoop, AgentLoopConfig
    loop = CodingFeedbackLoop(workspace=Path.cwd(), config=AgentLoopConfig())
    r = loop.run(task=task, test_command=test_cmd)
    print(); print("=== AGENT ===")
    print(f"  ok         : {r.ok}")
    print(f"  iterations : {r.iterations}")
    print(f"  elapsed    : {r.elapsed_seconds:.1f}s")
    if r.error: print(f"  error      : {r.error}")
    if r.final_test: print(f"  test passed: {r.final_test.passed}")
    print()


def _cmd_research(baxx, rest):
    if not rest:
        print("Usage: /research <query>"); return
    from core.research.manager import ResearchManager
    r = ResearchManager().research(rest)
    print(); print("=== RESEARCH ==="); print(r.answer); print()


def _cmd_nlu(baxx, rest):
    if not rest:
        print("Usage: /nlu <text>"); return
    from core.nlu.canonicalizer import Canonicalizer
    bir = Canonicalizer().parse(rest)
    print(); print("=== NLU ===")
    print(f"  route      : {bir.route}")
    print(f"  intent     : {bir.intent}")
    print(f"  confidence : {bir.confidence}")
    print(f"  entities   : {bir.entities}")
    print()
```

---

## `core/telemetry.py`

```python
import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class RequestTelemetry:
    request_id: int
    route: Optional[str] = None

    start_time: float = field(default_factory=time.perf_counter)
    end_time: Optional[float] = None

    llm_calls: int = 0

    prompt_tokens: int = 0
    generated_tokens: int = 0

    prompt_time_ms: float = 0.0
    generation_time_ms: float = 0.0

    error: Optional[str] = None

    def finish(self):
        self.end_time = time.perf_counter()

    @property
    def total_time_ms(self) -> float:
        if self.end_time is None:
            return (time.perf_counter() - self.start_time) * 1000

        return (self.end_time - self.start_time) * 1000

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.generated_tokens

    @property
    def generation_tokens_per_second(self) -> float:
        if self.generation_time_ms <= 0:
            return 0.0

        return self.generated_tokens / (self.generation_time_ms / 1000)

    def summary(self) -> dict:
        return {
            "request_id": self.request_id,
            "route": self.route,
            "llm_calls": self.llm_calls,
            "prompt_tokens": self.prompt_tokens,
            "generated_tokens": self.generated_tokens,
            "total_tokens": self.total_tokens,
            "prompt_time_ms": round(self.prompt_time_ms, 2),
            "generation_time_ms": round(self.generation_time_ms, 2),
            "total_time_ms": round(self.total_time_ms, 2),
            "generation_tokens_per_second": round(
                self.generation_tokens_per_second,
                2,
            ),
            "error": self.error,
        }

    def print_summary(self):
        print("\n----- TELEMETRY -----")
        print(f"Request       : #{self.request_id}")
        print(f"Route         : {self.route or 'unknown'}")
        print(f"LLM calls     : {self.llm_calls}")
        print(f"Prompt tokens : {self.prompt_tokens}")
        print(f"Output tokens : {self.generated_tokens}")
        print(f"Total tokens  : {self.total_tokens}")
        print(f"Prompt time   : {self.prompt_time_ms:.2f} ms")
        print(f"Generation    : {self.generation_time_ms:.2f} ms")
        print(f"Total time    : {self.total_time_ms:.2f} ms")
        print(f"Generation    : {self.generation_tokens_per_second:.2f} tok/s")

        if self.error:
            print(f"Error         : {self.error}")

        print("---------------------")


class TelemetryManager:

    def __init__(self):
        self.request_count = 0
        self.current: Optional[RequestTelemetry] = None

    def start_request(self) -> RequestTelemetry:
        self.request_count += 1

        self.current = RequestTelemetry(
            request_id=self.request_count
        )

        return self.current

    def finish_request(self):
        if self.current is not None:
            self.current.finish()

    def get_current(self) -> Optional[RequestTelemetry]:
        return self.current


# Global telemetry manager.
telemetry = TelemetryManager()


if __name__ == "__main__":
    # Basic standalone test.

    request = telemetry.start_request()

    request.route = "conversation"
    request.llm_calls = 1
    request.prompt_tokens = 50
    request.generated_tokens = 20

    request.prompt_time_ms = 100
    request.generation_time_ms = 500

    time.sleep(0.1)

    telemetry.finish_request()

    request.print_summary()

    print("\nTELEMETRY OK")
```

---

## `services/research_service.py`

```python
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import torch

from crawl4ai import AsyncWebCrawler, CrawlerRunConfig
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

from haystack import Document, Pipeline
from haystack.components.joiners import DocumentJoiner
from haystack.components.preprocessors import MarkdownHeaderSplitter
from haystack.components.retrievers.in_memory import (
    InMemoryBM25Retriever,
    InMemoryEmbeddingRetriever,
)
from haystack.document_stores.in_memory import InMemoryDocumentStore
from haystack.utils import ComponentDevice

from haystack_integrations.components.embedders.sentence_transformers import (
    SentenceTransformersDocumentEmbedder,
    SentenceTransformersTextEmbedder,
)
from haystack_integrations.components.rankers.sentence_transformers import (
    SentenceTransformersDiversityRanker,
)


HOST = "127.0.0.1"
PORT = 8091

MODEL = "sentence-transformers/all-MiniLM-L6-v2"

MAX_SOURCES = 5
RETRIEVAL_TOP_K = 8
FINAL_TOP_K = 5


class ResearchEngine:

    def __init__(self):
        self.lock = threading.Lock()

        self.device = ComponentDevice.from_str(
            "cuda:0" if torch.cuda.is_available() else "cpu"
        )

        self.document_embedder = None
        self.text_embedder = None
        self.diversity_ranker = None

    def warm_up(self):
        if self.document_embedder is not None:
            return

        print("Loading research models...")
        print("Device:", self.device)

        self.document_embedder = (
            SentenceTransformersDocumentEmbedder(
                model=MODEL,
                device=self.device,
            )
        )
        self.document_embedder.warm_up()

        self.text_embedder = (
            SentenceTransformersTextEmbedder(
                model=MODEL,
                device=self.device,
            )
        )
        self.text_embedder.warm_up()

        self.diversity_ranker = (
            SentenceTransformersDiversityRanker(
                model=MODEL,
                device=self.device,
                strategy="maximum_margin_relevance",
                lambda_threshold=0.65,
                top_k=RETRIEVAL_TOP_K,
            )
        )

        print("Research models ready.")

    async def crawl(self, url: str) -> str:

        parsed = urlparse(url)

        config_args = {
            "word_count_threshold": 10,
            "excluded_tags": [
                "nav",
                "header",
                "footer",
                "aside",
                "form",
            ],
            "exclude_external_links": True,
            "markdown_generator": DefaultMarkdownGenerator(
                options={
                    "ignore_links": True,
                }
            ),
        }

        # GitHub needs an explicit content selector.
        if parsed.netloc.lower().endswith("github.com"):
            config_args["css_selector"] = ".markdown-body"

        config = CrawlerRunConfig(
            **config_args
        )

        async with AsyncWebCrawler() as crawler:
            result = await crawler.arun(
                url,
                config=config,
            )

        if not result.success:
            raise RuntimeError(
                result.error_message or "Crawl4AI failed"
            )

        markdown = result.markdown.raw_markdown.strip()

        if not markdown:
            raise RuntimeError(
                "Crawl4AI returned empty Markdown"
            )

        return markdown

    async def crawl_sources(self, sources):
        documents = []

        for source_index, source in enumerate(
            sources,
            start=1,
        ):
            url = str(
                source.get("url", "")
            ).strip()

            if not url:
                continue

            try:
                markdown = await self.crawl(url)

                documents.append(
                    Document(
                        content=markdown,
                        meta={
                            "url": url,
                            "title": source.get(
                                "title",
                                "",
                            ),
                            "domain": source.get(
                                "domain",
                                "",
                            ),
                            "source_index": source_index,
                            "relevance_score": source.get(
                                "relevance_score"
                            ),
                            "evidence_level": source.get(
                                "evidence_level",
                                "secondary",
                            ),
                            "source_rank": source.get(
                                "source_rank",
                                source_index,
                            ),
                            "source": "crawl4ai",
                        },
                    )
                )

                print(
                    f"[crawl] S{source_index}: "
                    f"{url}"
                )

            except Exception as exc:
                print(
                    f"[crawl] FAILED: "
                    f"{url}: {exc}"
                )

        return documents

    def split_documents(self, documents):

        splitter = MarkdownHeaderSplitter(
            keep_headers=True,
            header_split_levels=[1, 2, 3],
            secondary_split=None,
        )

        result = []

        for document in documents:
            split = splitter.run(
                documents=[document]
            )
            result.extend(
                split["documents"]
            )

        return result

    def _authority_rerank(
        self,
        documents,
        top_k: int,
    ):
        """
        Authority-first evidence selection.

        SourceRanker has already decided which sources
        are authoritative and relevant. Do not let a
        downstream semantic score erase that decision.

        Selection policy:
        1. source_rank ascending
        2. retrieval relevance descending within source
        3. one result per source first
        4. second result per source only if slots remain
        5. weak candidates are excluded
        """

        MIN_RETRIEVAL_SCORE = 0.40
        MAX_PER_SOURCE = 2

        grouped = {}

        for document in documents:

            retrieval_score = float(
                document.score or 0.0
            )

            if retrieval_score < MIN_RETRIEVAL_SCORE:
                continue

            source_rank = int(
                document.meta.get(
                    "source_rank",
                    document.meta.get(
                        "source_index",
                        999,
                    ),
                )
            )

            grouped.setdefault(
                source_rank,
                [],
            ).append(
                (
                    retrieval_score,
                    document,
                )
            )

        if not grouped:
            return []

        # Best passages inside each source first.
        for source_rank in grouped:
            grouped[source_rank].sort(
                key=lambda item: item[0],
                reverse=True,
            )

        selected = []

        # Round 1:
        # one strong passage from every authoritative
        # source, in SourceRanker order.
        for source_rank in sorted(grouped):

            candidates = grouped[
                source_rank
            ]

            if not candidates:
                continue

            retrieval_score, document = (
                candidates[0]
            )

            selected.append(
                (
                    retrieval_score,
                    source_rank,
                    document,
                )
            )

            if len(selected) >= top_k:
                break

        # Round 2:
        # use a second passage from each source only
        # after every source has received a chance.
        if len(selected) < top_k:

            for source_rank in sorted(grouped):

                candidates = grouped[
                    source_rank
                ]

                if len(candidates) < 2:
                    continue

                retrieval_score, document = (
                    candidates[1]
                )

                selected.append(
                    (
                        retrieval_score,
                        source_rank,
                        document,
                    )
                )

                if len(selected) >= top_k:
                    break

        # Final representation.
        return [
            (
                retrieval_score,
                source_rank,
                document,
            )
            for (
                retrieval_score,
                source_rank,
                document,
            ) in selected
        ]

    def retrieve(
        self,
        query: str,
        sources: list[dict],
        top_k: int = FINAL_TOP_K,
    ):

        if not query.strip():
            raise ValueError(
                "query must not be empty"
            )

        sources = sources[:MAX_SOURCES]
        top_k = max(
            1,
            min(top_k, FINAL_TOP_K),
        )

        with self.lock:

            self.warm_up()

            root_documents = asyncio.run(
                self.crawl_sources(
                    sources
                )
            )

            if not root_documents:
                return {
                    "query": query,
                    "device": str(
                        self.device
                    ),
                    "sections": 0,
                    "documents": [],
                }

            sections = self.split_documents(
                root_documents
            )

            print(
                f"[research] "
                f"{len(root_documents)} sources → "
                f"{len(sections)} sections"
            )

            embedded_documents = (
                self.document_embedder.run(
                    documents=sections
                )["documents"]
            )

            store = InMemoryDocumentStore(
                embedding_similarity_function="cosine"
            )

            store.write_documents(
                embedded_documents
            )

            bm25 = InMemoryBM25Retriever(
                document_store=store,
                top_k=RETRIEVAL_TOP_K,
            )

            semantic = (
                InMemoryEmbeddingRetriever(
                    document_store=store,
                    top_k=RETRIEVAL_TOP_K,
                )
            )

            query_embedding = (
                self.text_embedder.run(
                    text=query
                )["embedding"]
            )

            joiner = DocumentJoiner(
                join_mode="reciprocal_rank_fusion"
            )

            pipeline = Pipeline()

            pipeline.add_component(
                "bm25",
                bm25,
            )

            pipeline.add_component(
                "semantic",
                semantic,
            )

            pipeline.add_component(
                "joiner",
                joiner,
            )

            pipeline.connect(
                "bm25.documents",
                "joiner.documents",
            )

            pipeline.connect(
                "semantic.documents",
                "joiner.documents",
            )

            retrieved = pipeline.run(
                {
                    "bm25": {
                        "query": query,
                    },
                    "semantic": {
                        "query_embedding":
                            query_embedding,
                    },
                }
            )

            candidates = retrieved[
                "joiner"
            ]["documents"]

            ranked = (
                self.diversity_ranker.run(
                    documents=candidates,
                    query=query,
                )["documents"]
            )

            final_ranked = self._authority_rerank(
                ranked,
                top_k,
            )

            results = []

            for rank, (
                retrieval_score,
                source_rank,
                document,
            ) in enumerate(
                final_ranked,
                start=1,
            ):

                results.append(
                    {
                        "rank": rank,
                        "score": retrieval_score,
                        "final_score": retrieval_score,
                        "retrieval_score": retrieval_score,
                        "authority_score": (
                            1.0 /
                            max(source_rank, 1)
                        ),
                        "source_index":
                            document.meta.get(
                                "source_index"
                            ),
                        "source_rank":
                            source_rank,
                        "title":
                            document.meta.get(
                                "title",
                                "",
                            ),
                        "url":
                            document.meta.get(
                                "url",
                                "",
                            ),
                        "domain":
                            document.meta.get(
                                "domain",
                                "",
                            ),
                        "evidence_level":
                            document.meta.get(
                                "evidence_level",
                                "secondary",
                            ),
                        "header":
                            document.meta.get(
                                "header"
                            ),
                        "parent_headers":
                            document.meta.get(
                                "parent_headers",
                                [],
                            ),
                        "content":
                            document.content,
                    }
                )

            return {
                "query": query,
                "device": str(
                    self.device
                ),
                "cuda": torch.cuda.is_available(),
                "sources_fetched":
                    len(root_documents),
                "sections":
                    len(sections),
                "documents":
                    results,
            }


ENGINE = ResearchEngine()


class Handler(BaseHTTPRequestHandler):

    def send_json(
        self,
        payload,
        status=200,
    ):

        body = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")

        self.send_response(status)

        self.send_header(
            "Content-Type",
            "application/json",
        )

        self.send_header(
            "Content-Length",
            str(len(body)),
        )

        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):

        if self.path == "/health":

            self.send_json(
                {
                    "status": "ok",
                    "service":
                        "baxx-research",
                    "device":
                        str(ENGINE.device),
                    "cuda":
                        torch.cuda.is_available(),
                }
            )

            return

        self.send_json(
            {"error": "not found"},
            404,
        )

    def do_POST(self):

        if self.path != "/retrieve":
            self.send_json(
                {"error": "not found"},
                404,
            )
            return

        try:

            length = int(
                self.headers.get(
                    "Content-Length",
                    "0",
                )
            )

            body = self.rfile.read(
                length
            )

            payload = json.loads(
                body.decode("utf-8")
            )

            result = ENGINE.retrieve(
                query=str(
                    payload["query"]
                ),
                sources=payload.get(
                    "sources",
                    [],
                ),
                top_k=int(
                    payload.get(
                        "top_k",
                        FINAL_TOP_K,
                    )
                ),
            )

            self.send_json(result)

        except Exception as exc:

            self.send_json(
                {
                    "error":
                        type(exc).__name__,
                    "message":
                        str(exc),
                },
                400,
            )

    def log_message(
        self,
        format,
        *args,
    ):
        print(
            "[research]",
            format % args,
        )


def main():

    print(
        f"Baxx Research Service"
        f" → http://{HOST}:{PORT}"
    )

    print(
        "Device:",
        ENGINE.device,
    )

    print(
        "CUDA:",
        torch.cuda.is_available(),
    )

    server = ThreadingHTTPServer(
        (HOST, PORT),
        Handler,
    )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(
            "\nStopping research service..."
        )
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
```

---

## `services/storm_planner_worker.py`

```python
from __future__ import annotations
from difflib import SequenceMatcher

import re
from dataclasses import dataclass

from knowledge_storm.lm import LitellmModel
from knowledge_storm.storm_wiki.modules.knowledge_curation import (
    WikiWriter,
)
from knowledge_storm.storm_wiki.modules.persona_generator import (
    StormPersonaGenerator,
)


DEFAULT_MODEL = "openai/baxx-local-qwen2.5-7b"
DEFAULT_API_BASE = "http://127.0.0.1:8080/v1"


@dataclass(frozen=True)
class DeepResearchPlan:
    topic: str
    personas: tuple[str, ...]
    questions: tuple[str, ...]

QUESTION_FOCI = (
    "Focus on the basic end-to-end mechanism and the main stages.",
    "Focus on internal implementation details, algorithms, parameters, and source-level behavior.",
    "Focus on practical runtime behavior, CLI controls, and what users observe when memory is insufficient.",
    "Focus on edge cases, limitations, failure modes, and trade-offs.",
)

QUESTION_REQUIRED_TERMS = (
    (
        "stage", "stages", "step", "steps",
        "process", "workflow", "overall",
    ),
    (
        "internal", "implementation", "algorithm",
        "algorithms", "parameter", "parameters",
        "function", "functions", "source",
        "mechanism", "mechanisms",
    ),
    (
        "runtime", "user", "users", "cli",
        "command", "commands", "observe",
        "observed", "experience", "memory",
        "vram", "offload", "offloading",
    ),
    (
        "limitation", "limitations", "edge",
        "failure", "fail", "insufficient",
        "trade-off", "tradeoffs", "oom",
        "constraint", "constraints",
    ),
)

QUESTION_FALLBACKS = (
    "What are the main stages and overall workflow involved in {topic}?",
    "Which internal algorithms, parameters, components, and source-level mechanisms are used in {topic}?",
    "What runtime controls, observable behavior, and practical operating considerations matter for {topic}?",
    "What limitations, failure modes, edge cases, and trade-offs matter for {topic}?",
)
FOCUS_ANCHORS = (
    frozenset({
        "stage", "stages", "workflow", "process",
        "setup", "overall", "main",
    }),
    frozenset({
        "algorithm", "algorithms", "parameter", "parameters",
        "component", "components", "source", "implementation",
        "internal", "function", "functions",
    }),
    frozenset({
        "runtime", "cli", "command", "control", "controls",
        "behavior", "observable", "operating", "operation",
    }),
    frozenset({
        "limitation", "limitations", "failure", "failures",
        "edge", "trade", "trade-off", "trade-offs",
        "constraint", "constraints", "error", "risk",
    }),
)



class StormResearchPlanner:
    """
    Lightweight STORM planner for Baxx deep research.

    STORM is used only to generate perspectives and focused questions.
    Baxx remains responsible for search, retrieval, verification, and
    final grounded synthesis.
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_base: str = DEFAULT_API_BASE,
        max_tokens: int = 256,
        max_personas: int = 3,
    ):
        self.max_personas = max_personas

        self.engine = LitellmModel(
            model=model,
            api_key="sk-no-key-required",
            api_base=api_base,
            temperature=0.0,
            max_tokens=max_tokens,
            cache=False,
        )

        self.persona_generator = StormPersonaGenerator(
            engine=self.engine,
        )

        self.wiki_writer = WikiWriter(
            engine=self.engine,
        )

    @staticmethod
    def _clean_question(
        question: str,
    ) -> str:
        question = str(question).strip()

        question = re.sub(
            r"^\s*(?:[-*•]|\d+[.)])\s*",
            "",
            question,
        )

        return question.strip()

    @staticmethod
    def _is_useful_question(
        question: str,
    ) -> bool:
        if not question:
            return False

        lowered = question.lower()

        if lowered in {
            "thank you so much for your help!",
            "thank you so much for your help",
        }:
            return False

        if len(question) < 12:
            return False

        return "?" in question or len(question.split()) >= 5


    @staticmethod
    def _matches_focus(
        question: str,
        index: int,
    ) -> bool:
        if index >= len(QUESTION_REQUIRED_TERMS):
            return True

        lowered = question.lower()

        return any(
            term.lower() in lowered
            for term in QUESTION_REQUIRED_TERMS[index]
        )

    @staticmethod
    def _question_tokens(
        question: str,
        topic: str = "",
    ) -> set[str]:
        stopwords = {
            "the", "a", "an", "and", "or", "for", "to", "of",
            "in", "on", "with", "what", "which", "how", "does",
            "do", "are", "is", "can", "during", "when", "that",
            "this", "their", "into", "from", "by", "used", "use",
            "matter", "involved", "about",
        }

        normalized = question.lower()

        clean_topic = (
            topic.strip()
            .rstrip(" ?!.")
            .lower()
        )

        if clean_topic:
            normalized = normalized.replace(
                clean_topic,
                " ",
            )

        words = re.findall(
            r"[A-Za-z0-9_./-]{3,}",
            normalized,
        )

        return {
            word
            for word in words
            if word not in stopwords
        }

    @classmethod
    def _too_similar(
        cls,
        left: str,
        right: str,
        topic: str = "",
    ) -> bool:
        left_tokens = cls._question_tokens(
            left,
            topic,
        )
        right_tokens = cls._question_tokens(
            right,
            topic,
        )

        if not left_tokens or not right_tokens:
            return False

        overlap = len(
            left_tokens & right_tokens
        ) / len(
            left_tokens | right_tokens
        )

        sequence_similarity = SequenceMatcher(
            None,
            " ".join(sorted(left_tokens)),
            " ".join(sorted(right_tokens)),
        ).ratio()

        return (
            overlap >= 0.55
            or sequence_similarity >= 0.65
        )

    @classmethod
    def _enforce_focus(
        cls,
        questions: list[str],
        topic: str,
    ) -> list[str]:
        enforced = []

        target_count = min(
            len(QUESTION_FALLBACKS),
            max(len(questions), 4),
        )

        clean_topic = (
            topic.strip()
            .rstrip(" ?!.")
        )

        fallbacks = tuple(
            template.format(
                topic=clean_topic,
            )
            for template in QUESTION_FALLBACKS
        )

        for index in range(target_count):
            if index < len(questions):
                question = questions[index]
            else:
                question = fallbacks[index]

            tokens = cls._question_tokens(
                question,
                topic,
            )

            has_role_focus = bool(
                tokens & FOCUS_ANCHORS[index]
            )

            if not has_role_focus:
                question = fallbacks[index]

            if any(
                cls._too_similar(
                    question,
                    previous,
                    topic,
                )
                for previous in enforced
            ):
                question = fallbacks[index]

            if not any(
                cls._too_similar(
                    question,
                    previous,
                    topic,
                )
                for previous in enforced
            ):
                enforced.append(question)

        return enforced

    def plan(
        self,
        topic: str,
        max_personas: int | None = None,
    ) -> DeepResearchPlan:

        topic = topic.strip()

        if not topic:
            raise ValueError(
                "Deep research topic cannot be empty."
            )

        persona_count = (
            max_personas
            if max_personas is not None
            else self.max_personas
        )

        persona_count = max(
            1,
            min(persona_count, 8),
        )

        personas = self.persona_generator.generate_persona(
            topic=topic,
            max_num_persona=persona_count,
        )

        selected_personas = tuple(
            personas[: persona_count + 1]
        )

        questions = []

        # One focused question per STORM perspective.
        #
        # We intentionally start each perspective with an empty dialogue
        # history. Baxx will answer/research these questions itself.
        for index, persona in enumerate(
            selected_personas
        ):

            focus = QUESTION_FOCI[
                index % len(QUESTION_FOCI)
            ]

            result = self.wiki_writer.forward(
                topic=topic,
                persona=(
                    f"{persona}\n\n"
                    f"Research focus: {focus}"
                ),
                dialogue_turns=[],
            )

            question = self._clean_question(
                result.question
            )

            if not self._is_useful_question(
                question
            ):
                continue

            if question in questions:
                continue

            questions.append(question)

        questions = self._enforce_focus(
            questions,
            topic,
        )

        return DeepResearchPlan(
            topic=topic,
            personas=selected_personas,
            questions=tuple(questions),
        )

if __name__ == "__main__":
    import json
    import sys

    try:
        payload = json.loads(
            sys.stdin.read()
        )

        planner = StormResearchPlanner(
            model=payload.get(
                "model",
                DEFAULT_MODEL,
            ),
            api_base=payload.get(
                "api_base",
                DEFAULT_API_BASE,
            ),
            max_tokens=int(
                payload.get(
                    "max_tokens",
                    256,
                )
            ),
            max_personas=int(
                payload.get(
                    "max_personas",
                    3,
                )
            ),
        )

        plan = planner.plan(
            topic=payload["topic"],
            max_personas=int(
                payload.get(
                    "max_personas",
                    3,
                )
            ),
        )

        print(
            json.dumps(
                {
                    "ok": True,
                    "topic": plan.topic,
                    "personas": list(
                        plan.personas
                    ),
                    "questions": list(
                        plan.questions
                    ),
                },
                ensure_ascii=False,
            )
        )

    except Exception as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": str(exc),
                },
                ensure_ascii=False,
            )
        )

        raise
```

---

## `tools/calculator.py`

```python
import ast
import operator


_ALLOWED_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


class CalculatorError(Exception):
    """Raised when a mathematical expression is invalid."""


def calculate(expression: str):
    if not isinstance(expression, str):
        raise CalculatorError("Expression must be a string.")

    expression = expression.strip()

    if not expression:
        raise CalculatorError("Expression is empty.")

    # Hard limit prevents absurdly large inputs.
    if len(expression) > 200:
        raise CalculatorError("Expression is too long.")

    try:
        tree = ast.parse(
            expression,
            mode="eval",
        )
    except SyntaxError as exc:
        raise CalculatorError(
            f"Invalid expression: {exc.msg}"
        ) from exc

    try:
        return _evaluate(tree.body)
    except ZeroDivisionError as exc:
        raise CalculatorError(
            "Division by zero."
        ) from exc


def _evaluate(node):

    if isinstance(node, ast.Constant):

        if isinstance(node.value, bool):
            raise CalculatorError(
                "Boolean values are not allowed."
            )

        if isinstance(
            node.value,
            (int, float),
        ):
            return node.value

        raise CalculatorError(
            "Only numeric values are allowed."
        )

    if isinstance(node, ast.BinOp):

        operation = _ALLOWED_OPERATORS.get(
            type(node.op)
        )

        if operation is None:
            raise CalculatorError(
                "Unsupported operator."
            )

        left = _evaluate(node.left)
        right = _evaluate(node.right)

        # Prevent absurd exponentiation.
        if isinstance(node.op, ast.Pow):
            if abs(right) > 100:
                raise CalculatorError(
                    "Exponent is too large."
                )

        return operation(
            left,
            right,
        )

    if isinstance(node, ast.UnaryOp):

        operation = _ALLOWED_OPERATORS.get(
            type(node.op)
        )

        if operation is None:
            raise CalculatorError(
                "Unsupported unary operator."
            )

        return operation(
            _evaluate(node.operand)
        )

    raise CalculatorError(
        "Invalid mathematical expression."
    )


def format_result(value):

    if isinstance(value, float):

        if value.is_integer():
            return str(int(value))

        return f"{value:.12g}"

    return str(value)


def test_calculator():

    tests = [
        ("24/4", "6"),
        ("25*37", "925"),
        ("100-25", "75"),
        ("10+5", "15"),
        ("2^3", None),
        ("(10+5)*2", "30"),
        ("10/4", "2.5"),
        ("10%3", "1"),
        ("1/0", None),
        ("hello", None),
    ]

    print("===== CALCULATOR TEST =====")

    for expression, expected in tests:

        try:
            # Python's AST uses ** for exponentiation.
            normalized = expression.replace(
                "^",
                "**",
            )

            result = format_result(
                calculate(normalized)
            )

            print(
                f"{expression:15} -> {result}"
            )

            if expected is not None:
                assert result == expected

        except CalculatorError as exc:

            print(
                f"{expression:15} -> ERROR: {exc}"
            )


if __name__ == "__main__":
    test_calculator()
```

---

## `tools/date_time.py`

```python
from datetime import datetime


def get_time():
    return datetime.now().strftime("%I:%M:%S %p")


def get_date():
    return datetime.now().strftime("%A, %d %B %Y")


def get_datetime():
    return datetime.now().strftime(
        "%A, %d %B %Y, %I:%M:%S %p"
    )


def test_date_time():

    print("===== DATE/TIME TEST =====")
    print("Time     :", get_time())
    print("Date     :", get_date())
    print("DateTime :", get_datetime())


if __name__ == "__main__":
    test_date_time()
```

---
