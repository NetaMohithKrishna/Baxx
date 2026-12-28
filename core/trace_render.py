"""Markdown renderer for persisted Baxx turn traces."""

from __future__ import annotations

import json
from typing import Any

from core.config import APP_NAME, APP_VERSION


def render_trace_markdown(turn: dict[str, Any]) -> str:
    """Format a turn trace into an archival Markdown debugging document."""
    ver = turn.get("version") or {}
    acct = turn.get("account") or {}
    prof = turn.get("profile") or {}
    tel = turn.get("telemetry") or {}
    steps = turn.get("steps") or []

    apis_used = sorted({
        str((s.get("details") or {}).get("api") or "")
        for s in steps
        if s.get("stage") == "web_api" and (s.get("details") or {}).get("api")
    })
    browser_actions = [
        str(s.get("action") or "")
        for s in steps
        if s.get("stage") == "browser"
    ]
    searches = [
        str((s.get("details") or {}).get("query") or s.get("action") or "")
        for s in steps
        if s.get("stage") == "web_search"
    ]

    lines = [
        f"# Baxx Execution Trace: {turn.get('trace_id', '')}",
        "",
        "## Session, Chat, Version & Profile",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Chat Name | {turn.get('chat_title') or 'New Chat'} |",
        f"| Chat ID | `{turn.get('chat_id') or '-'}` |",
        f"| Timestamp (Local) | `{turn.get('timestamp_local') or ''}` |",
        f"| Timestamp (UTC) | `{turn.get('timestamp_utc') or ''}` |",
        f"| Baxx Version | `{ver.get('app_name', APP_NAME)} {ver.get('app_version', APP_VERSION)}` (`{ver.get('git_branch', '-')}` @ `{ver.get('git_commit', '-')}`) |",
        f"| Python / Platform | `{ver.get('python', '-')}` / `{ver.get('platform', '-')}` |",
        f"| Account | `{acct.get('name', 'Account 1')} ({acct.get('id', 'account_1')})` (general_only={acct.get('general_only', False)}) |",
        f"| Privacy Level | `{prof.get('privacy_level', 'local_only')}` |",
        f"| User Persona Profile | `{json.dumps(prof.get('persona') or {}, ensure_ascii=False)}` |",
        f"| Browser Profile | `ready={prof.get('browser_ready', False)}, engine={prof.get('preferred_engine', '-')}, watch={prof.get('watch_mode', 'auto')} (headless={prof.get('effective_headless', True)}), ui={prof.get('ui_browser', '-')}` |",
        f"| Active MCP / Web APIs | `{prof.get('mcp_count', 0)} MCP pack(s)` / `{prof.get('enabled_apis_count', 0)} enabled API(s)` |",
        f"| Route / Intent | `{turn.get('route') or '-'}` / `{turn.get('intent') or '-'}` |",
        f"| Duration / Status | `{turn.get('duration_ms', 0)} ms` / `{turn.get('status', 'done')}` |",
        "",
        "## User Prompt",
        "",
        "```text",
        str(turn.get("prompt") or ""),
        "```",
        "",
    ]

    if apis_used or searches or browser_actions:
        lines.extend([
            "## External Tools Summary",
            f"- **APIs Called**: {', '.join(f'`{a}`' for a in apis_used) if apis_used else 'none'}",
            f"- **Searches Run**: {len(searches)}",
            f"- **Browser Actions**: {len(browser_actions)}",
            "",
        ])

    lines.extend([
        f"## Intermediate Code Blocks & Decisions ({len(steps)} steps)",
        "",
    ])
    for idx, s in enumerate(steps, 1):
        lines.append(
            f"### {idx}. `+{s.get('elapsed_ms', 0)} ms` [{s.get('stage', '')}] `{s.get('block', '')}`"
        )
        lines.append(f"- **Action**: {s.get('action', '')}")
        if s.get("why"):
            lines.append(f"- **Why**: {s.get('why')}")
        det = s.get("details")
        if det:
            lines.append("- **Details**:")
            lines.append("```json")
            lines.append(json.dumps(det, indent=2, ensure_ascii=False)[:2500])
            lines.append("```")
        lines.append("")

    if tel:
        lines.extend([
            "## Telemetry",
            "```json",
            json.dumps(tel, indent=2, ensure_ascii=False),
            "```",
            "",
        ])

    if turn.get("context_breakdown"):
        lines.extend([
            "## Context Breakdown",
            "```json",
            json.dumps(turn.get("context_breakdown"), indent=2, ensure_ascii=False),
            "```",
            "",
        ])

    if turn.get("tool_calls"):
        lines.extend([
            "## Tool & MCP Calls",
            "```json",
            json.dumps(turn.get("tool_calls"), indent=2, ensure_ascii=False),
            "```",
            "",
        ])

    lines.extend([
        "## Final Output",
        "",
        "```text",
        str(turn.get("output") or "")[:6000],
        "```",
    ])
    if turn.get("error"):
        lines.extend(["", "## Error", "```text", str(turn.get("error")), "```"])
    lines.append("")
    return "\n".join(lines)
