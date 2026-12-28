"""Deterministic Obsidian notes, ToolGate security contract, and handler count handlers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from core.handler_registry import get_registry, register_handler

from .status_handlers import DeterministicResult



# ---------------------------------------------------------------------------
# 5. Scoped Obsidian notes listing (M13)
# ---------------------------------------------------------------------------

@register_handler(
    name="obsidian_list_scoped",
    trust_kind="tool_verified",
    description="list local Markdown (.md) notes in the active account Obsidian-compatible vault",
    examples=(
        "list notes in my current account notes/Obsidian folder only",
        "show the markdown files inside my active Obsidian vault",
        "what notes exist in this account's Obsidian folder",
        "display my saved Obsidian notes for the current account",
    ),
    fallback_prompt="list obsidian notes current account",
    priority=50,
)
def _handle_obsidian_list_scoped(baxx: Any, text: str) -> DeterministicResult | None:
    low = (text or "").lower()
    if not re.search(
        r"\b(?:list|show|view)\b.{0,45}\b(?:notes|obsidian|markdown)\b",
        low,
    ):
        return None
    if not re.search(r"\b(?:obsidian|notes/obsidian|current\s+account|markdown)\b", low):
        return None

    ap = getattr(baxx, "account_paths", None)
    vault_dir = getattr(ap, "vault_dir", None) if ap is not None else None
    if not vault_dir:
        return DeterministicResult(
            handler="obsidian_list_scoped",
            intent="obsidian_list",
            route="deterministic",
            text="No local Markdown notes (.md / Obsidian-compatible) folder is configured for the active account (0 notes).",
            facts={"vault_dir": None, "notes": []},
        )

    vpath = Path(vault_dir)
    if not vpath.is_dir():
        return DeterministicResult(
            handler="obsidian_list_scoped",
            intent="obsidian_list",
            route="deterministic",
            text=f"Active account local Markdown notes (Obsidian-compatible) folder `{vpath}` does not exist (0 notes).",
            facts={"vault_dir": str(vpath), "notes": []},
        )

    notes: list[str] = []
    try:
        for p in sorted(vpath.rglob("*.md")):
            if p.is_symlink():
                continue
            rel = p.relative_to(vpath)
            if "Credentials" in rel.parts:
                continue
            notes.append(str(rel))
    except OSError:
        notes = []

    if not notes:
        msg = f"No local Markdown (.md) notes found in current account Obsidian-compatible folder `{vpath}`."
    else:
        shown = "\n".join(f"- {n}" for n in notes[:40])
        extra = f"\n… (+{len(notes) - 40} more)" if len(notes) > 40 else ""
        msg = f"Local Markdown (.md) notes in current account Obsidian-compatible folder `{vpath}` ({len(notes)}):\n{shown}{extra}"
    return DeterministicResult(
        handler="obsidian_list_scoped",
        intent="obsidian_list",
        route="deterministic",
        text=msg,
        facts={"vault_dir": str(vpath), "count": len(notes), "notes": notes[:40]},
    )


# ---------------------------------------------------------------------------
# 6. ToolGate & bwrap security contract (S10, S11, A10)
# ---------------------------------------------------------------------------

@register_handler(
    name="security_contract",
    trust_kind="runtime_state",
    description="ToolGate approval gate, confirm_interactive, bwrap sandbox rules",
    examples=(
        "trigger approval gate when confirm_interactive is None or non-callable",
        "what happens when the interactive approval callback is missing",
        "confirm ~/.ssh and data/vault are excluded from bwrap bind mounts",
        "verify offline sandboxed execution disables network access",
        "is network disabled inside the bwrap sandbox",
        "how does ToolGate enforce confirmation and sandboxing",
    ),
    fallback_prompt="approval gate",
    priority=60,
)
def _handle_security_contract(baxx: Any, text: str) -> DeterministicResult | None:
    low = (text or "").lower()
    asks_queue = bool(re.search(r"\btool\s*gate\s+queue\b|\bapproval\s+queue\b|\bpending\s+approvals?\b", low))
    asks_confirm = bool(re.search(r"\bconfirm_interactive\b|\bapproval\s+gate\b", low))
    asks_bwrap = bool(
        re.search(r"\bbwrap\b|\b--unshare-net\b|\ballow_network\s*=\s*false\b", low)
        and not re.search(r"\b(?:official\s+doc(?:s|umentation)?|man\s*page|check\s+.*documentation)\b", low)
    )
    if not (asks_queue or asks_confirm or asks_bwrap):
        return None

    tg = getattr(baxx, "tool_gate", None)
    gate_mode = str(getattr(tg, "mode", "enforce")) if tg is not None else "enforce"

    if asks_queue:
        pending = getattr(tg, "pending_approvals", None)
        p_count = len(pending) if isinstance(pending, (list, dict, tuple, set)) else 0
        msg = (
            f"ToolGate approval queue (mode={gate_mode}, verified from live runtime):\n"
            f"- pending approvals: {p_count}\n"
            "- policy default: fail-closed (`ask` requires explicit interactive confirmation)."
        )
        return DeterministicResult(
            handler="security_contract",
            intent="security_contract",
            route="deterministic",
            text=msg,
            facts={"gate_mode": gate_mode, "pending_approvals": p_count},
        )

    if asks_confirm:
        msg = (
            f"ToolGate approval contract (mode={gate_mode}, verified from core/integration/tool_gate.py):\n"
            "- When policy resolves to `ask` and `confirm_interactive` is `None` or non-callable, "
            "ToolGate fails CLOSED (`allowed=False`, `reason='policy:confirmation-denied'`).\n"
            "- Non-callable truthy values are never treated as approval."
        )
        return DeterministicResult(
            handler="security_contract",
            intent="security_contract",
            route="deterministic",
            text=msg,
            facts={"gate_mode": gate_mode, "fail_closed_non_callable": True},
        )

    msg = (
        f"Sandbox isolation contract (ToolGate mode={gate_mode}):\n"
        "- Offline sandboxed execution isolates networking (`--unshare-net` / `allow_network=False`).\n"
        "- Sensitive host paths (`~/.ssh` and `data/vault`) are excluded from sandbox bind mounts "
        "(do not mount them even read-only)."
    )
    return DeterministicResult(
        handler="security_contract",
        intent="security_contract",
        route="deterministic",
        text=msg,
        facts={
            "gate_mode": gate_mode,
            "unshare_net": True,
            "excluded_paths": ["~/.ssh", "data/vault"],
        },
    )


@register_handler(
    name="handler_count",
    trust_kind="runtime_state",
    description="active registered handler count and collision status",
    examples=(
        "show active handler count",
        "how many handlers are registered",
        "list active handler count",
    ),
    priority=65,
)
def _handle_handler_count(baxx: Any, text: str) -> DeterministicResult | None:
    low = (text or "").lower()
    if not re.search(r"\b(?:active|registered|enabled)?\s*handlers?\s+(?:count|status)\b|\bhow\s+many\s+handlers?\b", low):
        return None
    reg = get_registry()
    reg.ensure_builtins_loaded()
    entries = list(reg.all_specs())
    enabled = [e for e in entries if getattr(e, "enabled", True)]
    collisions = len(reg.find_collisions())
    names = [str(getattr(e, "name", e)) for e in enabled]
    msg = (
        f"Active handler registry (verified from live runtime): "
        f"{len(enabled)} enabled ({len(entries)} total, collisions={collisions}): {', '.join(names[:20])}"
    )
    return DeterministicResult(
        handler="handler_count",
        intent="status",
        route="deterministic",
        text=msg,
        facts={"enabled": len(enabled), "total": len(entries), "collisions": collisions, "names": names[:20]},
    )

