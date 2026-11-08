"""CapabilityDispatcher: dynamic capability-based tool execution router.

Bridges:
  BIR CanonicalRequest -> CapabilityRegistry -> ToolGate -> Execution -> FSM ToolEvidence
"""

from __future__ import annotations

import logging
import re
from typing import Any

from core.integration.manager import IntegrationManager
from core.integration.models import IntegrationState
from core.integration.tool_gate import ToolGate
from core.resources.capabilities import CapabilityRegistry

logger = logging.getLogger(__name__)

INTENT_CAPABILITY_MAP: dict[str, str] = {
    "calculation": "calculation",
    "calculator": "calculation",
    "date_time": "date_time",
    "time": "date_time",
    "date": "date_time",
    "factual_question": "factual_question",
    "respond": "factual_question",
    "memory_recall": "memory_recall",
    "memory_write": "memory_write",
    "memory_delete": "memory_delete",
}

_STOPWORDS = {
    "what", "did", "you", "save", "saved", "about", "tell", "remember",
    "memory", "have", "has", "from", "that", "this", "with", "your",
    "mine", "my", "the", "for", "does", "and", "are",
}


class CapabilityDispatcher:
    """Dispatches canonical user requests to registered, gated capability providers."""

    def __init__(
        self,
        baxx: Any,
        capability_registry: CapabilityRegistry,
        integration_manager: IntegrationManager,
        tool_gate: ToolGate,
    ) -> None:
        self.baxx = baxx
        self.capability_registry = capability_registry
        self.integration_manager = integration_manager
        self.tool_gate = tool_gate
        self._bootstrap_builtins()

    def _bootstrap_builtins(self) -> None:
        """Idempotently bootstrap built-in tool capabilities in the registry."""
        tools_caps = {
            "calculator": ["calculation"],
            "date_time": ["date_time"],
            "facts": ["factual_question"],
            "memory": ["memory_recall", "memory_write", "memory_delete"],
        }
        for tool, caps in tools_caps.items():
            try:
                # Ensure tool is in INTEGRATED state in IntegrationRegistry
                if not self.integration_manager.is_integrated(tool):
                    rec = self.integration_manager.registry.get(tool)
                    if rec is None:
                        self.integration_manager.discover(
                            tool,
                            description=f"Built-in {tool} tool",
                        )
                    self.integration_manager.proposal(tool)
                    self.integration_manager.approve(tool, capabilities=caps)
                    self.integration_manager.registry.mark_integrated(tool)

                # Ensure capability bindings are registered in CapabilityRegistry
                for cap in caps:
                    try:
                        self.capability_registry.register(
                            capability=cap,
                            tool_name=tool,
                            resource_name=tool,
                            priority=100,
                        )
                    except Exception:
                        pass
            except Exception as exc:
                logger.debug("bootstrap %s skipped: %s", tool, exc)

    @staticmethod
    def resolve_capability(intent: str | None, route: str | None) -> str | None:
        """Map intent or route to a registered capability."""
        if route and route in INTENT_CAPABILITY_MAP:
            return INTENT_CAPABILITY_MAP[route]
        if intent and intent in INTENT_CAPABILITY_MAP:
            return INTENT_CAPABILITY_MAP[intent]
        return None

    def dispatch(
        self,
        intent: str | None,
        route: str | None,
        data: dict,
        user_input: str,
        previous_user: str = "",
        previous_intent: str | None = None,
    ) -> tuple[bool, str | None]:
        """Resolve, gate, and execute a tool capability dynamically.

        Returns (dispatched, result):
          - (True, result_string) if a capability successfully handled the request.
          - (False, None) if the request should fall through to other handlers (e.g. LLM).
        """
        capability = self.resolve_capability(intent, route)
        if not capability:
            return False, None

        providers = self.capability_registry.providers(capability)
        if not providers:
            logger.debug("No integrated provider for capability %s", capability)
            return False, None

        binding = providers[0]
        tool_name = binding.tool_name

        # Enforce ToolGate check (validates activation, integration state & permissions)
        allowed, reason = self.tool_gate.check(tool_name)
        if not allowed:
            logger.warning(
                "ToolGate blocked tool '%s' for capability '%s': %s",
                tool_name,
                capability,
                reason,
            )
            self.integration_manager.record_usage(
                name=tool_name,
                capability=capability,
                workflow="interactive",
                success=False,
            )
            return True, f"Execution blocked: {tool_name} ({reason})"

        # Execute capability
        try:
            result = self._execute_capability(
                capability=capability,
                tool_name=tool_name,
                data=data,
                user_input=user_input,
                previous_user=previous_user,
                previous_intent=previous_intent,
            )
            if result is not None:
                # Active FSM Evidence Tracking
                self.integration_manager.record_usage(
                    name=tool_name,
                    capability=capability,
                    workflow="interactive",
                    success=True,
                )
                return True, result
            else:
                return False, None
        except Exception:
            self.integration_manager.record_usage(
                name=tool_name,
                capability=capability,
                workflow="interactive",
                success=False,
            )
            raise

    def _execute_capability(
        self,
        capability: str,
        tool_name: str,
        data: dict,
        user_input: str,
        previous_user: str = "",
        previous_intent: str | None = None,
    ) -> str | None:
        if capability == "calculation":
            from tools.calculator import CalculatorError, calculate, format_result
            expr = data.get("expression") or user_input
            try:
                return format_result(calculate(expr))
            except CalculatorError as exc:
                return f"Calculator error: {exc}"

        if capability == "date_time":
            from tools.date_time import get_date, get_time
            lower = user_input.lower()
            wants_both = ("date" in lower) and ("time" in lower)
            wants_date = ("date" in lower) and not wants_both
            if wants_both:
                return f"{get_date()} {get_time()}"
            elif wants_date:
                return get_date()
            else:
                return get_time()

        if capability == "factual_question":
            from core.facts import get_direct_answer
            direct = data.get("text") or get_direct_answer(user_input)
            if direct:
                return direct
            return None

        if capability == "memory_recall":
            return self._execute_memory_recall(user_input)

        if capability == "memory_write":
            return self.baxx._remember(user_input)

        if capability == "memory_delete":
            query = self.baxx._extract_forget_query(
                user_input,
                previous_user,
                previous_intent,
                self.baxx.last_memory_write,
            )
            return self.baxx._forget(query)

        return None

    def _execute_memory_recall(self, user_input: str) -> str:
        data = self.baxx.memory.current()
        entries = (
            data.get("long")
            or data.get("long_memory")
            or data.get("long_term")
            or []
        )

        query_words = {
            word.lower()
            for word in re.findall(r"[A-Za-z0-9]+", user_input)
            if len(word) >= 3
        }
        query_words -= _STOPWORDS

        required_matches = 2 if len(query_words) >= 2 else 1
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
                category = item.get("category") or "general"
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
                for word in re.findall(r"[A-Za-z0-9]+", text)
            }
            score = len(query_words & text_words)
            if score >= required_matches:
                matches.append((score, category, text))

        matches.sort(key=lambda item: item[0], reverse=True)

        if matches:
            lines = [f"Memory ({cat}): {txt}" for _, cat, txt in matches[:5]]
            return "I remember:\n" + "\n".join(lines)
        return "I don't have any saved memory matching that."
