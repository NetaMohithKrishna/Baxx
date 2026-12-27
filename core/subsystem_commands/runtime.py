"""Runtime, resource, activation, UI, privacy, and priority slash commands."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from core.output import emit

logger = logging.getLogger(__name__)
from .gates import _check_gate

def _cmd_subsystems(baxx, rest):
    emit()
    emit("=== SUBSYSTEMS ===")

    def _check_integration():
        from core.integration.manager import IntegrationManager
        emit(f"{len(IntegrationManager().registry.all())} records")

    def _check_resources():
        from core.resources.builtins import build_default_resource_manager
        m = build_default_resource_manager()
        emit([r.spec.name for r in m.registry.all()])

    def _check_activation():
        mgr = getattr(baxx, "activation_manager", None)
        if mgr:
            records = mgr.all_records()
            active = sum(1 for r in records if r.state.value == "active")
            emit(f"{len(records)} records ({active} active)")
        else:
            from core.activation.manager import ActivationManager  # noqa: F401
            emit("importable")

    def _check_planner():
        from core.planner.validator import PlannerValidator
        PlannerValidator()
        emit("schema OK")

    def _check_agents():
        from core.agents.orchestrator import CodingFeedbackLoop  # noqa: F401
        emit("importable")

    def _check_research():
        from core.research.manager import ResearchManager  # noqa: F401
        emit("importable")

    def _check_management():
        from core.management import (  # noqa: F401
            lifecycle, manager, manifest, packages,
        )
        emit("all 4 OK")

    def _check_compute():
        from core.compute import ComputeManager, ComputeRequest, TaskKind
        p = ComputeManager().plan(
            ComputeRequest(kind=TaskKind.LLM, preferred_accelerator="auto")
        )
        emit(p.accelerator)

    checks = [
        ("integration", _check_integration),
        ("resources",   _check_resources),
        ("activation",  _check_activation),
        ("planner",     _check_planner),
        ("agents",      _check_agents),
        ("research",    _check_research),
        ("management",  _check_management),
        ("compute",     _check_compute),
    ]
    for name, fn in checks:
        try:
            fn()
        except Exception as e:
            emit(f"  [FAIL] {name}: {type(e).__name__}: {e}")
    emit()


def _cmd_resources(baxx, rest):
    from core.resources.builtins import build_default_resource_manager
    mgr = build_default_resource_manager()
    emit()
    emit("=== RESOURCES ===")
    for r in mgr.registry.all():
        emit(f"  {r.spec.name}: state={r.state.name} deps={r.spec.dependencies}")
    emit()


def _cmd_activation(baxx, rest):
    mgr = getattr(baxx, "activation_manager", None)
    if not mgr:
        emit("ActivationManager not attached to Baxx.")
        return
    records = mgr.all_records()
    emit()
    emit("=== ACTIVATION RECORDS ===")
    if not records:
        emit("  No activation records.")
    for r in records:
        caps = ", ".join(r.activated_capabilities) if r.activated_capabilities else "none"
        res = ", ".join(r.resources_started) if r.resources_started else "none"
        emit(f"  {r.package_id}: state={r.state.value} capabilities=[{caps}] resources=[{res}]")
    emit()


def _cmd_activate(baxx, rest):
    tool = rest.strip()
    if not tool:
        emit("Usage: /activate <tool_or_package>")
        return
    mgr = getattr(baxx, "activation_manager", None)
    if not mgr:
        emit("ActivationManager not attached to Baxx.")
        return
    try:
        res = mgr.activate_tool(tool)
        emit(f"[{tool}] {res.message} (state={res.state.value})")
    except Exception as exc:
        emit(f"[{tool}] activation error: {exc}")


def _cmd_deactivate(baxx, rest):
    tool = rest.strip()
    if not tool:
        emit("Usage: /deactivate <tool_or_package>")
        return
    mgr = getattr(baxx, "activation_manager", None)
    if not mgr:
        emit("ActivationManager not attached to Baxx.")
        return
    try:
        res = mgr.deactivate(tool)
        emit(f"[{tool}] {res.message} (state={res.state.value})")
    except Exception as exc:
        emit(f"[{tool}] deactivation error: {exc}")


def _stop_ui_browser(baxx) -> None:
    proc = getattr(baxx, "_ui_browser_proc", None)
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            try:
                proc.kill()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
        baxx._ui_browser_proc = None


def launch_ai_profile_ui(baxx, srv, url: str) -> tuple[bool, str]:
    """Enable AI-profile-only lock on `srv` and open `url` exclusively inside Baxx's AI browser profile."""
    if os.environ.get("BAXX_UI_NO_BROWSER", "").strip().lower() in ("1", "true", "yes"):
        return False, "disabled via BAXX_UI_NO_BROWSER"
    if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("BAXX_TEST_ALLOW_GUI_LAUNCH") != "1":
        return False, "skipped during pytest"
    ui_app = getattr(srv, "_baxx_ui_app", None)
    bm = getattr(baxx, "browser_manager", None)
    if bm is None:
        from core.browser import BrowserProfileManager
        bm = BrowserProfileManager(secret_vault=getattr(baxx, "secret_vault", None))
        try:
            baxx.browser_manager = bm
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
    tok = ui_app.enable_ai_profile_lock() if ui_app is not None else None
    proc, target_desc, err = bm.open_web_ui(url, launch_token=tok)
    if proc is None:
        if ui_app is not None:
            # Revert localhost lock cleanly in headless/CI environments where GUI browser cannot launch
            ui_app.ai_profile_only = False
            ui_app.ai_profile_token = None
        return False, err or "could not open AI browser profile"
    _stop_ui_browser(baxx)
    try:
        baxx._ui_browser_proc = proc
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
        logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
    return True, target_desc or "ai-profile"


def _stop_ui_tunnel(baxx) -> None:
    proc = getattr(baxx, "_ui_tunnel_proc", None)
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
            try:
                proc.kill()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
        baxx._ui_tunnel_proc = None
        baxx._ui_remote_url = None


def _cmd_remote(baxx, rest):
    """Shortcut for /ui remote [port|stop]."""
    arg = (rest or "").strip().lower()
    if arg == "stop":
        return _cmd_ui(baxx, "stop")
    return _cmd_ui(baxx, ("remote " + rest).strip())


def _cmd_models(baxx, rest):
    """Show installed GGUF models, engine, and hardware profile."""
    from core.cli import _cmd_models as _show_models
    _show_models()


def _cmd_ui(baxx, rest):
    """Start or stop the local Baxx Web UI (/ui [port|keep|remote|no-browser|stop])."""
    tokens = rest.strip().lower().split()
    arg = tokens[0] if tokens else ""
    if arg == "stop":
        _stop_ui_browser(baxx)
        _stop_ui_tunnel(baxx)
        srv = getattr(baxx, "_ui_server", None)
        if srv:
            ui_app = getattr(srv, "_baxx_ui_app", None)
            if getattr(baxx, "_in_web_ui", False) and ui_app is not None:
                ui_app.request_shutdown()
                emit("\n  Baxx Web UI closing cleanly.\n")
                return
            if ui_app is not None:
                try:
                    ui_app._closed.set()
                    ui_app.notify_change()
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                    logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
            try:
                srv.shutdown()
                srv.server_close()
            except Exception as exc:
                emit(f"UI stop warning: {exc}")
            baxx._ui_server = None
            baxx._ui_url = None
            baxx._ui_keep = False
            emit("\n  Baxx Web UI stopped and port released.\n")
        else:
            emit("\n  Baxx Web UI is not running.\n")
        return

    keep_open = False
    remote_mode = False
    no_browser = False
    port = 8765
    for tok in tokens:
        if tok in ("keep", "daemon"):
            keep_open = True
        elif tok == "remote":
            remote_mode = True
            keep_open = True
        elif tok in ("no-browser", "headless"):
            no_browser = True
        elif tok == "start":
            continue
        else:
            try:
                port = int(tok)
            except ValueError:
                emit("\nUsage: /ui [port|keep|remote|no-browser|stop]\n")
                return
            if not (1024 <= port <= 65535):
                emit("\n  Port must be between 1024 and 65535 (or omit for 8765).\n")
                return

    existing = getattr(baxx, "_ui_server", None)
    if existing is not None:
        if remote_mode and not getattr(getattr(existing, "_baxx_ui_app", None), "remote_enabled", False):
            # Upgrade running local UI cleanly into authenticated Remote Mode
            _stop_ui_browser(baxx)
            _stop_ui_tunnel(baxx)
            try:
                existing.shutdown()
                existing.server_close()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
            baxx._ui_server = None
            baxx._ui_url = None
        else:
            if keep_open:
                baxx._ui_keep = True
            url = getattr(baxx, "_ui_url", f"http://127.0.0.1:{port}/")
            if not remote_mode and not no_browser:
                opened, detail = launch_ai_profile_ui(baxx, existing, url)
                if opened:
                    emit(f"\n  Baxx Web UI opened exclusively in AI Browser Profile ({detail}).")
                    emit("  Direct local access from personal browsers is blocked.")
                else:
                    emit(f"\n  Baxx Web UI is already running at: {url} (AI profile launch skipped: {detail})")
            else:
                emit(f"\n  Baxx Web UI is already running at: {url}")
            if getattr(baxx, "_ui_remote_url", None):
                ui_app = getattr(existing, "_baxx_ui_app", None)
                tok = getattr(ui_app, "remote_token", "") if ui_app else ""
                emit(f"  Mobile Tunnel URL: {baxx._ui_remote_url}/?token={tok}")
            emit()
            return

    import errno
    from core.ui.server import start_quick_tunnel, start_ui_server

    explicit_port = any(t not in ("start", "keep", "daemon", "remote", "no-browser", "headless") for t in tokens)
    candidate_ports = [port] if explicit_port else [port] + list(range(8766, 8776))
    srv = None
    url = ""
    last_err: OSError | None = None
    for cand in candidate_ports:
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
                srv, url = start_ui_server(baxx=baxx, port=cand, background=True)
            break
        except OSError as exc:
            last_err = exc
            if exc.errno != errno.EADDRINUSE:
                raise
            continue

    if srv is None:
        if explicit_port:
            emit(f"\n  Port {port} is already in use (http://127.0.0.1:{port} may already be running).\n")
        else:
            emit(f"\n  Could not bind Web UI port (8765-8775 busy): {last_err}\n")
        return

    baxx._ui_server = srv
    baxx._ui_url = url
    baxx._ui_keep = keep_open
    if not explicit_port and last_err is not None:
        emit(f"\n  Port {port} was already in use (another Web UI / Docker container may be at http://127.0.0.1:{port}).")
    emit(f"\n  Baxx Web UI started at: {url}")
    if remote_mode:
        ui_app = getattr(srv, "_baxx_ui_app", None)
        tok = getattr(ui_app, "remote_token", "") if ui_app else ""
        actual_port = srv.server_address[1]
        emit(f"  Remote Mode : ON (outbound-tunnel ready, bound strictly to 127.0.0.1:{actual_port})")
        emit(f"  Passcode    : {tok}")
        proc, tunnel_url, tunnel_err = start_quick_tunnel(actual_port)
        if proc is not None:
            baxx._ui_tunnel_proc = proc
        if tunnel_url:
            baxx._ui_remote_url = tunnel_url
            emit(f"  Mobile URL  : {tunnel_url}/?token={tok}")
            if tunnel_err:
                emit(f"  Note        : {tunnel_err}")
                emit("                If mobile shows DNS/NXDOMAIN error, wait 20s and refresh, or use same-Wi-Fi bind:")
                emit("                BAXX_UI_BIND=0.0.0.0 baxx ui remote")
            else:
                emit("  Open Mobile URL on your phone (DNS verified; works behind Wi-Fi NAT/firewalls).")
        else:
            emit(f"  Tunnel auto-start skipped ({tunnel_err}).")
            emit("  To create an outbound HTTPS tunnel (no root/port-forwarding needed), install cloudflared once:")
            emit("    mkdir -p /home/mohith/Project/Baxx/models/bin")
            emit("    curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /home/mohith/Project/Baxx/models/bin/cloudflared")
            emit("    chmod +x /home/mohith/Project/Baxx/models/bin/cloudflared")
            emit(f"  Then run in another terminal (or rerun `/ui remote` after installing):")
            emit(f"    cloudflared tunnel --url http://127.0.0.1:{actual_port}")
            emit(f"  And open: https://<your-tunnel>.trycloudflare.com/?token={tok}")
    else:
        opened = False
        detail = "headless"
        if not no_browser:
            opened, detail = launch_ai_profile_ui(baxx, srv, url)
        if opened:
            emit(f"  Opened exclusively in AI Browser Profile ({detail}).")
            emit("  Personal browsers are blocked from accessing this local Web UI.")
        else:
            emit(f"  Local browser auto-launch skipped ({detail}). Open this URL locally.")
    if not keep_open:
        emit("  (Closes automatically on your next prompt, /ui stop, /exit, or 'Close & Lock UI' in browser. Use '/ui keep' to keep it open.)\n")
    else:
        emit("  (Running in keep-open mode until '/ui stop' or '/exit'.)\n")


def _cmd_priority(baxx, rest):
    """View or set Baxx resource priority (/priority [low|mid|high|status])."""
    from core.compute.resource_mode import get_resource_profile, resolve_resource_mode, save_resource_mode

    arg = (rest or "").strip().lower()
    emit()
    if arg and arg not in ("status", "show", "info"):
        try:
            rt = getattr(baxx, "runtime", None)
            if rt is not None and hasattr(rt, "apply_resource_mode"):
                res = rt.apply_resource_mode(arg, restart=True)
                prof = res["profile"]
                rnote = " (restarted llama-server)" if res.get("restarted") else ""
            else:
                saved = save_resource_mode(arg)
                prof = get_resource_profile(saved)
                rnote = ""
            emit(f"  Resource priority set to: {prof['label']}{rnote}")
            emit(
                f"  Settings: accel={prof['accelerator']} | threads={prof['threads']} | "
                f"ctx={prof['context_size']} | nice={prof['nice_level']} | rag={prof['rag_device']} | "
                f"browser_headless={prof['browser_headless']}"
            )
        except ValueError as exc:
            emit(f"  {exc}")
    else:
        rt = getattr(baxx, "runtime", None)
        has_gpu = False
        if rt is not None and getattr(rt, "compute", None) is not None:
            snap = rt.compute.refresh()
            has_gpu = any(
                getattr(d, "available", False) and getattr(d.accelerator, "value", "cpu") != "cpu"
                for d in getattr(snap, "devices", ())
            )
        prof = get_resource_profile(resolve_resource_mode(), has_gpu=has_gpu)
        emit(f"  Resource priority: {prof['label']} (gpu_available={has_gpu})")
        emit(
            f"  Settings: accel={prof['accelerator']} | threads={prof['threads']} | "
            f"ctx={prof['context_size']} | nice={prof['nice_level']} | rag={prof['rag_device']} | "
            f"browser_headless={prof['browser_headless']}"
        )
        emit("  Switch anytime: /priority low | /priority mid | /priority high")
    emit()


def _cmd_privacy(baxx, rest):
    """View or set BAXX_PRIVACY_LEVEL for cloud API fallback (/privacy [local_only|no_training|any_free|any])."""
    from core.setup_wizard import cloud_fallback_status, set_privacy_level

    arg = (rest or "").strip().lower()
    emit()
    if arg:
        try:
            st = set_privacy_level(arg)
            emit(f"  Privacy level set to : {st['privacy_level']}")
        except ValueError as exc:
            emit(f"  Error: {exc}")
            emit()
            return
    else:
        st = cloud_fallback_status()
        emit(f"  Privacy level        : {st['privacy_level']}  (options: {', '.join(st['valid_privacy_levels'])})")
    provs = ", ".join(st["cloud_providers_configured"]) or "(none — set API keys in env)"
    state = "ACTIVE" if st["cloud_fallback_enabled"] else "BLOCKED"
    emit(f"  Cloud providers (env): {provs}")
    emit(f"  Cloud coding fallback: {state}")
    emit()
