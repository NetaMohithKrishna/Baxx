"""Register built-in tools into the integration registry.

Idempotent. Handles any FSM state, including resuming from APPROVED.
Persists to data/integrations/registry.json.

Run:
    ./.venv-trial/bin/python scripts/register_builtins.py
"""

from __future__ import annotations

import inspect
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger("register_builtins")

CAPABILITIES = {
    "calculator": ["calculation"],
    "date_time": ["date_time"],
    "memory": ["memory_recall", "memory_write", "memory_delete"],
    "facts": ["factual_question"],
    "obsidian": ["obsidian_read", "obsidian_write", "obsidian_list"],
    "rag": ["rag_query", "rag_index"],
}


def _state_of(record):
    state = getattr(record, "state", None)
    return getattr(state, "value", state)


def _call_mark_integrated(registry, tool):
    """Call mark_integrated with whatever args it needs."""
    sig = inspect.signature(registry.mark_integrated)
    params = [p for p in sig.parameters.values()
              if p.name != "self" and p.default is inspect.Parameter.empty]
    if len(params) == 1:
        return registry.mark_integrated(tool)
    raise RuntimeError(
        f"Unexpected mark_integrated signature: {sig}. "
        f"Required args: {[p.name for p in params]}"
    )


def _advance_to_integrated(manager, tool, caps):
    from core.integration.models import IntegrationState as IS

    record = manager.registry.get(tool)
    if record is None:
        manager.discover(name=tool, description=f"Built-in {tool} tool")
        record = manager.registry.get(tool)

    state = record.state

    if state in (IS.DISCOVERED, IS.EVIDENCE_FOUND, IS.PROPOSED):
        manager.proposal(tool)
        record = manager.registry.get(tool)
        state = record.state

    if state == IS.AWAITING_APPROVAL:
        manager.approve(tool, capabilities=caps)
        record = manager.registry.get(tool)
        state = record.state

    if state == IS.APPROVED:
        _call_mark_integrated(manager.registry, tool)
        record = manager.registry.get(tool)
        state = record.state

    if state != IS.INTEGRATED:
        raise RuntimeError(
            f"{tool}: ended in state {_state_of(record)!r}, not INTEGRATED"
        )
    return record


def main() -> int:
    from core.integration.manager import IntegrationManager

    manager = IntegrationManager()
    failed = 0

    for tool, caps in CAPABILITIES.items():
        try:
            if manager.is_integrated(tool):
                logger.info("%-12s already INTEGRATED", tool)
                continue

            before = _state_of(manager.registry.get(tool)) if manager.registry.get(tool) else "missing"
            record = _advance_to_integrated(manager, tool, caps)
            logger.info("%-12s %s -> %s", tool, before, _state_of(record))
        except Exception as exc:
            logger.error("%-12s FAILED: %s", tool, exc)
            failed += 1

    print()
    print("=== final registry state ===")
    for tool in CAPABILITIES:
        rec = manager.registry.get(tool)
        print(f"  {tool:12s} state={_state_of(rec)!r:14s} integrated={manager.is_integrated(tool)}")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
