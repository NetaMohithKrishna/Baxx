"""Human-readable formatting for math_solver MCP JSON outputs."""

from __future__ import annotations

import json
import re

_TRAILING_PROSE_RE = re.compile(
    r"\b(?:explain|explanation|show|steps?|solution|why|how|please|plot|graph|"
    r"derive|derivation|walkthrough|detail(?:ed|s)?|because|from\s+\S+\s+to)\b",
    re.IGNORECASE,
)


def is_clean_math_arg(value: str) -> bool:
    """True when an extracted math expression/equation has no trailing English prose."""
    return bool(value and value.strip()) and not bool(_TRAILING_PROSE_RE.search(value))


def format_math_solver_output(tool_name: str, raw_text: str) -> str:
    """Format raw JSON from `math_solver` into a crisp human-readable answer."""
    text = (raw_text or "").strip()
    if not text.startswith("{"):
        return text
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(data, dict):
        return text

    if "solutions" in data and isinstance(data.get("solutions"), list):
        sols = data["solutions"]
        eqs = data.get("equations") or []
        eq_str = ", ".join(str(e) for e in eqs) if isinstance(eqs, list) and eqs else str(data.get("input") or "").strip()
        if not sols:
            return f"No solutions found ({eq_str})." if eq_str else "No solutions found."
        formatted_sols: list[str] = []
        for s in sols:
            if isinstance(s, dict):
                parts = []
                for var_name, val_obj in s.items():
                    v_txt = val_obj.get("value", {}).get("text") if isinstance(val_obj, dict) and isinstance(val_obj.get("value"), dict) else val_obj
                    parts.append(f"{var_name} = {v_txt}")
                formatted_sols.append(", ".join(parts))
            else:
                formatted_sols.append(str(s))
        prefix = f"Solutions ({eq_str}): " if eq_str else "Solutions: "
        return prefix + ", ".join(formatted_sols)

    if "result" not in data:
        return text

    res = data.get("result")
    res_text = res.get("text") if isinstance(res, dict) else res
    if res_text is None:
        return text
    inp = str(data.get("input") or "").strip()
    var = str(data.get("variable") or "x").strip()
    bounds = data.get("bounds")
    numeric = str(data.get("numeric") or "").strip()

    if tool_name == "integrate_expr" and isinstance(bounds, list) and len(bounds) == 2:
        line = f"∫({inp}) d{var} from {bounds[0]} to {bounds[1]} = {res_text}"
        if numeric and numeric.rstrip("0").rstrip(".") != str(res_text).rstrip("0").rstrip("."):
            line += f" (≈ {numeric})"
        return line
    if tool_name == "integrate_expr":
        return f"∫({inp}) d{var} = {res_text}"
    if tool_name == "differentiate":
        return f"d/d{var}({inp}) = {res_text}"
    if tool_name == "solve_equation":
        return f"Solution ({inp}): {res_text}"
    return f"Result: {res_text}"
