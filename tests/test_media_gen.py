"""Unit tests for lightweight local chart generation (matplotlib Agg)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.media_gen import chart_available, render_chart_png


def test_render_bar_and_line_charts(tmp_path: Path) -> None:
    if not chart_available():
        pytest.skip("optional matplotlib not installed in this environment")

    bar_out = tmp_path / "bar.png"
    res_bar = render_chart_png(
        {"type": "bar", "title": "Bench tok/s", "labels": ["Base", "Cache512", "Draft8"], "values": [13.04, 13.52, 11.56]},
        out_path=bar_out,
    )
    assert res_bar["ok"] is True
    assert bar_out.is_file() and res_bar["bytes"] > 1000

    line_out = tmp_path / "line.png"
    res_line = render_chart_png(
        {"type": "line", "title": "Soak Latency", "values": [11.0, 7.4, 8.9]},
        out_path=line_out,
    )
    assert res_line["ok"] is True
    assert line_out.is_file() and res_line["bytes"] > 1000


def test_render_chart_rejects_empty_values(tmp_path: Path) -> None:
    res = render_chart_png({"type": "bar", "values": []}, out_path=tmp_path / "empty.png")
    assert res["ok"] is False
