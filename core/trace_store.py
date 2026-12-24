"""Live execution trace bus & persistent debug document archive for Baxx.

Streams every intermediate decision, code block, NLU step, Web API call,
search backend, browser action, MCP invocation, and LLM turn in real time,
and persists each turn as a searchable Markdown + JSON document tagged with
chat name, timestamp, version/git build, and account/profile metadata.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import os
import platform
import re
import secrets
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.config import APP_NAME, APP_VERSION, BASE_DIR
from core.integration.security import redact_secrets

DEFAULT_TRACES_DIR = BASE_DIR / "data" / "traces"

_BUS_LOCK = threading.RLock()
_ACTIVE_BUSES: list["TraceLiveBus"] = []


def _redact(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, list):
        return [_redact(x) for x in obj]
    if isinstance(obj, tuple):
        return [_redact(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _redact(v) for k, v in obj.items()}
    return obj


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


@lru_cache(maxsize=1)
def get_version_info() -> dict[str, str]:
    """Return Baxx version & local git commit metadata once per process."""
    commit = ""
    branch = ""
    if (BASE_DIR / ".git").exists():
        for args, target in (
            (["rev-parse", "--short", "HEAD"], "commit"),
            (["rev-parse", "--abbrev-ref", "HEAD"], "branch"),
        ):
            try:
                res = subprocess.run(
                    ["git", "-C", str(BASE_DIR), *args],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                )
                if res.returncode == 0:
                    val = res.stdout.strip()
                    if target == "commit":
                        commit = val
                    else:
                        branch = val
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/trace_store.py: %s", exc)
    return {
        "app_name": APP_NAME,
        "app_version": APP_VERSION,
        "git_branch": branch or "unknown",
        "git_commit": commit or "unknown",
        "python": platform.python_version(),
        "platform": platform.platform(terse=True),
    }


def emit_trace_step(
    stage: str,
    block: str,
    action: str,
    *,
    why: str = "",
    details: dict[str, Any] | None = None,
    account_id: str = "",
) -> None:
    """Broadcast a live execution step to all active TraceLiveBus subscribers."""
    with _BUS_LOCK:
        buses = list(_ACTIVE_BUSES)
    for bus in buses:
        if account_id and bus.active_account_id and bus.active_account_id != account_id:
            continue
        bus.add_step(stage=stage, block=block, action=action, why=why, details=details)


class TraceLiveBus:
    """In-memory thread-safe stream holding live in-flight & recent execution traces."""

    def __init__(self, *, max_turns: int = 20) -> None:
        self._lock = threading.RLock()
        self.cond = threading.Condition(self._lock)
        self.seq = 0
        self.step_seq = 0
        self.active_turn: dict[str, Any] | None = None
        self.recent_turns: deque[dict[str, Any]] = deque(maxlen=max_turns)
        self.standalone_steps: deque[dict[str, Any]] = deque(maxlen=40)
        self.last_saved_trace_id: str = ""
        self.active_account_id: str = ""
        with _BUS_LOCK:
            _ACTIVE_BUSES.append(self)

    def close(self) -> None:
        with _BUS_LOCK:
            if self in _ACTIVE_BUSES:
                _ACTIVE_BUSES.remove(self)

    def _bump(self) -> None:
        self.seq += 1
        self.cond.notify_all()

    def start_turn(
        self,
        *,
        prompt: str,
        chat_id: str = "",
        chat_title: str = "",
        account: dict[str, Any] | None = None,
        profile: dict[str, Any] | None = None,
        source: str = "cli",
    ) -> str:
        now_utc = datetime.now(timezone.utc)
        now_local = datetime.now().astimezone()
        tid = f"trace_{now_utc.strftime('%Y%m%dT%H%M%S')}_{secrets.token_hex(3)}"
        acct = dict(account or {})
        with self._lock:
            self.step_seq = 0
            self.active_account_id = str(acct.get("id") or "")
            self.active_turn = {
                "trace_id": tid,
                "status": "running",
                "source": source,
                "chat_id": str(chat_id or ""),
                "chat_title": str(chat_title or "New Chat"),
                "timestamp_utc": now_utc.isoformat(),
                "timestamp_local": now_local.isoformat(timespec="seconds"),
                "version": get_version_info(),
                "account": acct,
                "profile": _redact(dict(profile or {})),
                "prompt": redact_secrets(str(prompt or "")),
                "route": None,
                "intent": None,
                "output": "",
                "error": None,
                "telemetry": None,
                "duration_ms": 0.0,
                "_t0": time.monotonic(),
                "steps": [],
            }
            self._bump()
        return tid

    def add_step(
        self,
        *,
        stage: str,
        block: str,
        action: str,
        why: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            now_local = datetime.now().astimezone().strftime("%H:%M:%S.%f")[:-3]
            if self.active_turn is None:
                # Emit standalone subsystem call (e.g. /browser or /api command outside chat turn)
                t0 = time.monotonic()
                elapsed = 0.0
            else:
                t0 = float(self.active_turn.get("_t0") or time.monotonic())
                elapsed = round((time.monotonic() - t0) * 1000.0, 2)
            self.step_seq += 1
            step = {
                "seq": self.step_seq,
                "time_local": now_local,
                "elapsed_ms": elapsed,
                "stage": str(stage or "step"),
                "block": str(block or ""),
                "action": redact_secrets(str(action or "")),
                "why": redact_secrets(str(why or "")),
                "details": _redact(details or {}),
            }
            if self.active_turn is not None:
                steps = self.active_turn["steps"]
                if len(steps) < 300:
                    steps.append(step)
            else:
                self.standalone_steps.append(step)
            self._bump()

    def notify_saved(self, trace_id: str | None = None) -> None:
        """Wake SSE trace listeners once a finished turn has been persisted to disk."""
        with self._lock:
            if trace_id:
                self.last_saved_trace_id = str(trace_id)
            self._bump()

    def update_metadata(
        self,
        *,
        chat_id: str | None = None,
        chat_title: str | None = None,
        route: str | None = None,
        intent: str | None = None,
    ) -> None:
        with self._lock:
            if self.active_turn is None:
                return
            if chat_id is not None:
                self.active_turn["chat_id"] = str(chat_id)
            if chat_title is not None:
                self.active_turn["chat_title"] = str(chat_title)
            if route is not None:
                self.active_turn["route"] = str(route)
            if intent is not None:
                self.active_turn["intent"] = str(intent)
            self._bump()

    def finish_turn(
        self,
        *,
        route: str | None = None,
        intent: str | None = None,
        output: str = "",
        error: str | None = None,
        telemetry: dict[str, Any] | None = None,
        chat_id: str | None = None,
        chat_title: str | None = None,
        context_breakdown: dict[str, Any] | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            if self.active_turn is None:
                return None
            turn = dict(self.active_turn)
            t0 = float(turn.pop("_t0", time.monotonic()))
            turn["duration_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
            turn["status"] = "error" if error else "done"
            if route is not None:
                turn["route"] = str(route)
            if intent is not None:
                turn["intent"] = str(intent)
            if chat_id is not None:
                turn["chat_id"] = str(chat_id)
            if chat_title is not None:
                turn["chat_title"] = str(chat_title)
            turn["output"] = redact_secrets(str(output or ""))
            turn["error"] = redact_secrets(str(error)) if error else None
            turn["telemetry"] = _redact(telemetry) if telemetry else None
            if context_breakdown:
                turn["context_breakdown"] = _redact(context_breakdown)
            if tool_calls is not None:
                turn["tool_calls"] = _redact(tool_calls)
            turn["steps"] = list(turn.get("steps") or [])
            self.recent_turns.appendleft(turn)
            self.active_turn = None
            self._bump()
            return turn

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            active = None
            if self.active_turn is not None:
                active = {k: v for k, v in self.active_turn.items() if k != "_t0"}
                active["duration_ms"] = round(
                    (time.monotonic() - float(self.active_turn.get("_t0") or time.monotonic())) * 1000.0,
                    2,
                )
            return {
                "seq": self.seq,
                "active_turn": active,
                "recent_turns": list(self.recent_turns)[:10],
                "standalone_steps": list(self.standalone_steps),
                "last_saved_trace_id": self.last_saved_trace_id,
            }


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


class TraceDocumentStore:
    """Persists per-account execution trace documents (Markdown + JSON, mode 0600)."""

    def __init__(self, traces_dir: str | Path | None = None) -> None:
        env_dir = os.environ.get("BAXX_TRACES_DIR", "").strip()
        self.traces_dir = Path(traces_dir) if traces_dir else (Path(env_dir) if env_dir else DEFAULT_TRACES_DIR)
        self.docs_dir = self.traces_dir / "docs"
        self.index_path = self.traces_dir / "trace_index.jsonl"
        self._lock = threading.RLock()
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        for d in (self.traces_dir, self.docs_dir):
            try:
                d.chmod(0o700)
            except OSError:
                pass

    def save_turn(self, turn: dict[str, Any]) -> dict[str, Any]:
        clean_turn = _redact(dict(turn))
        tid = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(clean_turn.get("trace_id") or "")).strip("_")
        if not tid:
            tid = f"trace_{int(time.time() * 1000)}_{secrets.token_hex(2)}"
            clean_turn["trace_id"] = tid

        md_text = render_trace_markdown(clean_turn)
        json_path = self.docs_dir / f"{tid}.json"
        md_path = self.docs_dir / f"{tid}.md"

        steps = clean_turn.get("steps") or []
        apis_used = sorted({
            str((s.get("details") or {}).get("api") or "")
            for s in steps
            if s.get("stage") == "web_api" and (s.get("details") or {}).get("api")
        })
        browser_steps = sum(1 for s in steps if s.get("stage") == "browser")
        search_steps = sum(1 for s in steps if s.get("stage") == "web_search")
        mcp_steps = sum(1 for s in steps if s.get("stage") in ("mcp", "mcp_select"))

        summary_row = {
            "trace_id": tid,
            "chat_id": str(clean_turn.get("chat_id") or ""),
            "chat_title": str(clean_turn.get("chat_title") or "New Chat"),
            "timestamp_local": str(clean_turn.get("timestamp_local") or ""),
            "timestamp_utc": str(clean_turn.get("timestamp_utc") or ""),
            "version": clean_turn.get("version") or get_version_info(),
            "account": clean_turn.get("account") or {},
            "profile": clean_turn.get("profile") or {},
            "prompt_preview": str(clean_turn.get("prompt") or "")[:220],
            "route": clean_turn.get("route"),
            "intent": clean_turn.get("intent"),
            "status": clean_turn.get("status", "done"),
            "duration_ms": clean_turn.get("duration_ms", 0.0),
            "steps_count": len(steps),
            "apis_used": apis_used,
            "browser_steps": browser_steps,
            "search_steps": search_steps,
            "mcp_steps": mcp_steps,
            "md_file": str(md_path),
            "json_file": str(json_path),
        }

        with self._lock:
            _atomic_write_text(json_path, json.dumps(clean_turn, indent=2, ensure_ascii=False))
            _atomic_write_text(md_path, md_text)
            self.index_path.parent.mkdir(parents=True, exist_ok=True)
            with self.index_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(summary_row, ensure_ascii=False) + "\n")
            try:
                self.index_path.chmod(0o600)
            except OSError:
                pass
        return summary_row

    def list_documents(
        self,
        *,
        limit: int = 80,
        chat_id: str = "",
        q: str = "",
    ) -> list[dict[str, Any]]:
        if not self.index_path.exists():
            return []
        with self._lock:
            try:
                lines = self.index_path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                return []
        cid_filter = (chat_id or "").strip()
        q_low = (q or "").strip().lower()
        items: list[dict[str, Any]] = []
        for ln in reversed(lines):
            if not ln.strip():
                continue
            try:
                row = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if cid_filter and row.get("chat_id") != cid_filter:
                continue
            if q_low:
                hay = " ".join([
                    str(row.get("chat_title") or ""),
                    str(row.get("prompt_preview") or ""),
                    str(row.get("route") or ""),
                    str(row.get("intent") or ""),
                    " ".join(row.get("apis_used") or []),
                ]).lower()
                if q_low not in hay:
                    continue
            items.append(row)
            if len(items) >= limit:
                break
        return items

    def get_document(self, trace_id: str) -> dict[str, Any]:
        clean = (trace_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", clean):
            raise ValueError(f"Invalid trace_id: {trace_id!r}")
        json_path = (self.docs_dir / f"{clean}.json").resolve()
        md_path = (self.docs_dir / f"{clean}.md").resolve()
        if json_path.parent != self.docs_dir.resolve() or not json_path.is_file():
            raise KeyError(f"Trace document not found: {trace_id!r}")
        data = json.loads(json_path.read_text(encoding="utf-8"))
        md_text = md_path.read_text(encoding="utf-8") if md_path.is_file() else render_trace_markdown(data)
        return {
            "trace_id": clean,
            "trace": data,
            "markdown": md_text,
            "md_file": str(md_path),
            "json_file": str(json_path),
        }

    def clear_documents(self) -> int:
        removed = 0
        with self._lock:
            for p in list(self.docs_dir.glob("*")):
                if p.is_file():
                    try:
                        p.unlink()
                        removed += 1
                    except OSError:
                        pass
            if self.index_path.exists():
                try:
                    self.index_path.unlink()
                except OSError:
                    pass
        return removed
