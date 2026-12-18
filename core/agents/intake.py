"""Autonomous coding-task intake and workspace orchestration for Baxx."""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any


def looks_like_coding_task(text: str) -> bool:
    """Deterministic: does this ask to create/modify code?

    Excludes questions ("what is", "explain"), creative writing,
    destructive OS commands, fix requests without cloud providers,
    and anything not referencing a code artifact.
    """
    if not text:
        return False
    lower = text.strip().strip("\"'“”‘’").lower().strip()

    if lower.endswith("?") or "yes or no" in lower:
        return False
    _mutates_or_runs_code = bool(
        re.search(r"\.(?:py|js|ts|jsx|tsx|go|rs|java|html|css|sh|c|cpp|h)\b", lower)
        and re.search(r"\b(?:fix|repair|debug|edit|update|modify|refactor|wire|add|implement|write|create|run|test)\b", lower)
    )
    if (
        lower.startswith((
            "what ", "how ", "why ", "when ", "where ",
            "who ", "explain ", "tell me about ", "describe ",
            "can you ", "could you ", "are you able to ",
            "would you ", "do you ", "remember ", "forget ",
            "fetch ", "open ", "go to ", "navigate to ",
            "browse ", "surf ", "search ", "look up ", "lookup ",
            "summarize ", "read ",
        ))
        and not _mutates_or_runs_code
    ) or re.search(
        r"\b(?:persistent\s+memor(?:y|ies)|(?:from|to|in)\s+(?:your|ur|my|the)?\s*memor(?:y|ies))\b",
        lower,
    ):
        return False

    if re.search(
        r"\b(?:do\s+not\s+use\s+(?:any\s+)?code|no\s+code\s+snippets?|without\s+code|"
        r"in\s+plain\s+english|executive\s+summary|bulleted\s+list|"
        r"write\s+(?:exactly\s+)?(?:one|two|three|a\s+few|\d+)\s+paragraphs?)\b",
        lower,
    ):
        return False

    if re.search(
        r"\b(poem|haiku|sonnet|limerick|story|rap|song|lyrics|joke|riddle|"
        r"dialogue|monologue|tongue\s+twister|essay|email|letter|"
        r"commit\s+message|metaphor)\b",
        lower,
    ):
        return False

    if re.search(
        r"\b(delete|remove|rm|wipe|erase|format)\b.*\b(all files|everything|root|system)\b",
        lower,
    ) or re.search(r"\brm\s+-rf\b|\bin\s+/\s*$", lower):
        return False

    has_verb = bool(
        re.search(
            r"\b(add|create|write|implement|build|generate|program|develop|produce|fix|repair|debug|correct|inspect|update|edit|modify|refactor|wire)\b",
            lower,
        )
        or re.match(r"^code\s+(?:a|an|the|this|my)\b", lower)
        or re.search(r"\bmake\s+(?:a|an)\b", lower)
    )
    if not has_verb:
        return False

    code_indicators = (
        ".py", ".js", ".ts", ".jsx", ".tsx",
        ".go", ".rs", ".java", ".html", ".css",
        ".sh", ".rb", ".php", ".c", ".cpp", ".h",
        "function", "method", "class", "script",
        "endpoint", "route", "module", "api",
        "python", "javascript", "typescript", "rust",
        "verilog", "vhdl", "gtk", "pyside", "pygame",
        "widget", "desktop pet", "tray indicator",
        "parser", "dashboard", "solver", "algorithm",
        "decorator", "regex", "makefile", "dockerfile",
        "systemd", "service file", "http server",
        "one-liner",
        "website", "web page", "webpage", "web app",
        "webapp", "landing page", "portfolio site",
        "html page", "html file", "frontend",
        "cli tool", "command line tool", "shell script",
        "bot", "game", "calculator app", "todo app",
        "api server", "server that",
        "notepad", "notepad app", "text editor",
        "code editor", "editor app",
        "gui app", "gui application", "desktop app",
        "desktop application", "tkinter",
        "pyqt", "pyqt5", "kivy",
        " app ", "application", "software", "tool that",
        "utility that", "program that",
    )
    if not any(ind in lower for ind in code_indicators):
        if not (
            re.search(r"\b(app|application|program|code|package|clone)\b", lower)
            or re.search(r"\bin\s+(?:c|c\+\+|go|rust|java|python|js|bash)\b", lower)
        ):
            return False

    return True


def _record_coding_trace_output(baxx: Any, out_text: str) -> None:
    if isinstance(getattr(baxx, "_current_trace", None), dict):
        baxx._current_trace["route"] = baxx._current_trace.get("route") or "coding_agent"
        baxx._current_trace["output"] = str(out_text or "")


def handle_coding_task(baxx: Any, user_input: str) -> None:
    """Run decomposer -> executor for a coding task.

    Workspace precedence: BAXX_AGENT_WORKSPACE env > ./agent-sandbox > cwd.
    """
    mobile_notice = ""
    low_in = (user_input or "").lower()
    if re.search(r"\b(android|ios|apk|ipa|play store|android phone|iphone|mobile app)\b", low_in):
        has_mobile_sdk = any(
            shutil.which(cmd) is not None
            for cmd in ("gradle", "adb", "flutter", "xcodebuild")
        ) or bool(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT"))
        if not has_mobile_sdk:
            mobile_notice = (
                "Warning: No native Android/iOS SDK (gradle, adb, flutter, ANDROID_HOME) "
                "detected on this machine. Building a standalone Python prototype instead of a compiled APK/IPA."
            )
            print(f"[agent] {mobile_notice}")

    from core.agents.agent_executor import AgentExecutor
    from core.agents.decomposer import TaskDecomposer

    gate = getattr(baxx, "tool_gate", None)
    if gate is not None:
        allowed, reason = gate.check("coding_agent", detail=user_input[:80])
        if not allowed and getattr(gate, "mode", "enforce") == "enforce":
            msg = f"Execution blocked: coding_agent ({reason})"
            _record_coding_trace_output(baxx, msg)
            print(f"Baxx: {msg}")
            return

    from core.config import BASE_DIR

    env_ws = (os.environ.get("BAXX_AGENT_WORKSPACE") or "").strip()
    m_ws_hint = re.search(
        r"\b(?:in|under|inside)\s+(agent-sandbox|workspace/aider)\b",
        user_input or "",
        flags=re.IGNORECASE,
    )
    env_is_external = False
    if env_ws:
        try:
            env_is_external = not Path(env_ws).expanduser().resolve().is_relative_to(BASE_DIR.resolve())
        except Exception:
            env_is_external = False
    if m_ws_hint and not env_is_external and (BASE_DIR / m_ws_hint.group(1)).is_dir():
        workspace = str((BASE_DIR / m_ws_hint.group(1)).resolve())
    elif env_ws:
        workspace = env_ws
    elif os.path.isdir("agent-sandbox"):
        workspace = "agent-sandbox"
    else:
        workspace = os.getcwd()

    ws_resolved = Path(workspace).expanduser().resolve()
    home_resolved = Path.home().resolve()
    if ws_resolved in (Path("/"), home_resolved) or str(ws_resolved).startswith(("/etc", "/root", "/usr", "/bin")):
        msg = f"Execution blocked: unsafe coding workspace {ws_resolved}"
        _record_coding_trace_output(baxx, msg)
        print(f"Baxx: {msg}")
        return

    print(f"\n[agent] workspace: {workspace}")

    try:
        if callable(getattr(baxx.runtime, "is_using_worker_model", None)) and baxx.runtime.is_using_worker_model():
            baxx.runtime.restore_primary_model()
        if not baxx.runtime.is_healthy():
            print("[agent] starting 7B llama-server for task segmentation...")
            baxx.runtime.start()
    except Exception as exc:
        print(f"[agent] warning: llama-server not startable: {exc}")

    print("[agent] decomposing on 7B (with past coding lessons)...")
    try:
        todo = TaskDecomposer(
            report_manager=getattr(baxx, "report_manager", None),
        ).decompose(user_input)
    except Exception as exc:
        msg = f"[agent] decomposer failed: {exc}"
        _record_coding_trace_output(baxx, msg)
        print(msg)
        return

    print(f"[agent] plan: {len(todo.items)} item(s)")
    try:
        from core.trace_store import emit_trace_step
        emit_trace_step(
            "coding",
            "core/agents/decomposer.py:TaskDecomposer.decompose",
            f"Decomposed coding plan into {len(todo.items)} task(s)",
            why="Split coding goal into ordered subtasks before execution",
            details={"items": [{"id": it.id, "kind": it.kind.value, "files": list(getattr(it, "files", []) or [])} for it in todo.items]},
        )
    except Exception:
        pass
    for item in todo.items:
        deps_str = f" deps={item.depends_on}" if getattr(item, "depends_on", None) else ""
        files_str = f" files={item.files}" if getattr(item, "files", None) else ""
        print(f"  [{item.id}] ({item.kind.value}{deps_str}{files_str}) {item.description}")

    interactive = (
        sys.stdin.isatty()
        and not getattr(baxx, "_in_web_ui", False)
        and getattr(baxx, "_ui_server", None) is None
    )
    print(f"[agent] executing (interactive={interactive})...")
    use_low_res_worker = os.environ.get("BAXX_LOW_RESOURCE", "").strip().lower() in ("1", "true", "yes")
    try:
        ex = AgentExecutor(
            workspace=workspace,
            interactive=interactive,
            max_aider_retries=2,
            max_total_seconds=420,
            max_workers=3 if use_low_res_worker else 1,
            runtime=baxx.runtime,
            use_worker_instruct=use_low_res_worker,
            baxx=baxx,
            report_manager=getattr(baxx, "report_manager", None),
        )
        result = ex.run(todo)
    except Exception as exc:
        msg = f"[agent] executor failed: {exc}"
        _record_coding_trace_output(baxx, msg)
        print(msg)
        return
    finally:
        if callable(getattr(baxx.runtime, "is_using_worker_model", None)) and baxx.runtime.is_using_worker_model():
            try:
                baxx.runtime.restore_primary_model()
            except Exception:
                pass

    if getattr(result, "report_id", None):
        print(f"[agent] failure report stashed: {result.report_id} (check `/report show {result.report_id}` or Debug Reports UI)")
    try:
        from core.trace_store import emit_trace_step
        emit_trace_step(
            "coding",
            "core/agents/agent_executor.py:AgentExecutor.run",
            f"Coding execution finished (success={result.success}, elapsed={result.elapsed_seconds:.1f}s)",
            why="Completed coding worker steps & test verification",
            details={"success": bool(result.success), "summary": result.summary, "report_id": getattr(result, "report_id", None)},
        )
    except Exception:
        pass
    print()
    prefix = f"{mobile_notice}\n\n" if mobile_notice else ""
    final_out = f"{prefix}{result.format_human()}"
    _record_coding_trace_output(baxx, final_out)
    print(f"Baxx:\n{final_out}")
