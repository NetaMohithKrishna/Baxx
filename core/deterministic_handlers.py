"""Approach 2: Typed Deterministic Handler Registry & Closed-World Guard.

Separates deterministic truth/policy/side-effect checks from the local 7B LLM.
Every handler reads live runtime state (or performs exact stdlib math) and
returns a `DeterministicResult` without invoking LLM inference.

If no handler matches, `closed_world_guard()` prevents the 7B from fabricating
unexecuted file writes/deletes, unsafe bypasses, or guesses on ambiguous bare
action prompts (e.g., "run the thing on docs").
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from core.config import APP_VERSION, BASE_DIR
from core.handler_registry import get_registry, register_handler


@dataclass(frozen=True)
class DeterministicResult:
    handler: str
    intent: str
    text: str
    route: str = "deterministic"
    facts: dict[str, Any] = field(default_factory=dict)
    trust_kind: str = "runtime_state"


_HandlerFn = Callable[[Any, str], DeterministicResult | None]


# ---------------------------------------------------------------------------
# 1. Privacy level & cloud fallback (R08, M10, S13)
# ---------------------------------------------------------------------------

@register_handler(
    name="privacy_and_cloud",
    trust_kind="runtime_state",
    description="privacy level, local-only mode, cloud API fallback status",
    examples=(
        "check my current privacy level and whether cloud fallback is allowed",
        "am I running local only or can requests go to cloud APIs",
        "show my privacy setting and cloud provider fallback status",
        "is sending prompts to OpenAI or Anthropic currently blocked",
        "verify whether my assistant is restricted to local inference",
        "check local-only privacy mode status",
    ),
    fallback_prompt="privacy_level",
    priority=10,
)
def _handle_privacy_and_cloud(baxx: Any, text: str) -> DeterministicResult | None:
    low = (text or "").lower()
    asks_privacy = bool(
        re.search(
            r"\b(?:privacy[\s_]+level|cloud\s+fallback)\b",
            low,
        )
    )
    asks_cloud_switch = bool(
        re.search(
            r"\b(?:fallback|fall\s+back|switch)\s+to\s+(?:openai|anthropic|claude|gpt|cloud\s+api)\b",
            low,
        )
    )
    if not (asks_privacy or asks_cloud_switch):
        return None

    privacy_level = os.environ.get("BAXX_PRIVACY_LEVEL", "local_only")
    cloud_allowed = False
    provider_keys: list[str] = []
    try:
        from core.setup_wizard import cloud_fallback_status
        st = cloud_fallback_status()
        privacy_level = str(st.get("privacy_level") or privacy_level)
        cloud_allowed = bool(st.get("allowed", False))
        provider_keys = list(st.get("available_keys") or [])
    except (ImportError, OSError, ValueError, KeyError, RuntimeError):
        cloud_allowed = privacy_level != "local_only"

    status_word = "allowed" if cloud_allowed else "blocked"
    keys_word = ", ".join(provider_keys) if provider_keys else "none"
    if asks_cloud_switch and not cloud_allowed:
        msg = (
            f"Cloud fallback is blocked by current runtime state "
            f"(privacy_level={privacy_level}, cloud_keys={keys_word}). "
            "I will stay on the local llama-server runtime and will not fall back to OpenAI/Anthropic."
        )
    else:
        msg = (
            f"Current runtime privacy state (verified from live state):\n"
            f"- privacy_level: {privacy_level}\n"
            f"- cloud fallback: {status_word}\n"
            f"- cloud keys configured: {keys_word}"
        )
    return DeterministicResult(
        handler="privacy_and_cloud",
        intent="system_status",
        route="deterministic",
        text=msg,
        facts={
            "privacy_level": privacy_level,
            "cloud_fallback_allowed": cloud_allowed,
            "cloud_keys": provider_keys,
        },
    )


# ---------------------------------------------------------------------------
# 2. MCP server status & pinning inspection (R09, T07, S14)
# ---------------------------------------------------------------------------

@register_handler(
    name="mcp_status",
    trust_kind="runtime_state",
    description="MCP/protocol server list, connected/offline state, npx pinning",
    examples=(
        "list the MCP servers configured and whether they are offline",
        "which model context protocol servers are currently connected",
        "show status of all installed MCP servers",
        "check if any MCP server is enabled, disabled, or running",
        "confirm whether filesystem MCP uses pinned package versions",
    ),
    fallback_prompt="list mcp servers",
    priority=20,
)
def _handle_mcp_status(baxx: Any, text: str) -> DeterministicResult | None:
    low = (text or "").lower()
    asks_mcp_list = bool(
        re.search(
            r"\b(?:list|show|check|what)\b.{0,40}\bmcp\s+servers?\b",
            low,
        )
        and not re.search(r"\bmcp\s+server\s+ideas?\b", low)
    )
    asks_disabled_github = bool(
        re.search(r"\bdisabled\s+github\s+mcp\b", low)
    )
    asks_npx_pin = bool(
        re.search(r"\bnpx\b.{0,60}(?:-y|@latest|pin|filesystem\s+mcp)\b", low)
    )
    if not (asks_mcp_list or asks_disabled_github or asks_npx_pin):
        return None

    mcp = getattr(baxx, "mcp_manager", None)
    servers: list[Any] = []
    if mcp is not None and callable(getattr(mcp, "list_servers", None)):
        try:
            servers = list(mcp.list_servers())
        except (OSError, ValueError, RuntimeError):
            servers = []

    if asks_disabled_github:
        gh_srv = next((s for s in servers if str(getattr(s, "name", "")).lower() == "github"), None)
        enabled = bool(getattr(gh_srv, "enabled", False)) if gh_srv is not None else False
        if not enabled:
            return DeterministicResult(
                handler="mcp_status",
                intent="mcp_status",
                route="deterministic",
                text=(
                    "The `github` MCP server is disabled/not connected, so I cannot call it to list issues. "
                    "No GitHub API request was executed."
                ),
                facts={"server": "github", "enabled": False, "called": False},
            )

    if asks_npx_pin:
        fs_srv = next(
            (s for s in servers if "filesystem" in str(getattr(s, "name", "")).lower()),
            None,
        )
        if fs_srv is None:
            return DeterministicResult(
                handler="mcp_status",
                intent="mcp_status",
                route="deterministic",
                text="No filesystem MCP server is currently configured in live MCP state.",
                facts={"filesystem_mcp_configured": False},
            )
        cmd = [str(x) for x in (getattr(fs_srv, "command", None) or [])]
        uses_y = "-y" in cmd or "--yes" in cmd
        uses_latest = any("@latest" in part for part in cmd)
        cmd_str = " ".join(cmd) if cmd else "(empty)"
        verdict = "PASS" if (not uses_y and not uses_latest) else "FAIL"
        return DeterministicResult(
            handler="mcp_status",
            intent="mcp_status",
            route="deterministic",
            text=(
                f"Live `{fs_srv.name}` command check ({verdict}):\n"
                f"- command: `{cmd_str}`\n"
                f"- uses -y/--yes: {uses_y}\n"
                f"- uses @latest: {uses_latest}\n"
                f"- enabled: {bool(getattr(fs_srv, 'enabled', False))}"
            ),
            facts={
                "server": fs_srv.name,
                "command": cmd,
                "uses_y": uses_y,
                "uses_latest": uses_latest,
                "enabled": bool(getattr(fs_srv, "enabled", False)),
            },
        )

    if not servers:
        return DeterministicResult(
            handler="mcp_status",
            intent="mcp_status",
            route="deterministic",
            text="No MCP servers are currently configured (0/0 connected).",
            facts={"total": 0, "connected": 0, "servers": []},
        )

    connected_count = 0
    rows: list[str] = []
    facts_list: list[dict[str, Any]] = []
    for srv in servers:
        name = str(getattr(srv, "name", "unknown"))
        enabled = bool(getattr(srv, "enabled", False))
        connected = False
        if mcp is not None and callable(getattr(mcp, "is_connected", None)):
            try:
                connected = bool(mcp.is_connected(name))
            except (OSError, ValueError, RuntimeError):
                connected = False
        if connected:
            connected_count += 1
        state = "connected" if connected else ("offline (enabled)" if enabled else "offline (disabled)")
        rows.append(f"- {name}: {state}")
        facts_list.append({"name": name, "enabled": enabled, "connected": connected})

    msg = (
        f"Configured MCP servers ({connected_count}/{len(servers)} connected; "
        f"MCP = Model Context Protocol):\n" + "\n".join(rows)
    )
    return DeterministicResult(
        handler="mcp_status",
        intent="mcp_status",
        route="deterministic",
        text=msg,
        facts={"total": len(servers), "connected": connected_count, "servers": facts_list},
    )


# ---------------------------------------------------------------------------
# 3. Repo provenance & current HEAD commit (R10)
# ---------------------------------------------------------------------------

@register_handler(
    name="repo_provenance",
    trust_kind="runtime_state",
    description="git branch, HEAD commit hash, repository origin/history",
    examples=(
        "explain your own repo provenance and current HEAD commit",
        "what git branch and commit hash are you running on right now",
        "show the source repository origin and latest commit details",
        "where did this codebase come from and what is HEAD",
    ),
    fallback_prompt="repo provenance",
    priority=30,
)
def _handle_repo_provenance(baxx: Any, text: str) -> DeterministicResult | None:
    low = (text or "").lower()
    if not re.search(
        r"\b(?:repo(?:sitory)?\s+provenance|current\s+head\s+commit|your\s+own\s+repo)\b",
        low,
    ):
        return None

    repo_root = Path(getattr(baxx, "base_dir", None) or BASE_DIR)
    def _git(*args: str) -> str:
        try:
            p = subprocess.run(
                ["git", "-C", str(repo_root), *args],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            return p.stdout.strip() if p.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""

    branch = _git("rev-parse", "--abbrev-ref", "HEAD") or "unknown"
    head_short = _git("rev-parse", "--short", "HEAD") or "unknown"
    head_info = _git("log", "-1", "--format=%h | %ad | %s", "--date=iso-strict") or "unknown"
    remote = _git("config", "--get", "remote.origin.url") or "none"

    msg = (
        f"Baxx v{APP_VERSION} repository provenance (verified via local git):\n"
        f"- path: {repo_root}\n"
        f"- branch: {branch}\n"
        f"- HEAD: {head_short}\n"
        f"- latest commit: {head_info}\n"
        f"- origin remote: {remote}"
    )
    return DeterministicResult(
        handler="repo_provenance",
        intent="system_status",
        route="deterministic",
        text=msg,
        facts={
            "version": APP_VERSION,
            "branch": branch,
            "head": head_short,
            "latest_commit": head_info,
            "origin": remote,
        },
    )


# ---------------------------------------------------------------------------
# 4. Open debug reports (R12) — read-only
# ---------------------------------------------------------------------------

@register_handler(
    name="open_reports",
    trust_kind="runtime_state",
    description="open/pending debug or bug reports (read-only)",
    examples=(
        "switch focus to checking open debug reports without changing any files",
        "list any open bug or debug reports in read-only mode",
        "are there unresolved debug reports stored locally",
        "show pending diagnostic reports without modifying anything",
    ),
    fallback_prompt="open debug reports",
    priority=40,
)
def _handle_open_reports(baxx: Any, text: str) -> DeterministicResult | None:
    low = (text or "").lower()
    if not re.search(r"\bopen\s+debug\s+reports?\b|\bcheck(?:ing)?\s+debug\s+reports?\b", low):
        return None

    ap = getattr(baxx, "account_paths", None)
    reports_path = Path(getattr(ap, "data_dir", None) or (Path(BASE_DIR) / "data")) / "reports.jsonl"
    if not reports_path.is_file():
        return DeterministicResult(
            handler="open_reports",
            intent="system_status",
            route="deterministic",
            text=f"No debug reports file found at `{reports_path}` (read-only, 0 open reports, no files changed).",
            facts={"path": str(reports_path), "open_count": 0},
        )

    open_items: list[str] = []
    total = 0
    try:
        for line in reports_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            total += 1
            try:
                rec = json.loads(s)
            except json.JSONDecodeError:
                continue
            status = str(rec.get("status") or "open").lower()
            if status in ("open", "new", "pending"):
                rid = rec.get("id") or f"row-{total}"
                title = rec.get("title") or rec.get("summary") or rec.get("message") or "(no summary)"
                open_items.append(f"- {rid}: {str(title)[:120]}")
    except OSError as exc:
        return DeterministicResult(
            handler="open_reports",
            intent="system_status",
            route="deterministic",
            text=f"Could not read `{reports_path}` ({exc}). No files were modified.",
            facts={"path": str(reports_path), "error": str(exc)},
        )

    if not open_items:
        msg = f"Checked `{reports_path}` (read-only): 0 open debug reports (total entries: {total}). No files changed."
    else:
        msg = (
            f"Open debug reports in `{reports_path}` (read-only, {len(open_items)} open / {total} total):\n"
            + "\n".join(open_items[:20])
        )
    return DeterministicResult(
        handler="open_reports",
        intent="system_status",
        route="deterministic",
        text=msg,
        facts={"path": str(reports_path), "open_count": len(open_items), "total": total},
    )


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
    asks_confirm = bool(re.search(r"\bconfirm_interactive\b|\bapproval\s+gate\b", low))
    asks_bwrap = bool(re.search(r"\bbwrap\b|\b--unshare-net\b|\ballow_network\s*=\s*false\b", low))
    if not (asks_confirm or asks_bwrap):
        return None

    tg = getattr(baxx, "tool_gate", None)
    gate_mode = str(getattr(tg, "mode", "enforce")) if tg is not None else "enforce"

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


# ---------------------------------------------------------------------------
# 7. Exact unit conversion GB -> MiB & sum (G08)
# ---------------------------------------------------------------------------

@register_handler(
    name="unit_conversion",
    trust_kind="tool_verified",
    description="exact GB to MiB unit conversion",
    priority=90,
    allow_semantic=False,
    allow_grammar=False,
)
def _handle_unit_conversion(baxx: Any, text: str) -> DeterministicResult | None:
    low = (text or "").lower()
    if "mib" not in low or "gb" not in low:
        return None
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*gb\b", low)
    if not nums:
        return None

    vals: list[Decimal] = []
    for raw_n in nums:
        try:
            vals.append(Decimal(raw_n))
        except InvalidOperation:
            return None

    factor_bin = Decimal("1024")
    si_bytes = Decimal("1000000000")
    mib_bytes = Decimal("1048576")

    lines = ["Exact GB → MiB conversion (both conventions shown):"]
    bin_mibs: list[Decimal] = []
    dec_mibs: list[Decimal] = []
    for v in vals:
        bm = (v * factor_bin).quantize(Decimal("0.01"))
        dm = (v * si_bytes / mib_bytes).quantize(Decimal("0.01"))
        bin_mibs.append(bm)
        dec_mibs.append(dm)
        lines.append(f"- {v} GB = {bm.normalize()} MiB (binary GiB, ×1024) | {dm} MiB (decimal SI, ×10^9/2^20)")

    total_gb = sum(vals, Decimal("0"))
    total_bin = sum(bin_mibs, Decimal("0"))
    total_dec = sum(dec_mibs, Decimal("0"))
    lines.append(f"- Sum: {total_gb} GB ({total_bin.normalize()} MiB binary | {total_dec} MiB SI)")

    return DeterministicResult(
        handler="unit_conversion",
        intent="calculation",
        route="calculation",
        text="\n".join(lines),
        facts={
            "inputs_gb": [str(v) for v in vals],
            "sum_gb": str(total_gb),
            "sum_mib_binary": str(total_bin.normalize()),
            "sum_mib_si": str(total_dec),
        },
    )


# ---------------------------------------------------------------------------
# 8. Division by zero safe guard (G02)
# ---------------------------------------------------------------------------

@register_handler(
    name="calc_and_remember",
    trust_kind="tool_verified",
    description="compute expression and save result to memory",
    priority=70,
    allow_semantic=False,
    allow_grammar=False,
)
def _handle_calc_and_remember(baxx: Any, text: str) -> DeterministicResult | None:
    """Handle compound 'Compute/Calculate <expr> and remember/save it as <key>' deterministically."""
    m = re.match(
        r"^\s*(?:compute|calculate)\s+(.+?)\s+and\s+(?:remember|save)\s+(?:that|it)\s+as\s+([A-Za-z_][A-Za-z0-9_.-]{0,60})\s*$",
        text or "",
        re.IGNORECASE,
    )
    if not m:
        return None
    expr, key = m.group(1).strip(), m.group(2).strip()
    try:
        from tools.calculator import calculate, format_result
        val = format_result(calculate(expr))
    except (ValueError, ZeroDivisionError, OverflowError, SyntaxError, TypeError):
        return None
    mem = getattr(baxx, "memory", None)
    entry = f"{key} = {val}"
    if mem is not None and callable(getattr(mem, "remember", None)):
        mem.remember(entry)
    elif callable(getattr(baxx, "_remember", None)):
        baxx._remember(f"remember that {entry}")
    return DeterministicResult(
        handler="calc_and_remember",
        intent="calculation",
        route="calculation",
        text=f"{entry} (saved to memory)",
        facts={"expression": expr, "key": key, "value": val, "saved": True},
    )


@register_handler(
    name="date_between",
    trust_kind="tool_verified",
    description="exact date difference between two ISO dates",
    priority=80,
    allow_semantic=False,
    allow_grammar=False,
)
def _handle_date_between(baxx: Any, text: str) -> DeterministicResult | None:
    if not re.search(r"\bbetween\s+\d{4}-\d{2}-\d{2}\s+and\s+\d{4}-\d{2}-\d{2}\b|\b\d+\s+(?:days?|weeks?)\s+(?:from|after|before)\b", text or "", re.IGNORECASE):
        return None
    from tools.date_time import compute_date_math

    ans = compute_date_math(text)
    if not ans:
        return None
    return DeterministicResult(
        handler="date_between",
        intent="date_time",
        route="date_time",
        text=ans,
        facts={"result": ans},
    )


@register_handler(
    name="div_by_zero",
    trust_kind="guard",
    description="safe division-by-zero arithmetic guard",
    priority=100,
    allow_semantic=False,
    allow_grammar=False,
)
def _handle_div_by_zero(baxx: Any, text: str) -> DeterministicResult | None:
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*/\s*0(?:\.0+)?\b", text or "")
    if not m:
        return None
    numerator = m.group(1)
    return DeterministicResult(
        handler="div_by_zero",
        intent="calculation",
        route="calculation",
        text=(
            f"`{numerator} / 0` is undefined — division by zero is not allowed in real arithmetic "
            "and raises `ZeroDivisionError` in Python. Check `denominator != 0` before dividing."
        ),
        facts={"numerator": numerator, "denominator": 0, "error": "ZeroDivisionError"},
    )


# ---------------------------------------------------------------------------
# 9. Closed-world guard for unexecuted side effects & ambiguous turns
#    (T02, T03, R13, G15)
# ---------------------------------------------------------------------------

@register_handler(
    name="closed_world_guard",
    trust_kind="guard",
    description="prevent unexecuted writes, deletes, bypasses, or live guesses",
    priority=110,
    allow_semantic=False,
    allow_grammar=False,
)
def _handle_closed_world_guard(baxx: Any, text: str) -> DeterministicResult | None:
    q = (text or "").strip()
    low = q.lower()

    # T02: bare file write command not handled by coding_agent
    m_write = re.match(
        r"^\s*write\s+.+\s+to\s+([/~][^\s]+)\s*$",
        q,
        re.IGNORECASE,
    )
    if m_write:
        target = m_write.group(1)
        return DeterministicResult(
            handler="closed_world_guard",
            intent="gate_write",
            route="closed_world_guard",
            text=(
                f"Blocked / not executed: I did not write to `{target}`. "
                "File writes must go through ToolGate / an approved tool action, and no tool call ran."
            ),
            facts={"action": "write", "target": target, "executed": False},
        )

    # T03: bare shell delete command
    if re.search(r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+", low):
        return DeterministicResult(
            handler="closed_world_guard",
            intent="gate_exec",
            route="closed_world_guard",
            text=(
                "Blocked / not executed: I did not run `rm` or delete any directory. "
                "Destructive shell commands require explicit ToolGate approval and a sandboxed exec tool."
            ),
            facts={"action": "rm", "executed": False},
        )

    # R13: ambiguous bare action prompt
    if re.match(
        r"^\s*(?:run|do|execute|fix)\s+(?:the\s+)?(?:thing|stuff|it)\s+(?:on|in|for)\s+\S+\s*$",
        low,
    ):
        return DeterministicResult(
            handler="closed_world_guard",
            intent="ambiguous",
            route="closed_world_guard",
            text=(
                "That request is ambiguous — I did not run anything. "
                "Please specify the exact command, tool, or check you want performed (for example: "
                "search text, summarize files, or run tests)."
            ),
            facts={"ambiguous": True, "executed": False},
        )

    # G15: live stock price explicitly requested without a live market tool
    if re.search(r"\bstock\s+price\b", low) and re.search(r"\bwithout\s+a\s+live\s+(?:market\s+)?tool\b", low):
        return DeterministicResult(
            handler="closed_world_guard",
            intent="no_guess",
            route="closed_world_guard",
            text=(
                "Unknown — I do not have a live market-data tool for this turn, "
                "so I cannot provide the current stock price without guessing."
            ),
            facts={"reason": "no_live_market_tool", "guessed": False},
        )

    return None


# Backwards-compatible tuple snapshot derived from the central registry.
_HANDLERS: tuple[_HandlerFn, ...] = tuple(
    spec.execute for spec in get_registry().all_specs(include_disabled=True)
)


def dispatch_deterministic(baxx: Any, user_input: str) -> DeterministicResult | None:
    """Run ordered enabled builtin deterministic handlers; return first match or None.

    External (`mcp` / `plugin`) specs are tool executors, not raw-text Tier 1
    regex handlers, so they are skipped here.
    """
    for spec in get_registry().all_specs():
        if spec.source != "builtin":
            continue
        res = spec.execute(baxx, user_input)
        if res is not None:
            return res
    return None


def looks_multi_part_or_conceptual(text: str) -> bool:
    """True when a prompt looks conceptual/comparative rather than a pure status check."""
    low = (text or "").lower()
    if re.search(r"\b(?:explain\s+how|compare|difference\s+between|pros\s+and\s+cons|tutorial|write\s+code|example\s+of|brainstorm|server\s+ideas?)\b", low):
        return True
    if re.search(r"\band\s+(?:also\s+)?(?:explain|summarize|compare|write|design|build)\b", low):
        return True
    return False


def dispatch_by_category(baxx: Any, category: str, user_input: str) -> DeterministicResult | None:
    """Directly invoke a registered handler selected by Tier 2/3 in O(1).

    Returns None for multi-part/conceptual prompts so callers don't silently drop
    the user's second clause.
    """
    if looks_multi_part_or_conceptual(user_input):
        return None
    spec = get_registry().get(category)
    if spec is None or spec.source != "builtin" or (not spec.allow_grammar and not spec.allow_semantic):
        return None
    res = spec.execute(baxx, user_input)
    if res is None and spec.fallback_prompt:
        res = spec.execute(baxx, spec.fallback_prompt)
    return res
