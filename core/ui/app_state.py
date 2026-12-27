"""BaxxUIApp runtime state, session locks, RAM/slot guards, and live snapshot."""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import sqlite3
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from core.installer import RepoInstaller

from .app_accessors import _BaxxAppAccessorsMixin

logger = logging.getLogger(__name__)


class BaxxUIApp(_BaxxAppAccessorsMixin):
    def __init__(
        self,
        baxx: Any = None,
        installer: RepoInstaller | None = None,
        remote_enabled: bool = False,
        remote_token: str | None = None,
        allowed_remote_hosts: set[str] | None = None,
        ai_profile_only: bool = False,
        ai_profile_token: str | None = None,
        ram_probe: Any = None,
    ) -> None:
        if baxx is None:
            from baxx import Baxx
            baxx = Baxx()
        self.baxx = baxx
        self._fixed_installer = installer
        self._account_installers: dict[str, RepoInstaller] = {}
        self._account_chats: dict[str, Any] = {}
        self._account_attachments: dict[str, Any] = {}
        self._account_vaults: dict[str, Any] = {}
        self._account_web_apis: dict[str, Any] = {}
        self._account_browsers: dict[str, Any] = {}
        self._account_traces: dict[str, Any] = {}
        self._account_adaptive: dict[str, Any] = {}
        self._fallback_trace_bus = None
        self.csrf_token = secrets.token_urlsafe(24)
        self.remote_enabled = bool(remote_enabled)
        self.remote_token = (
            remote_token
            if remote_token
            else (secrets.token_urlsafe(18) if self.remote_enabled else None)
        )
        self.allowed_remote_hosts = {
            h.strip().lower() for h in (allowed_remote_hosts or set()) if h and h.strip()
        }
        self.remote_sessions: dict[str, dict[str, Any]] = {}
        self.remote_fail_count = 0
        self.ai_profile_only = bool(ai_profile_only)
        self.ai_profile_token = (
            ai_profile_token
            if ai_profile_token
            else (secrets.token_urlsafe(24) if self.ai_profile_only else None)
        )
        self.ai_profile_sessions: set[str] = set()
        self._ram_probe = ram_probe
        self.last_activity = time.monotonic()
        self.httpd: ThreadingHTTPServer | None = None
        self._closed = threading.Event()
        self._chat_lock = threading.Lock()
        self._tool_lock = threading.RLock()
        self._sessions_lock = threading.Lock()
        self._event_cond = threading.Condition()
        self._event_seq = 0
        self._pending_approval_traces: dict[str, str] = {}

    def issue_remote_session(self, user_agent: str = "") -> str:
        sid = secrets.token_urlsafe(24)
        now = time.time()
        with self._sessions_lock:
            self.remote_sessions[sid] = {
                "created_at": now,
                "last_seen": now,
                "user_agent": str(user_agent or "")[:120],
            }
            self.remote_fail_count = 0
        self.notify_change()
        return sid

    def revoke_remote_session(self, sid: str | None = None) -> int:
        with self._sessions_lock:
            if sid:
                for k in list(self.remote_sessions.keys()):
                    if secrets.compare_digest(sid, k):
                        self.remote_sessions.pop(k, None)
                        break
            remaining = len(self.remote_sessions)
        self.notify_change()
        return remaining

    def revoke_all_remote_sessions(self) -> None:
        with self._sessions_lock:
            self.remote_sessions.clear()
        self.notify_change()

    def enable_ai_profile_lock(self, token: str | None = None) -> str:
        """Restrict local Web UI HTTP access strictly to sessions launched in the Baxx AI browser profile."""
        with self._sessions_lock:
            self.ai_profile_only = True
            self.ai_profile_token = token or self.ai_profile_token or secrets.token_urlsafe(24)
            tok = self.ai_profile_token
        self.notify_change()
        return tok

    def issue_ai_profile_session(self) -> str:
        sid = secrets.token_urlsafe(24)
        with self._sessions_lock:
            self.ai_profile_sessions.add(sid)
        return sid

    def revoke_all_ai_profile_sessions(self) -> None:
        with self._sessions_lock:
            self.ai_profile_sessions.clear()
            self.ai_profile_token = None

    def available_ram_mb(self) -> int:
        if callable(self._ram_probe):
            return max(0, int(self._ram_probe()))
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            try:
                for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                    if line.startswith("MemAvailable:"):
                        kb = int(line.split()[1])
                        return max(0, kb // 1024)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
        return 4096

    def _wait_for_ram(
        self,
        min_free_mb: int,
        label: str = "tool",
        wait_timeout: float | None = None,
        emit: Any = None,
    ) -> bool:
        if min_free_mb <= 0:
            return True
        if wait_timeout is None:
            wait_timeout = float(os.environ.get("BAXX_RAM_WAIT_TIMEOUT_S", "120"))
        deadline = time.monotonic() + max(0.0, float(wait_timeout))
        notified = False
        while not self._closed.is_set():
            avail = self.available_ram_mb()
            if avail >= min_free_mb:
                return True
            # Best-effort reclaim of idle unowned resources while waiting
            rm = getattr(getattr(self.baxx, "activation_manager", None), "resource_manager", None)
            if rm is not None and callable(getattr(rm, "release_idle", None)):
                try:
                    rm.release_idle()
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                    logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
                avail = self.available_ram_mb()
                if avail >= min_free_mb:
                    return True
            if time.monotonic() >= deadline:
                return False
            if not notified and emit is not None:
                emit("status", {
                    "phase": "waiting_ram",
                    "message": f"Waiting for free RAM before running {label} ({avail} MB free, need {min_free_mb} MB)…",
                })
                notified = True
            self._closed.wait(timeout=0.35)
        return False

    def ensure_tool_usable(
        self,
        tool_name: str,
        capabilities: list[str] | None = None,
        *,
        required_ram_mb: int | None = None,
        wait_timeout: float | None = None,
        emit: Any = None,
    ) -> dict[str, Any]:
        """Reuse an already-active/in-use tool or lazily activate once RAM is free."""
        am = self.am
        if am is None:
            return {"ok": False, "state": "unavailable", "message": "Activation manager unavailable."}

        with self._tool_lock:
            rec = am.get_record(tool_name) if hasattr(am, "get_record") else None
            if rec is not None and getattr(getattr(rec, "state", None), "value", None) == "active":
                return {
                    "ok": True,
                    "reused": True,
                    "state": "active",
                    "message": f"Tool '{tool_name}' already active (shared across sessions).",
                }

            need_mb = required_ram_mb
            if need_mb is None:
                rm = getattr(am, "resource_manager", None)
                cr = self.cr
                est = 0
                if rm is not None and cr is not None:
                    seen_res: set[str] = set()
                    for b in cr.all():
                        if b.tool_name == tool_name and b.resource_name not in seen_res:
                            seen_res.add(b.resource_name)
                            try:
                                res = rm.registry.get(b.resource_name)
                                if res is not None and not getattr(res, "running", False):
                                    est += int(getattr(getattr(res, "spec", None), "memory_estimate_mb", 0) or 0)
                            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                                logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
                min_floor = int(os.environ.get("BAXX_MIN_FREE_RAM_MB", "128"))
                need_mb = est if est > 0 else min_floor

            if not self._wait_for_ram(need_mb, label=tool_name, wait_timeout=wait_timeout, emit=emit):
                avail = self.available_ram_mb()
                return {
                    "ok": False,
                    "state": "waiting_ram_timeout",
                    "message": f"Timed out waiting for free RAM for '{tool_name}' ({avail} MB free, need {need_mb} MB).",
                }

            res = am.activate_tool(tool_name, capabilities) if capabilities else am.activate_tool(tool_name)
            return {
                "ok": res.success,
                "reused": False,
                "state": res.state.value,
                "message": res.message,
            }

    def acquire_chat_slot(
        self,
        emit: Any = None,
        wait_timeout: float | None = None,
    ) -> bool:
        """Wait cleanly if another device holds the runtime/tool or if cold-start RAM is low."""
        if wait_timeout is None:
            wait_timeout = float(os.environ.get("BAXX_TURN_WAIT_TIMEOUT_S", "300"))
        deadline = time.monotonic() + max(1.0, float(wait_timeout))
        notified_busy = False
        while not self._closed.is_set():
            got = self._chat_lock.acquire(blocking=False)
            if not got:
                if not notified_busy and emit is not None:
                    emit("status", {
                        "phase": "waiting",
                        "message": "Tool / AI is currently busy with another session — waiting until free…",
                    })
                    notified_busy = True
                if time.monotonic() >= deadline:
                    return False
                got = self._chat_lock.acquire(timeout=0.2)
            if got:
                # Once lock is held, check cold-start RAM only if local LLM runtime isn't already loaded
                rt = getattr(self.baxx, "runtime", None)
                rt_proc = getattr(rt, "process", None) if rt is not None else None
                rt_running = rt_proc is not None and rt_proc.poll() is None
                if rt_running:
                    return True
                min_free = int(os.environ.get("BAXX_MIN_FREE_RAM_MB", "128"))
                if self._wait_for_ram(min_free, label="runtime/tool", wait_timeout=max(0.5, deadline - time.monotonic()), emit=emit):
                    return True
                self._chat_lock.release()
                return False
            if time.monotonic() >= deadline:
                return False
        return False

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def notify_change(self) -> None:
        with self._event_cond:
            self._event_seq += 1
            self._event_cond.notify_all()

    def build_live_snapshot(self) -> dict[str, Any]:
        from core.mcp.client import is_bwrap_available

        rt = getattr(self.baxx, "runtime", None)
        runtime_running = False
        if rt is not None:
            proc = getattr(rt, "_process", None)
            runtime_running = bool(
                getattr(rt, "is_running", lambda: False)()
                if callable(getattr(rt, "is_running", None))
                else (proc is not None and proc.poll() is None)
            )

        mcp_list: list[dict[str, Any]] = []
        if self.mcp is not None:
            for srv in self.mcp.list_servers():
                mcp_list.append({
                    "name": srv.name,
                    "enabled": bool(srv.enabled),
                    "connected": bool(self.mcp.is_connected(srv.name)),
                    "tools": len(self.mcp.all_tools(srv.name)),
                    "allow_network": bool(srv.allow_network),
                })

        active_acct = self.accounts.get_active()
        persona_mgr = self.persona
        pol = self.pol
        tools_summary = [
            {
                "name": s["name"],
                "permission": pol.resolve(s["name"]) if pol else "deny",
                "connected": s["connected"],
            }
            for s in mcp_list
        ]

        notes_sig = "0"
        try:
            vdir = self.account_paths.vault_dir
            if vdir and vdir.is_dir():
                h_notes = hashlib.sha1()
                n_cnt = 0
                for p in sorted(vdir.rglob("*.md")):
                    if p.is_symlink():
                        continue
                    rel = p.relative_to(vdir)
                    if rel.parts and rel.parts[0] == "Credentials":
                        continue
                    n_cnt += 1
                    try:
                        mt = p.stat().st_mtime_ns
                    except OSError:
                        mt = 0
                    h_notes.update(f"{rel}:{mt}|".encode("utf-8", errors="ignore"))
                notes_sig = f"{n_cnt}:{h_notes.hexdigest()[:12]}"
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/ui/server.py: %s", exc)

        rag_sig = "0:0"
        try:
            rdb = self.account_paths.rag_db
            if rdb and rdb.is_file():
                with sqlite3.connect(str(rdb), timeout=1.0) as conn:
                    row = conn.execute("SELECT COUNT(*), COALESCE(MAX(created_at), 0) FROM documents").fetchone()
                    if row:
                        rag_sig = f"{row[0]}:{row[1]}"
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/ui/server.py: %s", exc)

        vault_sig = "0:0:0"
        try:
            vst = self.secret_vault.status()
            vault_sig = f"{int(vst.get('initialized', False))}:{int(vst.get('unlocked', False))}:{vst.get('entries_count', 0)}"
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/ui/server.py: %s", exc)

        apis_sig = "0"
        try:
            h_api = hashlib.sha1()
            alist = self.web_api_manager.list_apis()
            for a in alist:
                h_api.update(f"{a['name']}:{int(a['enabled'])}:{int(a['credential_ready'])}:{a['rpd_used']}|".encode("utf-8"))
            apis_sig = f"{len(alist)}:{h_api.hexdigest()[:12]}"
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/ui/server.py: %s", exc)

        browser_sig = "0"
        try:
            ff_db = (self.account_paths.browser_profile_dir / "ui_firefox" / "cookies.sqlite")
            if ff_db.is_file():
                st_b = ff_db.stat()
                browser_sig = f"{st_b.st_mtime_ns}:{st_b.st_size}"
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/ui/server.py: %s", exc)

        return {
            "ok": True,
            "seq": self._event_seq,
            "notes_sig": notes_sig,
            "rag_sig": rag_sig,
            "vault_sig": vault_sig,
            "apis_sig": apis_sig,
            "browser_sig": browser_sig,
            "gate_mode": getattr(self.gate, "mode", "enforce"),
            "default_policy": getattr(pol, "default_policy", "deny"),
            "sandbox_mode": os.environ.get("BAXX_MCP_SANDBOX", "auto"),
            "bwrap_active": is_bwrap_available(),
            "runtime_running": runtime_running,
            "remote_enabled": self.remote_enabled,
            "remote_sessions_count": len(self.remote_sessions),
            "remote_standby": bool(self.remote_enabled and len(self.remote_sessions) == 0),
            "ai_profile_only": self.ai_profile_only,
            "available_ram_mb": self.available_ram_mb(),
            "active_account": self._serialize_account(active_acct),
            "accounts_count": len(self.accounts.list_accounts()),
            "reports_count": self.reports.count_reports(),
            "active_chat_id": self.chats.get_active_chat()["id"],
            "chats_count": self.chats.list_view().get("total_count", 1),
            "persona": persona_mgr.state.to_dict() if persona_mgr is not None else None,
            "mcp_servers": mcp_list,
            "tools_summary": tools_summary,
            "audit_tail": self.read_audit_tail(12),
        }

    def _close_fallback_trace_bus(self) -> None:
        bus = self._fallback_trace_bus
        self._fallback_trace_bus = None
        if bus is not None:
            bus.close()

    def request_shutdown(self) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        self._close_fallback_trace_bus()
        if getattr(self.baxx, "secret_vault", None) is not None:
            try:
                self.baxx.secret_vault.lock()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
        for v in self._account_vaults.values():
            try:
                v.lock()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
        self.revoke_all_remote_sessions()
        self.revoke_all_ai_profile_sessions()
        srv = self.httpd
        b = self.baxx

        def _stop() -> None:
            tproc = getattr(b, "_ui_tunnel_proc", None) if b is not None else None
            if tproc is not None:
                try:
                    tproc.terminate()
                    tproc.wait(timeout=3)
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
                    try:
                        tproc.kill()
                    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                        logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
            try:
                if srv is not None:
                    srv.shutdown()
                    srv.server_close()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
            if b is not None:
                try:
                    b._ui_server = None
                    b._ui_url = None
                    b._ui_keep = False
                    b._ui_tunnel_proc = None
                    b._ui_remote_url = None
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                    logger.debug("Fallback skipped in core/ui/server.py: %s", exc)

        threading.Thread(target=_stop, daemon=True).start()
