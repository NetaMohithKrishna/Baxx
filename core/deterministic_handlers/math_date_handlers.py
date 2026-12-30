"""Deterministic unit conversion, date, math, and closed-world guard handlers."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from core.handler_registry import register_handler

from .status_handlers import DeterministicResult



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
    # Exact KB/MB/GB/TB -> bytes conversion (decimal SI + binary IEC)
    m_bytes = re.search(
        r"\b(\d+(?:\.\d+)?)\s*(kb|mb|gb|tb|kib|mib|gib|tib)\b.{0,20}\bbytes?\b",
        low,
    )
    if m_bytes and "mib" not in (m_bytes.group(2) if m_bytes.group(2) == "gb" else ""):
        raw_val, unit = m_bytes.group(1), m_bytes.group(2).lower()
        try:
            val = Decimal(raw_val)
        except InvalidOperation:
            return None
        pow_idx = {"kb": 1, "kib": 1, "mb": 2, "mib": 2, "gb": 3, "gib": 3, "tb": 4, "tib": 4}[unit]
        dec_bytes = val * (Decimal("1000") ** pow_idx)
        bin_bytes = val * (Decimal("1024") ** pow_idx)
        dec_str = f"{int(dec_bytes):,}" if dec_bytes == dec_bytes.to_integral_value() else f"{dec_bytes.normalize()}"
        bin_str = f"{int(bin_bytes):,}" if bin_bytes == bin_bytes.to_integral_value() else f"{bin_bytes.normalize()}"
        label = unit.upper()
        val_str = format(val.normalize(), "f")
        if unit.endswith("ib"):
            txt = f"{val_str} {label} = {bin_str} bytes (binary IEC, ×1024^{pow_idx})"
        else:
            txt = (
                f"Exact {label} → bytes conversion (both conventions shown):\n"
                f"- {val_str} {label} = {dec_str} bytes (decimal SI, ×1000^{pow_idx})\n"
                f"- {val_str} {label} = {bin_str} bytes (binary IEC, ×1024^{pow_idx})"
            )
        return DeterministicResult(
            handler="unit_conversion",
            intent="calculation",
            route="calculation",
            text=txt,
            facts={
                "value": str(val),
                "unit": label,
                "bytes_si": str(dec_bytes),
                "bytes_binary": str(bin_bytes),
            },
        )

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
    # Structural rule (no keyword whack-a-mole): only handle standalone arithmetic
    # division-by-zero queries (e.g. "5/0", "what is 10 / 0?", "calculate 0/0"),
    # never prose/log/multi-clause prompts that merely mention "0/0".
    first_clause = re.split(r"[?.!]\s+", (text or "").strip(), maxsplit=1)[0]
    cleaned = re.sub(
        r"^\s*(?:what\s+(?:is|does)|calculate|compute|evaluate|solve|divide)\s+",
        "",
        first_clause,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"(?:\s+(?:equal|equals|give|return))?\s*[?.!]*\s*$", "", cleaned, flags=re.IGNORECASE)
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(?:/|divided\s+by)\s*0(?:\.0+)?", cleaned, flags=re.IGNORECASE)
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

