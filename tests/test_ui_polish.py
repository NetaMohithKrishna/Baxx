"""Tests verifying Phase 2 Web UI polish static assets and server route wiring."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "core" / "ui" / "static"


def test_polish_assets_exist_and_are_wired_in_index_and_server():
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "/static/polish.css" in index_html
    assert "/static/polish.js" in index_html

    server_py = (ROOT / "core" / "ui" / "server.py").read_text(encoding="utf-8")
    assert '"/static/polish.css"' in server_py
    assert '"/static/polish.js"' in server_py

    css = (STATIC_DIR / "polish.css").read_text(encoding="utf-8")
    assert '[data-theme="light"]' in css
    assert ':root[data-theme="light"] .msg.user' in css
    assert ':root[data-theme="light"] .md-body h3' in css
    assert ':root[data-theme="light"] .btn.primary' in css
    assert ':root[data-theme="light"] .code-wrap pre' in css
    assert ':root[data-theme="light"] .approval-box' in css
    assert ".baxx-palette" in css
    assert ".baxx-tool-card" in css
    assert ".baxx-stage-pill" in css
    assert ".baxx-copy-code" in css

    js = (STATIC_DIR / "polish.js").read_text(encoding="utf-8")
    assert "baxx-palette-backdrop" in js
    assert "attachCodeCopyButtons" in js
    assert "renderToolCallCard" in js
    assert 'e.key === "Escape"' in js
    assert 'e.key.toLowerCase() === "k"' in js
    assert "baxx-stage-pill" in js
    assert "btn-theme-toggle" in js
    assert "baxx-tone-slider" in js
    assert "applyTone" in js
    assert "TONE_RAMPS" in js
    assert "baxx_ui_tone_" in js
    assert ".baxx-tone-control" in css

    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "window.BaxxUI.renderToolCallCard" in app_js

    sec_py = (ROOT / "core" / "integration" / "security.py").read_text(encoding="utf-8")
    assert "render_approval_prompt(" in sec_py

    th_py = "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((ROOT / "core" / "turn_handler").glob("*.py"))
    )
    assert "render_continuation_cue(" in th_py
    assert "render_turn_footer(" in th_py
