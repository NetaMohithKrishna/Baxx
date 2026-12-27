"""Subcommand handlers and foreground UI runner for Baxx CLI."""

from __future__ import annotations

import contextlib
import errno
import io
import os
from pathlib import Path
import sys
import time
from typing import Any

def _cmd_models() -> None:
    from core.setup_wizard import setup_status
    from core.runtime import LLMRuntime

    st = setup_status()
    worker = LLMRuntime.find_worker_instruct_model()
    installed_names = [m["name"] for m in (st.get("models_installed") or [])]
    primary_name = next(
        (n for n in installed_names if "7b" in n.lower() or "model" in n.lower()),
        next((n for n in installed_names if "mmproj" not in n.lower() and "1.5b" not in n.lower() and "-vl-" not in n.lower()), "(not found)"),
    )
    print("\n===== BAXX MODELS & ENGINE =====")
    print(f"Ready         : {st['ready']}")
    print(f"Engine        : {st['engine_path'] or '(not found)'}")
    print(f"Primary 7B    : {primary_name}")
    print(f"Worker Instruct: {worker.name if worker else '(not found)'}")
    print("Installed     :")
    for m in st["models_installed"]:
        print(f"  - {m['name']} ({m['size_mb']} MB)")
    hw = st["hardware"] or {}
    gpu = f"{hw.get('gpu_name')} ({hw.get('vram_gb')} GB VRAM)" if hw.get("gpu_name") else "CPU mode"
    print(f"Hardware      : {hw.get('ram_gb', '?')} GB RAM | {gpu}")
    print(f"Privacy/Cloud : privacy={st['privacy_level']} fallback={'ACTIVE' if st['cloud_fallback_enabled'] else 'BLOCKED'} keys={st['cloud_providers_configured'] or 'none'}")
    print("================================\n")


def _cmd_agents(baxx: Any) -> None:
    from core.agents.direct_backend import resolve_coding_privacy_level
    from core.agents.lessons import CodingLessonsStore
    from core.setup_wizard import cloud_fallback_status

    cf = cloud_fallback_status()
    coding_priv = resolve_coding_privacy_level()
    store = CodingLessonsStore(report_manager=getattr(baxx, "report_manager", None))
    lessons = store.list_lessons(limit=200)
    print("\n===== BAXX CODING AGENTS =====")
    print("  1. Primary Chat / Planner / Coder     : baxx-qwen2.5-7b.gguf (Search/Replace + AST)")
    print("  2. Low-Resource Coding Worker         : Qwen2.5-1.5B-Instruct-Q4_K_M.gguf (when BAXX_LOW_RESOURCE=1)")
    print(f"  3. Default Backend                    : {os.environ.get('BAXX_CODING_BACKEND', 'direct')} (DirectCodeBackend)")
    print(f"  4. Cloud Code Escalation              : coding_privacy={coding_priv} | global_privacy={cf['privacy_level']} | keys={cf['cloud_providers_configured'] or 'none'}")
    print(f"  5. Learned Coding Lessons             : {len(lessons)} rule(s) in {store.path}")
    print("==============================\n")


def _cmd_install(args: list[str]) -> None:
    target_dir = Path(args[0]).expanduser() if args else (Path.home() / ".local" / "bin")
    source = Path(__file__).resolve().parent.parent / "scripts" / "baxx-run"
    if not source.is_file():
        print(f"Error: launcher not found at {source}", file=sys.stderr)
        raise SystemExit(1)
    target = target_dir / "baxx"
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink()
        target.symlink_to(source)
        print(f"Installed `baxx` CLI symlink: {target} -> {source}")
        path_parts = os.environ.get("PATH", "").split(os.pathsep)
        if str(target_dir) not in path_parts:
            print(f"Note: add {target_dir} to your PATH to invoke `baxx` globally.")
    except OSError as exc:
        print(f"Could not write symlink to {target}: {exc}", file=sys.stderr)
        print(f"Manual install: ln -sf {source} {target}", file=sys.stderr)
        raise SystemExit(1)


def _run_ui_foreground(baxx: Any, port: int | None, remote_mode: bool) -> None:
    from core.ui.server import start_quick_tunnel, start_ui_server

    ports = [port] if port else [8765] + list(range(8766, 8776))
    srv = None
    url = ""
    for cand in ports:
        try:
            if remote_mode:
                srv, url = start_ui_server(
                    baxx=baxx,
                    port=cand,
                    background=True,
                    idle_timeout=0.0,
                    remote_mode=True,
                )
            else:
                srv, url = start_ui_server(
                    baxx=baxx,
                    port=cand,
                    background=True,
                    idle_timeout=0,
                )
            break
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
    if srv is None:
        print("Could not start Web UI: requested port(s) already in use.")
        baxx.shutdown()
        return

    baxx._ui_server = srv
    baxx._ui_url = url
    baxx._ui_keep = True
    print(f"Baxx Workbench running at: {url}")
    if not remote_mode:
        from core.subsystem_commands import launch_ai_profile_ui
        opened, detail = launch_ai_profile_ui(baxx, srv, url)
        if opened:
            print(f"Opened exclusively in AI Browser Profile ({detail}). Personal browsers blocked.")
    if remote_mode:
        ui_app = getattr(srv, "_baxx_ui_app", None)
        tok = getattr(ui_app, "remote_token", "") if ui_app else ""
        actual_port = srv.server_address[1]
        print(f"Remote Passcode: {tok}")
        proc, turl, terr = start_quick_tunnel(actual_port)
        if proc is not None:
            baxx._ui_tunnel_proc = proc
        if turl:
            baxx._ui_remote_url = turl
            print(f"Mobile Tunnel URL: {turl}/?token={tok}")
            if terr:
                print(f"Tunnel warning   : {terr}")
        else:
            print(f"Tunnel not auto-started ({terr}); run: cloudflared tunnel --url http://127.0.0.1:{actual_port}")
    print("Press Ctrl+C to stop.")
    try:
        while getattr(baxx, "_ui_server", None) is not None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print()
    finally:
        baxx.shutdown()


def _dispatch_subcommand(sub: str, sub_args: list[str], baxx_cls: Any, opts: dict[str, Any]) -> None:
    from core.subsystem_commands import handle_subsystem_command

    low = sub.lower()
    if low == "help":
        from core.cli import format_cli_help
        print(format_cli_help())
        return
    if low == "install":
        _cmd_install(sub_args)
        return
    if low == "models":
        _cmd_models()
        return

    baxx = baxx_cls()
    baxx.quiet_telemetry = True if low != "status" else opts["quiet"]
    try:
        if low == "status":
            if sub_args:
                print(f"Error: unexpected argument {sub_args[0]!r} for status", file=sys.stderr)
                print("Usage: baxx [flags] [subcommand]", file=sys.stderr)
                raise SystemExit(2)
            baxx._status()
            return

        if low == "agents" or low == "agent":
            _cmd_agents(baxx)
            return

        if low == "tools":
            handle_subsystem_command(baxx, "/tools")
            return

        if low in ("conversations", "chats", "chat"):
            action_line = "/chats " + (" ".join(sub_args) if sub_args else "list")
            handle_subsystem_command(baxx, action_line)
            return

        if low == "mcp":
            action_line = "/mcp " + (" ".join(sub_args) if sub_args else "list")
            handle_subsystem_command(baxx, action_line)
            return

        if low in ("usage", "reports"):
            action_line = "/report " + (" ".join(sub_args) if sub_args else "list")
            handle_subsystem_command(baxx, action_line)
            return

        if low in ("traces", "trace", "inspector"):
            action_line = "/traces " + (" ".join(sub_args) if sub_args else "list")
            handle_subsystem_command(baxx, action_line)
            return

        if low == "api":
            action_line = "/api " + (" ".join(sub_args) if sub_args else "list")
            handle_subsystem_command(baxx, action_line)
            return

        if low == "browser":
            action_line = "/browser " + (" ".join(sub_args) if sub_args else "status")
            handle_subsystem_command(baxx, action_line)
            return

        if low == "eval":
            action_line = "/eval " + " ".join(sub_args)
            handle_subsystem_command(baxx, action_line.strip())
            return

        if low == "train":
            action_line = "/train " + (" ".join(sub_args) if sub_args else "status")
            handle_subsystem_command(baxx, action_line)
            return

        if low in ("remote-control", "remote"):
            sub_action = sub_args[0].lower() if sub_args else "start"
            if sub_action == "stop":
                handle_subsystem_command(baxx, "/ui stop")
                return
            if sub_action == "status":
                handle_subsystem_command(baxx, "/status")
                return
            if sub_action not in ("start",):
                raise ValueError(f"unknown remote-control action {sub_action!r} (use start|status|stop)")
            port = int(sub_args[1]) if len(sub_args) >= 2 else None
            if port is not None and not (1024 <= port <= 65535):
                raise ValueError("Port must be between 1024 and 65535.")
            _run_ui_foreground(baxx, port=port, remote_mode=True)
            return

        if low == "ui":
            remote_mode = False
            explicit_port = None
            for tok in sub_args:
                tl = tok.lower()
                if tl == "remote":
                    remote_mode = True
                elif tl == "stop":
                    handle_subsystem_command(baxx, "/ui stop")
                    return
                elif explicit_port is None:
                    try:
                        explicit_port = int(tok)
                    except ValueError:
                        raise ValueError(f"invalid ui argument {tok!r}")
                    if not (1024 <= explicit_port <= 65535):
                        raise ValueError("Port must be between 1024 and 65535.")
                else:
                    raise ValueError(f"unexpected argument {tok!r} for ui")
            _run_ui_foreground(baxx, port=explicit_port, remote_mode=remote_mode)
            return
    finally:
        with contextlib.redirect_stdout(io.StringIO()):
            baxx.shutdown()

