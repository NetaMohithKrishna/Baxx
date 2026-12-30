"""Autonomous coding-task intake and workspace orchestration for Baxx."""

from __future__ import annotations
from core.output import emit

import os
import re
import shutil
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
        r"\b(?:without\s+(?:modifying|editing|touching|changing|creating)\s+(?:any\s+)?(?:repo(?:sitory)?\s+|project\s+|local\s+)?files?|"
        r"do\s+not\s+(?:modify|edit|touch|create)\s+(?:any\s+)?files?|"
        r"don'?t\s+(?:modify|edit|touch|create)\s+(?:any\s+)?files?)\b",
        lower,
    ):
        return False

    if re.search(
        r"\b(?:do\s+not\s+use\s+(?:any\s+)?code|no\s+code\s+snippets?|without\s+code|"
        r"in\s+plain\s+english|executive\s+summary|bulleted\s+list|"
        r"write\s+(?:exactly\s+)?(?:one|two|three|a\s+few|\d+)\s+paragraphs?|"
        r"(?:give|list|show|write)\s+(?:me\s+)?\d+\s+[\w\s-]{0,45}\b(?:tips|ideas|tricks|advice|examples|checks|cases|pitfalls))\b",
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
            emit(f"[agent] {mobile_notice}")

    from core.config import BASE_DIR

    env_ws = (os.environ.get("BAXX_AGENT_WORKSPACE") or getattr(baxx, "_coding_workspace_override", "") or "").strip()
    m_ws_hint = re.search(
        r"\b(?:in|under|inside)\s+(agent-sandbox|workspace/aider)\b",
        user_input or "",
        flags=re.IGNORECASE,
    )
    env_is_external = False
    if env_ws:
        try:
            env_is_external = not Path(env_ws).expanduser().resolve().is_relative_to(BASE_DIR.resolve())
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            env_is_external = False
    if m_ws_hint and not env_is_external and (BASE_DIR / m_ws_hint.group(1)).is_dir():
        workspace = str((BASE_DIR / m_ws_hint.group(1)).resolve())
    elif env_ws:
        workspace = env_ws
    elif os.path.isdir("agent-sandbox"):
        workspace = "agent-sandbox"
    else:
        workspace = os.getcwd()

    emit(f"\n[agent] workspace: {workspace}")

    from core.adapters import get_coding_adapter
    from core.contracts import CodingRequest

    adapter = get_coding_adapter(baxx)
    res = adapter.execute(
        CodingRequest(
            task=user_input,
            workspace=workspace,
            backend=os.environ.get("BAXX_CODING_BACKEND", "direct").strip().lower() or "direct",
        )
    )
    if res.blocked:
        _record_coding_trace_output(baxx, res.output)
        emit(f"Baxx: {res.output}")
        return
    if not res.ok and res.output.startswith("[agent]"):
        _record_coding_trace_output(baxx, res.output)
        emit(res.output)
        return
    emit()
    prefix = f"{mobile_notice}\n\n" if mobile_notice else ""
    final_out = f"{prefix}{res.output}"
    _record_coding_trace_output(baxx, final_out)
    emit(f"Baxx:\n{final_out}")
