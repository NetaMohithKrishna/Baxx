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
    "obsidian_read": "obsidian_read",
    "obsidian_write": "obsidian_write",
    "obsidian_list": "obsidian_list",
    "rag_query": "rag_query",
    "rag_index": "rag_index",
}

_STOPWORDS = {
    "what", "did", "you", "save", "saved", "about", "tell", "remember", "recall",
    "memory", "memories", "persistent", "have", "has", "from", "that", "this", "with", "your",
    "mine", "my", "the", "for", "does", "and", "are", "is",
    "information", "info", "all", "everything", "stored", "data",
    "details", "currently", "present", "whats", "into", "list", "show", "clearly", "longer", "say",
}


def recall_memory_entries(baxx: Any, user_input: str) -> str:
    """Shared memory recall helper supporting both topic search and full memory dump."""
    data = baxx.memory.current()
    entries = (
        data.get("long")
        or data.get("long_memory")
        or data.get("long_term")
        or []
    )
    if re.search(r"^\s*(?:list|show|print|display)\s+(?:all|everything)\b", user_input or "", re.IGNORECASE):
        query_words = set()
    else:
        query_words = {
            word.lower()
            for word in re.findall(r"[A-Za-z0-9]+", user_input)
            if len(word) >= 3
        }
        query_words -= _STOPWORDS

    if not query_words:
        lines: list[str] = []
        seen_all: set[str] = set()
        for item in entries:
            if isinstance(item, dict):
                text = str(item.get("text") or item.get("content") or item.get("memory") or item.get("value") or "").strip()
                category = item.get("category") or "general"
            else:
                text = str(item).strip()
                category = "general"
            if text and text.lower() not in seen_all:
                seen_all.add(text.lower())
                lines.append(f"Memory ({category}): {text}")
        persona_mgr = getattr(baxx, "persona", None)
        if persona_mgr is not None:
            st = persona_mgr.state
            if getattr(st, "user_name", ""):
                lines.append(f"Profile (name): {st.user_name}")
            if getattr(st, "location", ""):
                lines.append(f"Profile (location): {st.location}")
        if lines:
            return "I remember:\n" + "\n".join(lines[:25])
        return "My long-term memory is currently empty (nothing has been saved yet)."

    required_matches = 2 if len(query_words) >= 2 else 1
    matches: list[tuple[int, str, str]] = []
    seen: set[str] = set()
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
        text_words = {word.lower() for word in re.findall(r"[A-Za-z0-9]+", text)}
        score = len(query_words & text_words)
        if score >= required_matches:
            matches.append((score, str(category), text))

    matches.sort(key=lambda item: item[0], reverse=True)
    if matches:
        lines = [f"Memory ({cat}): {txt}" for _, cat, txt in matches[:5]]
        return "I remember:\n" + "\n".join(lines)
    return "I don't have any saved memory matching that."


class CapabilityDispatcher:
    """Dispatches canonical user requests to registered, gated capability providers."""

    def __init__(
        self,
        baxx: Any,
        capability_registry: CapabilityRegistry,
        integration_manager: IntegrationManager,
        tool_gate: ToolGate,
        builtin_tools: tuple[str, ...] | None = None,
        tool_hub: Any = None,
    ) -> None:
        self.baxx = baxx
        self.capability_registry = capability_registry
        self.integration_manager = integration_manager
        self.tool_gate = tool_gate
        self._builtin_tools = builtin_tools
        self.tool_hub = tool_hub
        self._bootstrap_builtins()

    def _bootstrap_builtins(self) -> None:
        """Idempotently bootstrap built-in tool capabilities through ToolHub when available."""
        from core.tool_hub import ToolSpec

        builtin_meta: dict[str, tuple[str, str, list[str]]] = {
            "calculator": ("math", "read", ["calculation"]),
            "date_time": ("time", "read", ["date_time"]),
            "facts": ("knowledge", "read", ["factual_question"]),
            "memory": ("memory", "write", ["memory_recall", "memory_write", "memory_delete"]),
            "obsidian": ("notes", "write", ["obsidian_read", "obsidian_write", "obsidian_list"]),
            "rag": ("knowledge", "write", ["rag_query", "rag_index"]),
            "coding_agent": ("coding", "exec", ["coding_agent"]),
        }
        if self._builtin_tools is not None:
            allowed_set = set(self._builtin_tools)
            builtin_meta = {t: m for t, m in builtin_meta.items() if t in allowed_set}

        if self.tool_hub is not None:
            for tool, (domain, effect, caps) in builtin_meta.items():
                self.tool_hub.register_tool(
                    ToolSpec(
                        name=tool,
                        domain=domain,
                        side_effect_level=effect,  # type: ignore[arg-type]
                        source="builtin",
                        capabilities=tuple(caps),
                        description=f"Built-in {tool} tool",
                        priority=100,
                    ),
                    sync_legacy=True,
                )
            return

        tools_caps = {t: caps for t, (_, _, caps) in builtin_meta.items()}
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
                    except Exception as exc:
                        logger.debug("Capability register skipped for %s.%s: %s", tool, cap, exc)

                # Ensure tool is activated in ActivationManager
                if hasattr(self.tool_gate, "activation") and self.tool_gate.activation:
                    act = self.tool_gate.activation
                    if hasattr(act, "activate_tool") and hasattr(act, "is_active"):
                        if not act.is_active(tool):
                            act.activate_tool(tool, caps)
            except Exception as exc:
                logger.debug("bootstrap %s skipped: %s", tool, exc)

    @staticmethod
    def resolve_capability(intent: str | None, route: str | None) -> str | None:
        """Map intent or route to a registered capability."""
        if route and route in INTENT_CAPABILITY_MAP:
            return INTENT_CAPABILITY_MAP[route]
        if route == "llm" and intent == "calculation":
            return None
        if intent and intent in INTENT_CAPABILITY_MAP:
            return INTENT_CAPABILITY_MAP[intent]
        return None

    def dispatch_structured(
        self,
        intent: str | None,
        route: str | None,
        data: dict,
        user_input: str,
        previous_user: str = "",
        previous_intent: str | None = None,
    ):
        """Resolve, gate, and execute a tool capability, returning a typed DispatchResult."""
        from core.contracts import DispatchResult

        capability = self.resolve_capability(intent, route)
        if not capability:
            return DispatchResult(dispatched=False, reason="no_capability")

        hub = getattr(self, "tool_hub", None)
        hub_providers = hub.providers(capability) if hub is not None else []
        if hub_providers:
            tool_name = hub_providers[0].name
        else:
            providers = self.capability_registry.providers(capability)
            if not providers:
                logger.debug("No integrated provider for capability %s", capability)
                return DispatchResult(dispatched=False, capability=capability, reason="no_provider")
            tool_name = providers[0].tool_name

        # Preferred path: single fail-closed ToolHub choke point (access check + usage tracking).
        if getattr(self, "tool_hub", None) is not None:
            from core.tool_hub import ToolExecutionError

            try:
                result = self.tool_hub.execute(
                    tool_name,
                    lambda: self._execute_capability(
                        capability=capability,
                        tool_name=tool_name,
                        data=data,
                        user_input=user_input,
                        previous_user=previous_user,
                        previous_intent=previous_intent,
                    ),
                    capability=capability,
                    workflow="interactive",
                )
            except ToolExecutionError as exc:
                return DispatchResult(
                    dispatched=True,
                    output=str(exc),
                    capability=capability,
                    tool_name=tool_name,
                    blocked=True,
                    reason=str(exc),
                )
            if result is not None:
                try:
                    from core.trace_store import emit_trace_step
                    emit_trace_step(
                        "dispatcher",
                        "core/dispatcher.py:CapabilityDispatcher._execute_capability",
                        f"Executed {tool_name}.{capability} ({len(str(result))} chars)",
                        why="Capability passed ToolHub fail-closed gate & executed deterministically",
                        details={"tool": tool_name, "capability": capability, "preview": str(result)[:160]},
                    )
                except Exception as exc:
                    logger.debug("Trace step emit skipped for %s.%s: %s", tool_name, capability, exc)
                return DispatchResult(
                    dispatched=True,
                    output=result,
                    capability=capability,
                    tool_name=tool_name,
                    reason="ok",
                )
            return DispatchResult(
                dispatched=False,
                capability=capability,
                tool_name=tool_name,
                reason="unhandled_by_capability",
            )

        # Fallback path when CapabilityDispatcher is constructed standalone without ToolHub.
        allowed, reason = self.tool_gate.check(tool_name, capability=capability)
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
            return DispatchResult(
                dispatched=True,
                output=f"Execution blocked: {tool_name} ({reason})",
                capability=capability,
                tool_name=tool_name,
                blocked=True,
                reason=str(reason),
            )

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
                try:
                    from core.trace_store import emit_trace_step
                    emit_trace_step(
                        "dispatcher",
                        "core/dispatcher.py:CapabilityDispatcher._execute_capability",
                        f"Executed {tool_name}.{capability} ({len(str(result))} chars)",
                        why="Capability passed ToolGate & executed deterministically",
                        details={"tool": tool_name, "capability": capability, "preview": str(result)[:160]},
                    )
                except Exception as exc:
                    logger.debug("Trace step emit skipped for %s.%s: %s", tool_name, capability, exc)
                return DispatchResult(
                    dispatched=True,
                    output=result,
                    capability=capability,
                    tool_name=tool_name,
                    reason="ok",
                )
            return DispatchResult(
                dispatched=False,
                capability=capability,
                tool_name=tool_name,
                reason="unhandled_by_capability",
            )
        except Exception as exc:
            logger.debug("Dispatch execution failed for %s.%s: %s", tool_name, capability, exc)
            self.integration_manager.record_usage(
                name=tool_name,
                capability=capability,
                workflow="interactive",
                success=False,
            )
            raise

    def dispatch(
        self,
        intent: str | None,
        route: str | None,
        data: dict,
        user_input: str,
        previous_user: str = "",
        previous_intent: str | None = None,
    ) -> tuple[bool, str | None]:
        """Backwards-compatible tuple wrapper around `dispatch_structured()`."""
        res = self.dispatch_structured(
            intent=intent,
            route=route,
            data=data,
            user_input=user_input,
            previous_user=previous_user,
            previous_intent=previous_intent,
        )
        return res.dispatched, res.output

    @staticmethod
    def is_compound(user_input: str) -> bool:
        """Detect whether a user query contains multiple actions joined by conjunctions."""
        s = user_input.lower().strip()
        if not re.search(r"\b(and|then|also)\b", s):
            return False

        parts = re.split(r"\b(?:and|then|also)\b", s, maxsplit=1)
        if len(parts) != 2:
            return False

        p1, p2 = parts[0].strip(), parts[1].strip()
        if not p1 or not p2:
            return False

        action_cues = [
            r"\b(calculate|compute|\d+\s*[\+\-\*\/]\s*\d+)\b",
            r"\b(what\s+time|tell\s+me\s+(?:the\s+)?time|time\s+is\s+it|current\s+time|\btime\b)\b",
            r"\b(what\s+date|date\s+today|today's\s+date|current\s+date|is\s+the\s+date|\bdate\b)\b",
            r"\b(remember|save|store|retain|keep|record)\b",
            r"\b(forget|delete\s+memory|remove\s+from\s+memory)\b",
            r"\b(recall|remind\s+me|what\s+do\s+you\s+remember|what\s+did\s+i\s+save)\b",
            r"\b(what\s+is\s+(?:an?\s+)?(?:esp32|stm32|lora|uart|gpio|pwm)|(?:esp32|stm32|lora)\b)\b",
        ]
        has_cue_1 = any(re.search(cue, p1) for cue in action_cues)
        has_cue_2 = any(re.search(cue, p2) for cue in action_cues)
        return has_cue_1 and has_cue_2

    def _route_part(self, part: str) -> tuple[str | None, str, dict]:
        """Route a compound sub-clause through Canonicalizer or typed RouterResult."""
        canon = getattr(self.baxx, "canonicalizer", None)
        if canon is not None:
            bir = canon.parse(part)
            data = dict(bir.entities) if isinstance(bir.entities, dict) else {}
            data["intent"] = bir.intent
            return bir.intent, bir.route, data
        r_obj = self.baxx.router
        if hasattr(r_obj, "route_structured"):
            rr = r_obj.route_structured(part)
            return rr.intent, rr.route, rr.model_dump()
        r, d = r_obj.route(part)
        intent = d.get("intent") if isinstance(d, dict) else r
        return intent, r, d if isinstance(d, dict) else {}

    def dispatch_compound(self, user_input: str) -> tuple[bool, str | None]:
        """Decompose and execute compound multi-capability queries."""
        # If the prompt asks for reasoning/explanation alongside a tool, hand off to LLM with verified tool context
        if re.search(r"\b(?:explain|why|nuance|representation)\b", user_input or "", re.IGNORECASE):
            return False, None

        parts = re.split(r"\b(?:and|then|also)\b", user_input, maxsplit=1, flags=re.IGNORECASE)
        if len(parts) != 2:
            return False, None

        part1 = parts[0].strip()
        part2 = parts[1].strip()

        # Step 1: classify & dispatch part 1
        int1, r1, d1 = self._route_part(part1)
        ok1, res1 = self.dispatch(intent=int1, route=r1, data=d1, user_input=part1)
        if not ok1 or not res1:
            return False, None

        # Step 2: prepare part 2, propagating result if part 2 refers to prior output
        if re.search(r"\b(that|it|result|the\s+answer)\b", part2, re.IGNORECASE):
            part2 = re.sub(
                r"\bthat\s+as\s+([a-zA-Z0-9_\s]+)",
                rf"\1 is {res1}",
                part2,
                flags=re.IGNORECASE,
            )
            part2 = re.sub(r"\b(that|it)\b", str(res1), part2, flags=re.IGNORECASE)

        int2, r2, d2 = self._route_part(part2)
        ok2, res2 = self.dispatch(intent=int2, route=r2, data=d2, user_input=part2)
        if not ok2:
            return False, None

        if res2 == "Remembered.":
            return True, f"{res1}"

        if res2:
            return True, f"{res1}\n{res2}"
        return True, f"{res1}"

    def dispatch_plan(
        self,
        plan: dict[str, Any],
        user_input: str,
    ) -> tuple[bool, str | None]:
        """Execute a validated schema plan sequentially across its capabilities."""
        capabilities = plan.get("capabilities") or []
        if not capabilities:
            return False, None

        results: list[str] = []
        last_result: str | None = None

        for cap in capabilities:
            hub = getattr(self, "tool_hub", None)
            hub_providers = hub.providers(cap) if hub is not None else []
            if hub_providers:
                tool_name = hub_providers[0].name
            else:
                providers = self.capability_registry.providers(cap)
                if not providers:
                    logger.warning("No provider for planned capability %s", cap)
                    continue
                tool_name = providers[0].tool_name
            allowed, reason = self.tool_gate.check(tool_name)
            if not allowed:
                self.integration_manager.record_usage(
                    name=tool_name,
                    capability=cap,
                    workflow="plan",
                    success=False,
                )
                results.append(f"[{cap}] blocked: {reason}")
                continue

            try:
                sub_input = user_input
                calc_expr = None
                if cap == "calculation":
                    if hasattr(self.baxx, "canonicalizer") and self.baxx.canonicalizer:
                        calc_expr = self.baxx.canonicalizer._canonical_calculation(user_input)
                    if not calc_expr:
                        entities = plan.get("entities") or []
                        calc_expr = " * ".join(entities) if len(entities) == 2 else (entities[0] if entities else None)

                if cap == "memory_write" and last_result is not None:
                    mem_note = re.sub(
                        r"^(?:calculate|compute|what is|tell me)\s+.*?\s+(?:and\s+)?(?:remember|save|store)\s+(?:that\s+as\s+)?",
                        "",
                        user_input,
                        flags=re.I,
                    ).strip()
                    if mem_note:
                        sub_input = f"remember {mem_note}: {last_result}"
                    else:
                        sub_input = f"remember result is {last_result}"

                res = self._execute_capability(
                    capability=cap,
                    tool_name=tool_name,
                    data={"expression": calc_expr} if cap == "calculation" else {},
                    user_input=sub_input,
                )
                if res is not None:
                    last_result = res
                    self.integration_manager.record_usage(
                        name=tool_name,
                        capability=cap,
                        workflow="plan",
                        success=True,
                    )
                    results.append(f"[{cap}] {res}")
            except Exception as exc:
                self.integration_manager.record_usage(
                    name=tool_name,
                    capability=cap,
                    workflow="plan",
                    success=False,
                )
                results.append(f"[{cap}] error: {exc}")

        if results:
            return True, "\n".join(results)
        return False, None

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
            from tools.date_time import compute_date_math, extract_requested_timezone, get_date, get_time
            lower = (user_input or "").lower()
            date_math = compute_date_math(user_input)
            if date_math and (
                "days from" in lower
                or "days before" in lower
                or "days after" in lower
                or "days ago" in lower
                or "days left" in lower
                or "day of the week" in lower
                or extract_requested_timezone(user_input or "") is not None
            ):
                return date_math
            wants_both = (("date" in lower) or ("day" in lower)) and ("time" in lower)
            wants_date = (("date" in lower) or ("day" in lower) or ("today" in lower) or ("year" in lower) or ("month" in lower)) and not wants_both
            if wants_both:
                return f"{get_date()} {get_time()}"
            elif wants_date:
                return get_date()
            else:
                return get_time()

        if capability == "factual_question":
            from core.facts import build_live_capabilities_summary, get_direct_answer, is_capabilities_query, is_live_status_query
            if is_capabilities_query(user_input) or is_live_status_query(user_input):
                return build_live_capabilities_summary(self.baxx, compact=False)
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
            return self.baxx._forget(query, user_input=user_input)

        if capability in ("obsidian_read", "obsidian_write", "obsidian_list"):
            from tools.obsidian import ObsidianVault
            acct_paths = getattr(self.baxx, "account_paths", None)
            vault = ObsidianVault(vault_path=acct_paths.vault_dir) if acct_paths else ObsidianVault()
            if capability == "obsidian_list":
                notes = vault.list_notes()
                if not notes:
                    return "No notes found in Obsidian vault."
                return "Obsidian notes:\n" + "\n".join(f"• {n}" for n in notes)
            elif capability == "obsidian_read":
                note_name = data.get("note") or user_input
                return vault.read_note(note_name)
            elif capability == "obsidian_write":
                note_name = data.get("note", "quick_note.md")
                content = data.get("content", user_input)
                return vault.write_note(note_name, content)

        if capability in ("rag_query", "rag_index"):
            from tools.rag import LocalRAG
            acct_paths = getattr(self.baxx, "account_paths", None)
            rag = LocalRAG(db_path=acct_paths.rag_db) if acct_paths else LocalRAG()
            cur_chat_id = ""
            ct = getattr(self.baxx, "_current_trace", None)
            if isinstance(ct, dict) and ct.get("chat_id"):
                cur_chat_id = str(ct.get("chat_id") or "")
            elif getattr(self.baxx, "_in_web_ui", False) and isinstance(getattr(self.baxx, "_web_chat_meta", None), dict):
                cur_chat_id = str(self.baxx._web_chat_meta.get("chat_id") or "")
            else:
                cs = getattr(self.baxx, "chat_store", None)
                if cs is not None:
                    try:
                        cur_chat_id = str(cs.get_active_chat().get("id") or "")
                    except Exception as exc:
                        logger.debug("Could not resolve active chat id for RAG: %s", exc)
                        cur_chat_id = ""
            if capability == "rag_query":
                q = data.get("query") or user_input
                chunks = rag.query(q, top_k=3, chat_id=cur_chat_id if cur_chat_id else None)
                if not chunks:
                    return "No relevant knowledge found in this chat's attached documents."
                out = [f"Found {len(chunks)} relevant excerpt(s):"]
                for c in chunks:
                    out.append(f"• [{c['title']} | score={c['score']}]: {c['content'][:250]}...")
                return "\n".join(out)
            elif capability == "rag_index":
                default_target = str(acct_paths.vault_dir) if acct_paths else "data/vault"
                target = data.get("path") or default_target
                res = rag.index_directory(target, chat_id=cur_chat_id if cur_chat_id else None)
                return f"Indexed {res['indexed_files']} file(s) ({res['total_chunks']} chunks) from {target}."

        return None

    def _execute_memory_recall(self, user_input: str) -> str:
        return recall_memory_entries(self.baxx, user_input)
