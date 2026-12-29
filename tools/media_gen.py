"""Lightweight local chart & figure generator for Baxx (CPU-only, 0 MB VRAM).

Uses matplotlib's headless Agg backend with structured data specs (no eval/exec).
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from core.config import BASE_DIR

logger = logging.getLogger(__name__)

MEDIA_OUT_DIR = BASE_DIR / "data" / "media_out"


def chart_available() -> bool:
    """Return True if matplotlib is importable in the active environment."""
    try:
        import matplotlib  # type: ignore # noqa: F401
        return True
    except ImportError:
        return False


def render_chart_png(
    spec: dict[str, Any],
    *,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Render a structured chart spec (`line`, `bar`, `scatter`, `pie`) to PNG/SVG.

    Expected keys:
      - `type`: "line" | "bar" | "scatter" | "pie" (default "bar")
      - `title`: str
      - `labels`: list[str] (x-axis / slice labels)
      - `values`: list[float] (single series)
      - `xlabel`, `ylabel`: optional axis labels
      - `theme`: "dark" (default) | "light"
    """
    try:
        import matplotlib  # type: ignore
        matplotlib.use("Agg", force=True)
        import matplotlib.pyplot as plt  # type: ignore
    except ImportError as exc:
        return {"ok": False, "path": "", "error": f"matplotlib unavailable: {exc}"}

    chart_type = str(spec.get("type") or "bar").strip().lower()
    title = str(spec.get("title") or "Baxx Chart").strip()
    labels = [str(x) for x in (spec.get("labels") or [])]
    values = [float(v) for v in (spec.get("values") or [])]
    if not values:
        return {"ok": False, "path": "", "error": "Chart requires non-empty 'values'."}
    if not labels or len(labels) != len(values):
        labels = [str(i + 1) for i in range(len(values))]

    dark = str(spec.get("theme") or "dark").strip().lower() != "light"
    bg = "#0f172a" if dark else "#ffffff"
    fg = "#e2e8f0" if dark else "#0f172a"
    accent = "#38bdf8" if dark else "#0284c7"

    MEDIA_OUT_DIR.mkdir(parents=True, exist_ok=True)
    target = Path(out_path) if out_path else (MEDIA_OUT_DIR / f"chart_{int(time.time() * 1000)}.png")
    target.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=140)
    fig.patch.set_facecolor(bg)
    ax.set_facecolor(bg)

    if chart_type == "line":
        ax.plot(labels, values, color=accent, marker="o", linewidth=2.2)
    elif chart_type == "scatter":
        ax.scatter(range(len(values)), values, color=accent, s=55)
        ax.set_xticks(range(len(labels)))
        ax.set_xticklabels(labels)
    elif chart_type == "pie":
        ax.pie(values, labels=labels, autopct="%1.1f%%", textprops={"color": fg})
    else:
        ax.bar(labels, values, color=accent, edgecolor=fg, linewidth=0.4)

    ax.set_title(title, color=fg, fontsize=13, pad=12)
    if chart_type != "pie":
        if spec.get("xlabel"):
            ax.set_xlabel(str(spec["xlabel"]), color=fg)
        if spec.get("ylabel"):
            ax.set_ylabel(str(spec["ylabel"]), color=fg)
        ax.tick_params(colors=fg)
        ax.grid(axis="y", color="#334155" if dark else "#cbd5e1", linestyle="--", linewidth=0.6, alpha=0.6)
        for spine in ax.spines.values():
            spine.set_color("#475569" if dark else "#94a3b8")

    fig.tight_layout()
    fig.savefig(target, facecolor=bg)
    plt.close(fig)
    return {"ok": True, "path": str(target), "type": chart_type, "bytes": target.stat().st_size}
