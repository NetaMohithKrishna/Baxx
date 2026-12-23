"""agy-compatible CLI entrypoint for Baxx.

Supports:
  - Interactive REPL with startup session continuation (-c / -r / -i / --remote-control)
  - Non-interactive print/pipe mode (-p / --print, --output-format text|json|stream-json)
  - First-class subcommands matching agy conventions:
      status, ui, remote-control, conversations, agents, models, mcp, tools, usage, install, help
  - Strict exit-code 2 rejection of unknown bare words or unknown flags.
"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

KNOWN_SUBCOMMANDS = {
    "status": "Show Baxx runtime, tools, memory, and cloud fallback status",
    "ui": "Launch the Web Workbench (`baxx ui [port|remote|stop]`)",
    "remote-control": "Start/inspect/stop Mobile Remote UI (`start|status|stop`)",
    "remote": "Alias for remote-control",
    "conversations": "Manage saved chats (`list|show <id>|search <q>|delete <id>`)",
    "chats": "Alias for conversations",
    "chat": "Alias for conversations",
    "agents": "List configured coding agents, local models, cloud fallback, and lessons",
    "agent": "Alias for agents",
    "models": "List installed local GGUF models, engine status, and hardware plan",
    "mcp": "Manage MCP servers (`list|tools|connect|enable|disable|remove`)",
    "tools": "List integrated tools and ToolGate policies",
    "usage": "Show recent debug reports and usage stats (`list|show <id|latest>|clear`)",
    "reports": "Alias for usage",
    "traces": "Inspect saved execution traces & tool_calls (`list|show <id|latest>|last|clear`)",
    "api": "Manage built-in Web APIs & Free API Directory (`list|directory|enable|disable|test|install|sync-catalog`)",
    "browser": "Manage isolated Baxx AI Browser (`status|watch|fetch|agent|clear`)",
    "eval": "Run Baxx regression eval gate (`--live` optional)",
    "train": "Curate training dataset & manage 1.5B/GGUF LoRA (`status|prepare|collect|adapters|run`)",
    "install": "Install `baxx` CLI command into ~/.local/bin for global terminal use",
    "help": "Show help for CLI flags and subcommands",
}

_VALID_OUTPUT_FORMATS = ("text", "json", "stream-json")
_VALID_INPUT_FORMATS = ("text", "stream-json")
_VALID_MODES = ("enforce", "dry-run", "off", "auto", "plan")


def format_cli_help() -> str:
    return (
        "Usage: baxx [flags] [subcommand]\n"
        "\n"
        "Options (agy-compatible):\n"
        "  -p, --print, --prompt <text>       Run a single prompt non-interactively (use `-` for stdin)\n"
        "  -i, --prompt-interactive <text>    Run an initial prompt and continue in interactive CLI\n"
        "  -c, --continue                     Continue the most recent conversation without prompting\n"
        "  -r, --resume, --conversation <id>  Resume a specific conversation by ID\n"
        "      --new-project, --new-chat      Start a fresh conversation for this session\n"
        "      --add-dir, --workspace <dir>   Override coding agent workspace directory\n"
        "      --mode <mode>                  Execution mode: enforce, dry-run, off, auto, plan\n"
        "      --dangerously-skip-permissions Skip interactive tool approval prompts for this session\n"
        "      --sandbox [auto|enforce|off]   Sandbox mode for MCP & coding agents (bare = enforce)\n"
        "      --privacy <level>              Cloud fallback privacy: local_only|no_training|any_free|any\n"
        "      --accelerator <auto|cuda|cpu>  Compute preference (default: auto)\n"
        "      --model <target>               Model/device hint (7b, instruct, cpu, auto)\n"
        "      --output-format <fmt>          Print-mode output: text (default), json, stream-json\n"
        "      --input-format <fmt>           Print-mode stdin: text (default), stream-json\n"
        "      --disable-slash-commands       Treat leading `/` as plain text in print mode\n"
        "      --remote-control               Start passcode-gated Mobile Remote UI alongside CLI\n"
        "      --ui [port|remote]             Shortcut to start the Web Workbench\n"
        "      --status                       Shortcut for `baxx status`\n"
        "  -q, --quiet                        Suppress telemetry and startup banners\n"
        "  -h, --help                         Show this help message\n"
        "\n"
        "Available subcommands:\n"
        "  status                             Show system, model, tools, and privacy status\n"
        "  ui [port|remote|stop]              Start Web Workbench (add `remote` for mobile tunnel)\n"
        "  remote-control [start|status|stop] Connect laptop UI to web/mobile via Cloudflare tunnel\n"
        "  conversations [list|show|search|delete]  Manage saved conversations\n"
        "  agents                             List coding agents, chains, and learned lessons\n"
        "  models                             List local GGUF models, llama-server, and GPU/CPU fit\n"
        "  mcp [list|tools|connect|enable|disable|remove]  Manage MCP servers\n"
        "  tools                              List integrated tools and ToolGate permissions\n"
        "  usage [list|show <id>|clear]       Inspect debug reports and session usage\n"
        "  traces [list|show <id|latest>|clear]  Inspect saved turn execution traces\n"
        "  api [list|directory|test|install]  Inspect Web APIs & Free API Directory\n"
        "  browser [status|watch|fetch|agent] Inspect/run isolated Baxx AI Browser\n"
        "  eval [--live]                      Run NLU/safety/grounding eval gate\n"
        "  train [status|collect|adapters]    Inspect training readiness & LoRA adapters\n"
        "  install                            Install `baxx` launcher into ~/.local/bin/baxx\n"
        "  help                               Show this help\n"
    )


def _extract_reply_clean(raw_stdout: str) -> str:
    txt = (raw_stdout or "").strip()
    if not txt:
        return ""
    for marker in ("\nBaxx:\n", "\nBaxx: "):
        idx = txt.rfind(marker)
        if idx != -1:
            return txt[idx + len(marker) :].strip()
    if txt.startswith("Baxx:\n"):
        return txt[6:].strip()
    if txt.startswith("Baxx: "):
        return txt[6:].strip()
    return txt


def _parse_cli_args(args: list[str]) -> tuple[dict[str, Any], list[str]]:
    """Parse agy-style flags while keeping unrecognized words/flags strictly rejected."""
    opts: dict[str, Any] = {
        "help": False,
        "quiet": False,
        "print_prompt": None,
        "has_print_flag": False,
        "interactive_prompt": None,
        "continue_recent": False,
        "resume_id": None,
        "new_chat": False,
        "workspace": None,
        "mode": None,
        "skip_permissions": False,
        "sandbox": None,
        "privacy": None,
        "accelerator": None,
        "model": None,
        "output_format": "text",
        "input_format": "text",
        "disable_slash": False,
        "remote_control": False,
    }
    rest: list[str] = []
    i = 0
    n = len(args)

    def _need_val(flag: str) -> str:
        nonlocal i
        if i + 1 >= n:
            raise ValueError(f"{flag} requires a value")
        i += 1
        return args[i]

    while i < n:
        a = args[i]
        low = a.lower()
        if low in ("-h", "--help"):
            opts["help"] = True
        elif low in ("-q", "--quiet"):
            opts["quiet"] = True
        elif low in ("-c", "--continue"):
            opts["continue_recent"] = True
        elif low in ("--new-project", "--new-chat"):
            opts["new_chat"] = True
        elif low == "--dangerously-skip-permissions":
            opts["skip_permissions"] = True
        elif low == "--disable-slash-commands":
            opts["disable_slash"] = True
        elif low == "--remote-control":
            opts["remote_control"] = True
        elif low in ("-p", "--print", "--prompt"):
            opts["has_print_flag"] = True
            if i + 1 < n and not args[i + 1].startswith("-"):
                i += 1
                opts["print_prompt"] = args[i]
            elif opts["print_prompt"] is None:
                opts["print_prompt"] = "-"
        elif low.startswith(("--print=", "--prompt=")):
            opts["has_print_flag"] = True
            opts["print_prompt"] = a.split("=", 1)[1]
        elif low in ("-i", "--prompt-interactive"):
            opts["interactive_prompt"] = _need_val(a)
        elif low.startswith("--prompt-interactive="):
            opts["interactive_prompt"] = a.split("=", 1)[1]
        elif low in ("-r", "--resume", "--conversation"):
            opts["resume_id"] = _need_val(a)
        elif low.startswith(("--resume=", "--conversation=")):
            opts["resume_id"] = a.split("=", 1)[1]
        elif low in ("--add-dir", "--workspace"):
            opts["workspace"] = _need_val(a)
        elif low.startswith(("--add-dir=", "--workspace=")):
            opts["workspace"] = a.split("=", 1)[1]
        elif low == "--mode":
            opts["mode"] = _need_val(a).lower()
        elif low.startswith("--mode="):
            opts["mode"] = a.split("=", 1)[1].lower()
        elif low == "--sandbox":
            if i + 1 < n and args[i + 1].lower() in ("auto", "enforce", "off"):
                i += 1
                opts["sandbox"] = args[i].lower()
            else:
                opts["sandbox"] = "enforce"
        elif low.startswith("--sandbox="):
            opts["sandbox"] = a.split("=", 1)[1].lower()
        elif low == "--privacy":
            opts["privacy"] = _need_val(a).lower()
        elif low.startswith("--privacy="):
            opts["privacy"] = a.split("=", 1)[1].lower()
        elif low == "--accelerator":
            opts["accelerator"] = _need_val(a).lower()
        elif low.startswith("--accelerator="):
            opts["accelerator"] = a.split("=", 1)[1].lower()
        elif low == "--model":
            opts["model"] = _need_val(a)
        elif low.startswith("--model="):
            opts["model"] = a.split("=", 1)[1]
        elif low == "--output-format":
            opts["output_format"] = _need_val(a).lower()
        elif low.startswith("--output-format="):
            opts["output_format"] = a.split("=", 1)[1].lower()
        elif low == "--input-format":
            opts["input_format"] = _need_val(a).lower()
        elif low.startswith("--input-format="):
            opts["input_format"] = a.split("=", 1)[1].lower()
        elif low == "--status":
            rest.append("status")
        elif low == "--ui":
            rest.append("ui")
        elif a.startswith("-"):
            raise ValueError(f"unrecognized flag {a!r}")
        else:
            rest.append(a)
        i += 1

    if opts["output_format"] not in _VALID_OUTPUT_FORMATS:
        raise ValueError(
            f"invalid --output-format {opts['output_format']!r}; expected {', '.join(_VALID_OUTPUT_FORMATS)}"
        )
    if opts["input_format"] not in _VALID_INPUT_FORMATS:
        raise ValueError(
            f"invalid --input-format {opts['input_format']!r}; expected {', '.join(_VALID_INPUT_FORMATS)}"
        )
    if opts["mode"] is not None and opts["mode"] not in _VALID_MODES:
        raise ValueError(
            f"invalid --mode {opts['mode']!r}; expected {', '.join(_VALID_MODES)}"
        )
    if opts["sandbox"] is not None and opts["sandbox"] not in ("auto", "enforce", "off"):
        raise ValueError(f"invalid --sandbox {opts['sandbox']!r}; expected auto, enforce, off")
    if opts["accelerator"] is not None and opts["accelerator"] not in ("auto", "cuda", "cpu"):
        raise ValueError(f"invalid --accelerator {opts['accelerator']!r}; expected auto, cuda, cpu")
    return opts, rest


def _apply_session_env_overrides(opts: dict[str, Any]) -> None:
    if opts["workspace"]:
        os.environ["BAXX_AGENT_WORKSPACE"] = str(Path(opts["workspace"]).expanduser())
    if opts["skip_permissions"] or opts["mode"] in ("dry-run", "auto"):
        os.environ["BAXX_TOOL_GATE"] = "dry-run"
    elif opts["mode"] in ("enforce", "off"):
        os.environ["BAXX_TOOL_GATE"] = opts["mode"]
    if opts["sandbox"]:
        os.environ["BAXX_MCP_SANDBOX"] = opts["sandbox"]
        os.environ["BAXX_AGENT_SANDBOX"] = opts["sandbox"]
    if opts["privacy"]:
        from core.setup_wizard import set_privacy_level
        set_privacy_level(opts["privacy"])
    if opts["accelerator"]:
        os.environ["BAXX_ACCELERATOR"] = opts["accelerator"]
    elif opts["model"] and opts["model"].strip().lower() == "cpu":
        os.environ["BAXX_ACCELERATOR"] = "cpu"


def _emit_print_result(obj: dict[str, Any], fmt: str) -> None:
    if fmt == "json":
        print(json.dumps(obj, ensure_ascii=False, indent=2))
    elif fmt == "stream-json":
        print(json.dumps({"type": "result", **obj}, ensure_ascii=False), flush=True)
    else:
        print(obj.get("reply") or "")


def _execute_single_prompt(baxx: Any, prompt_text: str, opts: dict[str, Any]) -> dict[str, Any]:
    if opts["mode"] == "plan":
        from core.agents.decomposer import TaskDecomposer
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            todo = TaskDecomposer(report_manager=getattr(baxx, "report_manager", None)).decompose(prompt_text)
        lines = [f"Plan ({len(todo.items)} item(s)):"]
        for it in todo.items:
            files_s = f" files={it.files}" if getattr(it, "files", None) else ""
            lines.append(f"  [{it.id}] ({it.kind.value}{files_s}) {it.description}")
        return {
            "ok": True,
            "prompt": prompt_text,
            "route": "plan",
            "intent": "plan",
            "reply": "\n".join(lines),
            "plan": [it.to_dict() for it in todo.items],
            "telemetry": None,
        }

    buf = io.StringIO()
    err_msg: str | None = None
    prev_disable_slash = getattr(baxx, "_disable_slash_commands", False)
    with contextlib.redirect_stdout(buf):
        try:
            baxx._disable_slash_commands = bool(opts.get("disable_slash"))
            baxx.handle(prompt_text)
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
        finally:
            baxx._disable_slash_commands = prev_disable_slash
    trace = getattr(baxx, "_last_turn_trace", None) or {}
    fin_trace = getattr(baxx, "_last_finished_trace", None) or {}
    tel = trace.get("telemetry") if isinstance(trace, dict) else None
    reply = _extract_reply_clean(buf.getvalue())
    return {
        "ok": err_msg is None,
        "prompt": prompt_text,
        "route": trace.get("route") or ("command" if prompt_text.lstrip().startswith("/") else "unknown"),
        "intent": trace.get("intent"),
        "reply": reply,
        "error": err_msg,
        "telemetry": tel,
        "trace_id": fin_trace.get("trace_id") if isinstance(fin_trace, dict) else None,
        "curiosity_prompt": getattr(baxx, "_pending_curiosity_popup", None),
        "api_recovery_prompt": getattr(baxx, "_pending_api_recovery_popup", None),
        "captcha_challenge": getattr(baxx, "_pending_captcha_challenge", None),
    }


def _run_print_mode(baxx: Any, opts: dict[str, Any]) -> None:
    fmt = opts["output_format"]
    in_fmt = opts["input_format"]
    if opts["resume_id"] and hasattr(baxx, "chat_store") and baxx.chat_store:
        chat = baxx.chat_store.switch_chat(opts["resume_id"])
        baxx.sync_conversation_from_chat(chat.get("messages") or [])
    elif opts["continue_recent"] and hasattr(baxx, "chat_store") and baxx.chat_store:
        view = baxx.chat_store.list_view()
        recent = [c for c in (view.get("recent") or []) if int(c.get("message_count") or 0) > 0]
        if recent:
            chat = baxx.chat_store.switch_chat(recent[0]["id"])
            baxx.sync_conversation_from_chat(chat.get("messages") or [])

    raw_prompt = opts["print_prompt"]
    prompts: list[str] = []
    if in_fmt == "stream-json":
        for line in sys.stdin:
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                p = str(obj.get("prompt") or obj.get("message") or obj.get("text") or "").strip()
            except json.JSONDecodeError:
                p = s
            if p:
                prompts.append(p)
    elif raw_prompt == "-":
        text = sys.stdin.read().strip()
        if text:
            prompts.append(text)
    elif raw_prompt:
        prompts.append(str(raw_prompt))

    if not prompts:
        print("Error: no prompt provided for --print mode.", file=sys.stderr)
        raise SystemExit(2)

    if fmt == "stream-json":
        print(json.dumps({"type": "init", "mode": opts["mode"] or "default"}), flush=True)

    try:
        for p in prompts:
            if fmt == "stream-json":
                print(json.dumps({"type": "turn_start", "prompt": p}), flush=True)
            res = _execute_single_prompt(baxx, p, opts)
            _emit_print_result(res, fmt)
    finally:
        with contextlib.redirect_stdout(io.StringIO()):
            baxx.shutdown()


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


def run_cli(argv: list[str] | None, baxx_cls: Any) -> None:
    args = list(argv if argv is not None else sys.argv[1:])
    if any(a.lower() in ("-h", "--help") for a in args):
        print(format_cli_help())
        return

    try:
        opts, rest = _parse_cli_args(args)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        print("Usage: baxx [flags] [subcommand]", file=sys.stderr)
        raise SystemExit(2)

    if opts["help"]:
        print(format_cli_help())
        return

    _apply_session_env_overrides(opts)

    if rest:
        cmd = rest[0].lower()
        if cmd not in KNOWN_SUBCOMMANDS:
            print(f"Error: unrecognized Baxx argument {rest[0]!r}", file=sys.stderr)
            print("Usage: baxx [flags] [subcommand]", file=sys.stderr)
            raise SystemExit(2)
        try:
            _dispatch_subcommand(cmd, rest[1:], baxx_cls, opts)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            raise SystemExit(2)
        return

    baxx = baxx_cls()
    baxx.quiet_telemetry = opts["quiet"] or opts["has_print_flag"]

    if opts["has_print_flag"]:
        _run_print_mode(baxx, opts)
        return

    startup_mode = "prompt"
    if opts["new_chat"]:
        startup_mode = "new"
    elif opts["continue_recent"]:
        startup_mode = "continue"

    baxx.start(
        startup_mode=startup_mode,
        resume_chat_id=opts["resume_id"],
        initial_prompt=opts["interactive_prompt"],
        remote_control=opts["remote_control"],
    )
