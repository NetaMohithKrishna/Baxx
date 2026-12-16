"""Local-only (127.0.0.1) HTTP server & REST API for Baxx Tool Installer & Permissions UI."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict
from email.parser import BytesParser
from email.policy import default as email_policy
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from core.installer import (
    RepoInstaller,
    get_catalog_entry,
    install_mcp_pack,
    search_catalog,
    search_mcp_packs,
)
from core.integration.security import redact_secrets

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"
STATIC_INSPECTOR = Path(__file__).resolve().parent / "static" / "inspector.html"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB upload cap
_REMOTE_COOKIE_NAME = "baxx_remote_session"
_AI_PROFILE_COOKIE_NAME = "baxx_ai_profile_session"
_TRYCLOUDFLARE_RE = re.compile(r"https://[A-Za-z0-9-]+\.trycloudflare\.com\b")

_REMOTE_LOGIN_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Baxx Remote Unlock</title>
<style>
  body { margin:0; font-family:Inter,system-ui,-apple-system,sans-serif; background:#131316; color:#ececf1; min-height:100dvh; display:grid; place-items:center; padding:16px; }
  .card { width:100%; max-width:390px; background:#1e1e24; border:1px solid rgba(255,255,255,0.12); border-radius:14px; padding:22px; box-shadow:0 12px 36px rgba(0,0,0,0.45); }
  h1 { margin:0 0 8px 0; font-size:1.25rem; }
  p { margin:0 0 16px 0; color:#9a9aa6; font-size:0.9rem; line-height:1.45; }
  input { width:100%; box-sizing:border-box; padding:12px 14px; border-radius:10px; border:1px solid rgba(255,255,255,0.16); background:#131316; color:#ececf1; font-size:1rem; margin-bottom:12px; }
  button { width:100%; padding:12px 16px; border-radius:10px; border:0; background:#8ab4f8; color:#111; font-weight:600; font-size:0.98rem; cursor:pointer; }
  button:disabled { opacity:0.65; cursor:wait; }
  .err { color:#f87171; font-size:0.86rem; min-height:1.2em; margin-top:10px; }
</style>
</head>
<body>
  <div class="card">
    <h1>Baxx Remote Access</h1>
    <p>Enter the session passcode printed in your Baxx terminal to unlock your workbench on this device.</p>
    <form id="login-form">
      <input id="tok" type="password" autocomplete="current-password" placeholder="Session passcode" required autofocus>
      <button id="btn" type="submit">Unlock Baxx UI</button>
      <div id="err" class="err"></div>
    </form>
  </div>
<script>
document.getElementById("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = document.getElementById("btn");
  const err = document.getElementById("err");
  const tok = document.getElementById("tok").value.trim();
  err.textContent = "";
  btn.disabled = true;
  try {
    const r = await fetch("/api/remote/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: tok })
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || "Invalid passcode");
    window.location.replace("/");
  } catch (ex) {
    err.textContent = ex.message || "Unlock failed";
    btn.disabled = false;
  }
});
</script>
</body>
</html>
"""


def _extract_baxx_reply(raw_stdout: str) -> str:
    """Extract clean assistant output from captured handle() stdout, stripping runtime noise."""
    raw = (raw_stdout or "").strip()
    if not raw:
        return ""
    for marker in ("\nBaxx:\n", "\nBaxx: "):
        idx = raw.rfind(marker)
        if idx != -1:
            return raw[idx + len(marker) :].strip()
    if raw.startswith("Baxx:\n"):
        return raw[6:].rstrip()
    if raw.startswith("Baxx: "):
        return raw[6:].strip()
    noise_prefixes = (
        "Thinking...",
        "Compute plan:",
        "Starting local LLM runtime...",
        "Local LLM ready in ",
    )
    kept = [
        ln for ln in raw.splitlines()
        if not any(ln.lstrip().startswith(p) for p in noise_prefixes)
    ]
    return "\n".join(kept).strip()


def _parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], tuple[str, bytes] | None]:
    """Parse multipart/form-data without deprecated cgi module."""
    raw_msg = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
        + body
    )
    msg = BytesParser(policy=email_policy).parsebytes(raw_msg)
    if not msg.is_multipart():
        raise ValueError("Expected multipart/form-data payload.")

    fields: dict[str, str] = {}
    file_part: tuple[str, bytes] | None = None

    for part in msg.iter_parts():
        disp = part.get("Content-Disposition", "")
        if "form-data" not in disp:
            continue
        name = part.get_param("name", header="Content-Disposition")
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename:
            clean_name = Path(str(filename).replace("\\", "/")).name
            file_part = (clean_name, payload)
        elif name:
            fields[str(name)] = payload.decode("utf-8", errors="replace").strip()

    return fields, file_part


class BaxxUIApp:
    """Holds shared Baxx managers and RepoInstaller for UI handlers."""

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
            except Exception:
                pass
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
                except Exception:
                    pass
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
                            except Exception:
                                pass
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
        except Exception:
            pass

        rag_sig = "0:0"
        try:
            rdb = self.account_paths.rag_db
            if rdb and rdb.is_file():
                with sqlite3.connect(str(rdb), timeout=1.0) as conn:
                    row = conn.execute("SELECT COUNT(*), COALESCE(MAX(created_at), 0) FROM documents").fetchone()
                    if row:
                        rag_sig = f"{row[0]}:{row[1]}"
        except Exception:
            pass

        vault_sig = "0:0:0"
        try:
            vst = self.secret_vault.status()
            vault_sig = f"{int(vst.get('initialized', False))}:{int(vst.get('unlocked', False))}:{vst.get('entries_count', 0)}"
        except Exception:
            pass

        apis_sig = "0"
        try:
            h_api = hashlib.sha1()
            alist = self.web_api_manager.list_apis()
            for a in alist:
                h_api.update(f"{a['name']}:{int(a['enabled'])}:{int(a['credential_ready'])}:{a['rpd_used']}|".encode("utf-8"))
            apis_sig = f"{len(alist)}:{h_api.hexdigest()[:12]}"
        except Exception:
            pass

        browser_sig = "0"
        try:
            ff_db = (self.account_paths.browser_profile_dir / "ui_firefox" / "cookies.sqlite")
            if ff_db.is_file():
                st_b = ff_db.stat()
                browser_sig = f"{st_b.st_mtime_ns}:{st_b.st_size}"
        except Exception:
            pass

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

    def request_shutdown(self) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        if getattr(self.baxx, "secret_vault", None) is not None:
            try:
                self.baxx.secret_vault.lock()
            except Exception:
                pass
        for v in self._account_vaults.values():
            try:
                v.lock()
            except Exception:
                pass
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
                except Exception:
                    try:
                        tproc.kill()
                    except Exception:
                        pass
            try:
                if srv is not None:
                    srv.shutdown()
                    srv.server_close()
            except Exception:
                pass
            if b is not None:
                try:
                    b._ui_server = None
                    b._ui_url = None
                    b._ui_keep = False
                    b._ui_tunnel_proc = None
                    b._ui_remote_url = None
                except Exception:
                    pass

        threading.Thread(target=_stop, daemon=True).start()

    @property
    def im(self):
        return getattr(self.baxx, "integration_manager", None)

    @property
    def cr(self):
        return getattr(self.baxx, "capability_registry", None)

    @property
    def am(self):
        return getattr(self.baxx, "activation_manager", None)

    @property
    def gate(self):
        return getattr(self.baxx, "tool_gate", None)

    @property
    def pol(self):
        return getattr(self.gate, "policy", None) if self.gate else None

    @property
    def mcp(self):
        mgr = getattr(self.baxx, "mcp_manager", None)
        if mgr is not None and getattr(mgr, "secret_vault", None) is None:
            mgr.secret_vault = self.secret_vault
        return mgr

    @property
    def accounts(self):
        am = getattr(self.baxx, "account_manager", None)
        if am is None:
            from core.accounts import AccountManager
            am = AccountManager()
            if self.baxx is not None:
                self.baxx.account_manager = am
        return am

    @property
    def account_paths(self):
        ap = getattr(self.baxx, "account_paths", None)
        if ap is not None:
            return ap
        return self.accounts.get_paths()

    @property
    def installer(self) -> RepoInstaller:
        if self._fixed_installer is not None:
            return self._fixed_installer
        paths = self.account_paths
        inst = self._account_installers.get(paths.account_id)
        if inst is None:
            inst = RepoInstaller(
                staging_dir=paths.staging_dir,
                install_dir=paths.installed_tools_dir,
                audit_path=paths.audit_file,
            )
            self._account_installers[paths.account_id] = inst
        return inst

    def switch_account(self, account_id: str):
        if hasattr(self.baxx, "switch_account"):
            acct = self.baxx.switch_account(account_id)
        else:
            acct = self.accounts.set_active(account_id)
        self.notify_change()
        return acct

    @property
    def persona(self):
        pm = getattr(self.baxx, "persona", None)
        if pm is None:
            from core.persona import PersonaManager
            pm = PersonaManager(path=self.account_paths.persona_file)
            if self.baxx is not None:
                self.baxx.persona = pm
        return pm

    @property
    def reports(self):
        rm = getattr(self.baxx, "report_manager", None)
        if rm is None:
            from core.reports import ReportManager
            rm = ReportManager(path=self.account_paths.reports_file)
            if self.baxx is not None:
                self.baxx.report_manager = rm
        return rm

    @property
    def chats(self):
        cs = getattr(self.baxx, "chat_store", None)
        if cs is not None:
            return cs
        paths = self.account_paths
        cs = self._account_chats.get(paths.account_id)
        if cs is None:
            from core.chats import ChatStore
            cs = ChatStore(chats_dir=paths.chats_dir)
            self._account_chats[paths.account_id] = cs
            if self.baxx is not None:
                try:
                    self.baxx.chat_store = cs
                except Exception:
                    pass
        return cs

    @property
    def attachments(self):
        paths = self.account_paths
        am = self._account_attachments.get(paths.account_id)
        if am is None:
            from core.attachments import AttachmentManager
            am = AttachmentManager(attachments_dir=paths.attachments_dir)
            self._account_attachments[paths.account_id] = am
        return am

    @property
    def secret_vault(self):
        if getattr(self.baxx, "secret_vault", None) is not None and not self._account_vaults:
            if getattr(self.baxx, "account_paths", None) == self.account_paths:
                return self.baxx.secret_vault
        paths = self.account_paths
        sv = self._account_vaults.get(paths.account_id)
        if sv is None:
            from core.vault import SecretVault
            sv = SecretVault(path=paths.vault_secrets_file, obsidian_dir=paths.vault_dir)
            self._account_vaults[paths.account_id] = sv
        return sv

    @property
    def web_api_manager(self):
        if getattr(self.baxx, "web_api_manager", None) is not None and not self._account_web_apis:
            if getattr(self.baxx, "account_paths", None) == self.account_paths:
                return self.baxx.web_api_manager
        paths = self.account_paths
        wm = self._account_web_apis.get(paths.account_id)
        if wm is None:
            from core.apis import WebAPIManager
            wm = WebAPIManager(path=paths.web_apis_file, secret_vault=self.secret_vault)
            self._account_web_apis[paths.account_id] = wm
        return wm

    @property
    def browser_manager(self):
        if getattr(self.baxx, "browser_manager", None) is not None and not self._account_browsers:
            if getattr(self.baxx, "account_paths", None) == self.account_paths:
                return self.baxx.browser_manager
        paths = self.account_paths
        bm = self._account_browsers.get(paths.account_id)
        if bm is None:
            from core.browser import BrowserProfileManager
            bm = BrowserProfileManager(profile_dir=paths.browser_profile_dir, secret_vault=self.secret_vault)
            self._account_browsers[paths.account_id] = bm
        return bm

    @property
    def trace_bus(self):
        tb = getattr(self.baxx, "trace_bus", None)
        if tb is not None:
            return tb
        if self._fallback_trace_bus is None:
            from core.trace_store import TraceLiveBus
            self._fallback_trace_bus = TraceLiveBus()
        return self._fallback_trace_bus

    @property
    def trace_store(self):
        if getattr(self.baxx, "trace_store", None) is not None and not self._account_traces:
            if getattr(self.baxx, "account_paths", None) == self.account_paths:
                return self.baxx.trace_store
        paths = self.account_paths
        ts = self._account_traces.get(paths.account_id)
        if ts is None:
            from core.trace_store import TraceDocumentStore
            ts = TraceDocumentStore(traces_dir=paths.root / "traces")
            self._account_traces[paths.account_id] = ts
        return ts

    @property
    def adaptive(self):
        if getattr(self.baxx, "adaptive", None) is not None and not self._account_adaptive:
            if getattr(self.baxx, "account_paths", None) == self.account_paths:
                return self.baxx.adaptive
        paths = self.account_paths
        adp = self._account_adaptive.get(paths.account_id)
        if adp is None:
            from core.adaptive import AdaptiveHookPipeline
            adp = AdaptiveHookPipeline(paths.root / "adaptive")
            self._account_adaptive[paths.account_id] = adp
        return adp

    def _serialize_account(self, acct) -> dict[str, Any]:
        d = dict(acct) if isinstance(acct, dict) else asdict(acct)
        paths = self.accounts.get_paths(d["id"])
        d["data_dir"] = str(paths.root)
        d["vault_dir"] = str(paths.vault_dir)
        d["rag_db"] = str(paths.rag_db)
        return d

    def read_audit_tail(self, limit: int = 50) -> list[dict[str, Any]]:
        audit_path = getattr(getattr(self.gate, "audit", None), "path", None) or self.installer.audit.path
        p = Path(audit_path)
        if not p.exists():
            return []
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
            out = []
            for ln in reversed(lines):
                try:
                    out.append(json.loads(ln))
                except json.JSONDecodeError:
                    continue
            return out
        except OSError:
            return []


class _BaxxHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64


def make_handler(app: BaxxUIApp):
    """Create a request handler bound to the given BaxxUIApp."""

    class BaxxUIHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return  # keep interactive Baxx CLI clean

        def _req_host(self) -> str:
            return (self.headers.get("Host") or "").split(":", 1)[0].strip("[]").lower()

        def _is_remote_request(self) -> bool:
            host_hdr = self._req_host()
            if host_hdr and host_hdr not in ("127.0.0.1", "localhost"):
                return True
            return any(
                bool((self.headers.get(h) or "").strip())
                for h in ("CF-Connecting-IP", "X-Forwarded-Host", "X-Forwarded-For")
            )

        def _extract_cookie_value(self, cookie_name: str) -> str:
            raw_cookie = self.headers.get("Cookie") or ""
            if not raw_cookie:
                return ""
            c = SimpleCookie()
            try:
                c.load(raw_cookie)
                morsel = c.get(cookie_name)
                return morsel.value if morsel else ""
            except Exception:
                return ""

        def _extract_remote_cookie_sid(self) -> str:
            return self._extract_cookie_value(_REMOTE_COOKIE_NAME)

        def _is_ai_profile_authenticated(self) -> bool:
            if not app.ai_profile_only:
                return True
            sid = self._extract_cookie_value(_AI_PROFILE_COOKIE_NAME)
            if not sid:
                return False
            with app._sessions_lock:
                for k in list(app.ai_profile_sessions):
                    if secrets.compare_digest(sid, k):
                        return True
            return False

        def _require_ai_profile_if_needed(self) -> bool:
            if self._is_remote_request() or not app.ai_profile_only:
                return True
            if self._is_ai_profile_authenticated():
                return True
            self._send_json(
                {
                    "error": (
                        "Baxx Web UI is restricted to the dedicated Baxx AI Browser Profile. "
                        "Launch via `/ui` or `baxx ui`."
                    )
                },
                HTTPStatus.FORBIDDEN,
            )
            return False

        def _check_ui_gate(self, tool: str, capability: str, detail: str = "") -> tuple[bool, str]:
            """Gate check for explicit user-triggered Web UI endpoints (never prompts CLI stdin)."""
            if app.gate is None or getattr(app.gate, "mode", "enforce") != "enforce":
                return True, "no-gate"
            a_ok, a_reason = app.gate.check_activation(tool)
            if not a_ok:
                app.gate.audit.log("tool_check", tool, "deny", a_reason, detail)
                return False, a_reason
            p_ok, p_reason = app.gate.check_permission(tool)
            if not p_ok:
                app.gate.audit.log("tool_check", tool, "deny", p_reason, detail)
                return False, p_reason
            pol = app.pol.resolve(tool, capability=capability) if app.pol is not None else "allow"
            if pol == "deny":
                app.gate.audit.log("tool_check", tool, "deny", "policy:deny", detail)
                return False, "policy:deny"
            if pol == "ask":
                app.gate.audit.log("tool_check", tool, "allow", "ui:direct_action", detail)
                return True, "ui:direct_action"
            return True, "policy:allow"

        def _is_remote_authenticated(self) -> bool:
            if not app.remote_enabled or not app.remote_token:
                return False
            auth = (self.headers.get("Authorization") or "").strip()
            if auth.lower().startswith("bearer "):
                if secrets.compare_digest(auth[7:].strip(), app.remote_token):
                    return True
            sid = self._extract_remote_cookie_sid()
            if sid:
                with app._sessions_lock:
                    for k, meta in list(app.remote_sessions.items()):
                        if secrets.compare_digest(sid, k):
                            meta["last_seen"] = time.time()
                            return True
            return False

        def _remote_cookie_header(self, sid: str, max_age: int | None = None) -> str:
            proto = (self.headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower()
            sec = "; Secure" if proto == "https" else ""
            age = f"; Max-Age={max_age}" if max_age is not None else ""
            return f"{_REMOTE_COOKIE_NAME}={sid}; Path=/; HttpOnly; SameSite=Lax{age}{sec}"

        def _check_local_host(self) -> bool:
            host_hdr = self._req_host()
            if not host_hdr or host_hdr in ("127.0.0.1", "localhost"):
                return True
            if app.remote_enabled and (
                not app.allowed_remote_hosts or host_hdr in app.allowed_remote_hosts
            ):
                return True
            self._send_json({"error": "Forbidden host header"}, HTTPStatus.FORBIDDEN)
            return False

        def _check_origin_only(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip()
            if not origin:
                return True
            op = urlparse(origin)
            ohost = (op.hostname or "").lower()
            req_host = self._req_host()
            if ohost in ("127.0.0.1", "localhost"):
                return True
            if app.remote_enabled and req_host and ohost == req_host:
                return True
            self._send_json({"error": "Blocked cross-origin request"}, HTTPStatus.FORBIDDEN)
            return False

        def _check_csrf_and_origin(self) -> bool:
            if not self._check_origin_only():
                return False
            tok = (self.headers.get("X-Baxx-CSRF") or "").strip()
            if not tok or not secrets.compare_digest(tok, app.csrf_token):
                self._send_json({"error": "Missing or invalid CSRF token"}, HTTPStatus.FORBIDDEN)
                return False
            return True

        def _require_remote_auth_if_needed(self) -> bool:
            if not self._is_remote_request():
                return self._require_ai_profile_if_needed()
            if not app.remote_enabled:
                self._send_json({"error": "Remote access disabled"}, HTTPStatus.FORBIDDEN)
                return False
            if self._is_remote_authenticated():
                return True
            self._send_json({"error": "Remote authentication required"}, HTTPStatus.UNAUTHORIZED)
            return False

        def _send_security_headers(self, cache_control: str = "no-store") -> None:
            self.close_connection = True
            self.send_header("Connection", "close")
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'",
            )

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            if isinstance(data, dict) and "error" in data and isinstance(data["error"], str):
                data = {**data, "error": redact_secrets(data["error"])}
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(body)
                if getattr(self, "command", "") == "POST" and status == HTTPStatus.OK:
                    app.notify_change()
            except (BrokenPipeError, ConnectionResetError):
                return

        def _start_sse(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("X-Accel-Buffering", "no")
            self._send_security_headers(cache_control="no-cache, no-store")
            self.end_headers()
            self.close_connection = True

        def _send_sse(self, event: str, payload: Any) -> bool:
            chunk = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
            try:
                self.wfile.write(chunk)
                self.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError, OSError):
                return False

        def _run_chat_turn(
            self,
            msg: str,
            approved_once: set[str],
            emit: Any = None,
        ) -> dict[str, Any]:
            pending_approval: dict[str, Any] | None = None
            streamed_parts: list[str] = []
            buf = io.StringIO()
            t0 = time.perf_counter()

            def _emit(ev: str, data_obj: dict[str, Any]) -> None:
                if emit is not None:
                    emit(ev, data_obj)

            if not app.acquire_chat_slot(emit=emit):
                raise RuntimeError(
                    "Timed out waiting for active tool / free RAM. Please retry in a moment."
                )
            if True:
                prev_quiet = getattr(app.baxx, "quiet_telemetry", False)
                prev_web_ui = getattr(app.baxx, "_in_web_ui", False)
                prev_suppress_chat = getattr(app.baxx, "_suppress_chat_store", False)
                pol = app.pol
                prev_confirm = getattr(pol, "confirm_interactive", None) if pol else None
                rt = getattr(app.baxx, "runtime", None)
                prev_rt_start = getattr(rt, "start", None) if rt is not None else None
                llm_obj = getattr(app.baxx, "llm", None)
                prev_llm_gen = getattr(llm_obj, "generate", None) if llm_obj is not None else None
                mcp_obj = app.mcp
                prev_mcp_call = getattr(mcp_obj, "call_tool", None) if mcp_obj is not None else None
                prev_coding_fn = getattr(app.baxx, "_handle_coding_task", None)

                def _web_confirm(tool: str, capability: str | None = None, detail: str = "") -> bool:
                    nonlocal pending_approval
                    if tool in approved_once or (capability and capability in approved_once):
                        return True
                    if pending_approval is None:
                        pending_approval = {
                            "tool": tool,
                            "capability": capability or "",
                            "detail": detail,
                        }
                        _emit("approval", pending_approval)
                    return False

                def _rt_start_hook(*a: Any, **kw: Any) -> Any:
                    _emit("status", {"phase": "runtime", "message": "Starting local AI engine…"})
                    assert prev_rt_start is not None
                    return prev_rt_start(*a, **kw)

                def _mcp_call_hook(server_name: str, tool_name: str, *a: Any, **kw: Any) -> Any:
                    _emit("tool", {
                        "server": server_name,
                        "tool": tool_name,
                        "state": "running",
                        "message": f"Running mcp:{server_name}:{tool_name}…",
                    })
                    assert prev_mcp_call is not None
                    out = prev_mcp_call(server_name, tool_name, *a, **kw)
                    _emit("tool", {
                        "server": server_name,
                        "tool": tool_name,
                        "state": "done" if getattr(out, "ok", False) else "error",
                    })
                    return out

                def _llm_gen_hook(prompt: str, *a: Any, **kw: Any) -> str:
                    internal_json_markers = (
                        "Available MCP tools:\n",
                        "Break the user's request into a small JSON todo list",
                        "OUTPUT SCHEMA",
                        "Return ONLY valid JSON",
                    )
                    if emit is not None and any(m in prompt for m in internal_json_markers):
                        if "Available MCP tools:\n" in prompt:
                            _emit("status", {"phase": "mcp_select", "message": "Selecting matching MCP tool…"})
                        assert prev_llm_gen is not None
                        return prev_llm_gen(prompt, *a, **kw)
                    gen_stream = getattr(llm_obj, "generate_stream", None)
                    if emit is not None and callable(gen_stream):
                        _emit("status", {"phase": "streaming", "message": "Generating response…"})
                        chunks: list[str] = []
                        for piece in gen_stream(prompt, *a, **kw):
                            chunks.append(piece)
                            streamed_parts.append(piece)
                            _emit("delta", {"text": piece})
                        return "".join(chunks).strip()
                    assert prev_llm_gen is not None
                    return prev_llm_gen(prompt, *a, **kw)

                def _coding_hook(prompt_text: str, *a: Any, **kw: Any) -> Any:
                    _emit("status", {"phase": "agent", "message": "Running autonomous coding agent (planning & editing)…"})
                    assert prev_coding_fn is not None
                    return prev_coding_fn(prompt_text, *a, **kw)

                try:
                    _emit("status", {"phase": "routing", "message": "Analyzing prompt & tools…"})
                    app.baxx.quiet_telemetry = True
                    app.baxx._in_web_ui = True
                    app.baxx._suppress_chat_store = True
                    try:
                        _ac_meta = app.chats.get_active_chat()
                        app.baxx._web_chat_meta = {
                            "chat_id": str(_ac_meta.get("id") or ""),
                            "chat_title": str(_ac_meta.get("title") or "New Chat"),
                        }
                    except Exception:
                        app.baxx._web_chat_meta = None
                    if pol is not None and prev_confirm is not None:
                        pol.confirm_interactive = _web_confirm
                    if emit is not None and prev_rt_start is not None:
                        rt.start = _rt_start_hook
                    if emit is not None and prev_mcp_call is not None:
                        mcp_obj.call_tool = _mcp_call_hook
                    if emit is not None and prev_llm_gen is not None:
                        llm_obj.generate = _llm_gen_hook
                    if emit is not None and prev_coding_fn is not None:
                        app.baxx._handle_coding_task = _coding_hook

                    with contextlib.redirect_stdout(buf):
                        app.baxx.handle(msg)
                finally:
                    app.baxx.quiet_telemetry = prev_quiet
                    app.baxx._in_web_ui = prev_web_ui
                    app.baxx._suppress_chat_store = prev_suppress_chat
                    if pol is not None and prev_confirm is not None:
                        pol.confirm_interactive = prev_confirm
                    if rt is not None and prev_rt_start is not None:
                        rt.start = prev_rt_start
                    if mcp_obj is not None and prev_mcp_call is not None:
                        mcp_obj.call_tool = prev_mcp_call
                    if llm_obj is not None and prev_llm_gen is not None:
                        llm_obj.generate = prev_llm_gen
                    if prev_coding_fn is not None:
                        app.baxx._handle_coding_task = prev_coding_fn
                    app._chat_lock.release()

            raw_reply = _extract_baxx_reply(buf.getvalue())
            if not raw_reply and streamed_parts:
                raw_reply = "".join(streamed_parts).strip()
            active = app.accounts.get_active()
            last_trace = getattr(app.baxx, "_last_turn_trace", None)
            tel_summary = last_trace.get("telemetry") if isinstance(last_trace, dict) else None
            duration_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            meta_text = f"{int(round(duration_ms))} ms"
            saved_chat = None
            exported_attachments: list[dict[str, Any]] = []
            if pending_approval is None:
                try:
                    exported_attachments = app.attachments.maybe_export_from_reply(
                        raw_reply or "",
                        user_prompt=msg,
                    )
                except Exception:
                    exported_attachments = []
                try:
                    saved_chat = app.chats.append_turn(
                        msg,
                        raw_reply or "(done)",
                        meta_text=meta_text,
                        attachments=exported_attachments,
                    )
                except Exception:
                    saved_chat = None
            saved_trace_id = None
            fin_turn = getattr(app.baxx, "_last_finished_trace", None)
            if isinstance(fin_turn, dict):
                try:
                    target_chat = saved_chat or app.chats.get_active_chat()
                    fin_turn["chat_id"] = str(target_chat.get("id") or fin_turn.get("chat_id") or "")
                    fin_turn["chat_title"] = str(target_chat.get("title") or fin_turn.get("chat_title") or "New Chat")
                    saved_doc = app.trace_store.save_turn(fin_turn)
                    saved_trace_id = saved_doc.get("trace_id")
                    app.trace_bus.notify_saved(saved_trace_id)
                except Exception:
                    saved_trace_id = None
            app.notify_change()
            return {
                "ok": True,
                "reply": raw_reply or "(done)",
                "attachments": exported_attachments,
                "approval_needed": pending_approval,
                "active_account": app._serialize_account(active),
                "active_chat_id": saved_chat["id"] if saved_chat else app.chats.get_active_chat()["id"],
                "active_chat_title": saved_chat.get("title", "New Chat") if saved_chat else None,
                "chats_view": app.chats.list_view(),
                "telemetry": tel_summary,
                "duration_ms": duration_ms,
                "trace_id": saved_trace_id,
            }

        def _send_html(self, html_bytes: bytes, status: int = HTTPStatus.OK) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(html_bytes)

        def _read_body(self) -> bytes:
            raw_len = self.headers.get("Content-Length") or "0"
            try:
                length = int(raw_len)
            except ValueError:
                raise ValueError("Invalid Content-Length")
            if length < 0 or length > MAX_UPLOAD_BYTES:
                raise PermissionError(f"Payload exceeds {MAX_UPLOAD_BYTES // (1024*1024)} MB limit.")
            return self.rfile.read(length)

        def _read_json(self) -> dict[str, Any]:
            raw = self._read_body()
            if not raw:
                return {}
            obj = json.loads(raw.decode("utf-8"))
            if not isinstance(obj, dict):
                raise ValueError("Expected JSON object.")
            return obj

        def do_GET(self) -> None:
            if not self._check_local_host():
                return
            app.touch()
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                if path == "/favicon.ico":
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self._send_security_headers()
                    self.end_headers()
                    return

                if path in ("/", "/index.html", "/inspector"):
                    if self._is_remote_request() and not self._is_remote_authenticated():
                        qs = parse_qs(parsed.query)
                        q_tok = (qs.get("token") or [""])[0].strip()
                        if q_tok and app.remote_token and secrets.compare_digest(q_tok, app.remote_token):
                            sid = app.issue_remote_session(self.headers.get("User-Agent") or "")
                            self.send_response(HTTPStatus.FOUND)
                            self.send_header("Set-Cookie", self._remote_cookie_header(sid))
                            self.send_header("Location", path if path == "/inspector" else "/")
                            self._send_security_headers()
                            self.end_headers()
                            return
                        self._send_html(_REMOTE_LOGIN_HTML.encode("utf-8"))
                        return
                    if not self._is_remote_request() and app.ai_profile_only and not self._is_ai_profile_authenticated():
                        qs = parse_qs(parsed.query)
                        ui_tok = (qs.get("ui_token") or [""])[0].strip()
                        if ui_tok and app.ai_profile_token and secrets.compare_digest(ui_tok, app.ai_profile_token):
                            ai_sid = app.issue_ai_profile_session()
                            self.send_response(HTTPStatus.FOUND)
                            self.send_header(
                                "Set-Cookie",
                                f"{_AI_PROFILE_COOKIE_NAME}={ai_sid}; Path=/; HttpOnly; SameSite=Strict",
                            )
                            self.send_header("Location", path if path == "/inspector" else "/")
                            self._send_security_headers()
                            self.end_headers()
                            return
                        blocked_html = (
                            "<!doctype html><html><body style='background:#131316;color:#ececf1;font-family:sans-serif;padding:40px;'>"
                            "<h2>Baxx Web UI Locked to AI Browser Profile</h2>"
                            "<p>Direct access from regular browsers is disabled. Launch Baxx Web UI via <code>/ui</code> or <code>baxx ui</code>.</p>"
                            "</body></html>"
                        ).encode("utf-8")
                        self._send_html(blocked_html, status=HTTPStatus.FORBIDDEN)
                        return
                    asset = STATIC_INSPECTOR if path == "/inspector" else STATIC_INDEX
                    if not asset.is_file():
                        self._send_json({"error": "UI assets missing"}, HTTPStatus.NOT_FOUND)
                        return
                    html_text = asset.read_text(encoding="utf-8")
                    html_text = html_text.replace("__BAXX_CSRF__", app.csrf_token)
                    self._send_html(html_text.encode("utf-8"))
                    return

                if path == "/api/health":
                    is_rem = self._is_remote_request()
                    if is_rem and not self._is_remote_authenticated():
                        self._send_json({
                            "ok": True,
                            "remote_auth_required": True,
                            "remote_standby": bool(app.remote_enabled and len(app.remote_sessions) == 0),
                        })
                        return
                    from core.mcp.client import is_bwrap_available
                    self._send_json({
                        "ok": True,
                        "gate_mode": getattr(app.gate, "mode", "enforce"),
                        "sandbox_mode": os.environ.get("BAXX_MCP_SANDBOX", "auto"),
                        "bwrap_active": is_bwrap_available(),
                        "remote_enabled": app.remote_enabled,
                        "is_remote_client": is_rem,
                        "remote_sessions_count": len(app.remote_sessions),
                        "remote_standby": bool(app.remote_enabled and len(app.remote_sessions) == 0),
                    })
                    return

                if not self._require_remote_auth_if_needed():
                    return

                if path == "/api/tools":
                    from core.mcp.client import is_bwrap_available
                    tools = app.installer.list_tools_status(
                        integration_manager=app.im,
                        capability_registry=app.cr,
                        activation_manager=app.am,
                        permission_policy=app.pol,
                    )
                    self._send_json({
                        "gate_mode": getattr(app.gate, "mode", "enforce"),
                        "default_policy": getattr(app.pol, "default_policy", "deny"),
                        "sandbox_mode": os.environ.get("BAXX_MCP_SANDBOX", "auto"),
                        "bwrap_active": is_bwrap_available(),
                        "tools": tools,
                    })
                    return

                if path == "/api/audit":
                    self._send_json({"events": app.read_audit_tail(50)})
                    return

                if path == "/api/traces":
                    qs = parse_qs(urlparse(self.path).query)
                    chat_id = (qs.get("chat_id") or [""])[0].strip()
                    q = (qs.get("q") or [""])[0].strip()
                    try:
                        lim = max(1, min(int((qs.get("limit") or ["80"])[0]), 200))
                    except ValueError:
                        lim = 80
                    self._send_json({
                        "ok": True,
                        "traces_dir": str(app.trace_store.traces_dir),
                        "documents": app.trace_store.list_documents(limit=lim, chat_id=chat_id, q=q),
                        "live": app.trace_bus.snapshot(),
                    })
                    return

                if path == "/api/traces/doc":
                    qs = parse_qs(urlparse(self.path).query)
                    tid = (qs.get("id") or [""])[0].strip()
                    fmt = (qs.get("format") or [""])[0].strip().lower()
                    dl = (qs.get("download") or [""])[0].strip().lower() in ("1", "true", "yes")
                    doc = app.trace_store.get_document(tid)
                    if dl and fmt == "md":
                        raw_b = doc["markdown"].encode("utf-8")
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "text/markdown; charset=utf-8")
                        self.send_header("Content-Length", str(len(raw_b)))
                        self.send_header("Content-Disposition", f'attachment; filename="{doc["trace_id"]}.md"')
                        self._send_security_headers()
                        self.end_headers()
                        self.wfile.write(raw_b)
                        return
                    if dl and fmt == "json":
                        raw_b = json.dumps(doc["trace"], indent=2, ensure_ascii=False).encode("utf-8")
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Content-Length", str(len(raw_b)))
                        self.send_header("Content-Disposition", f'attachment; filename="{doc["trace_id"]}.json"')
                        self._send_security_headers()
                        self.end_headers()
                        self.wfile.write(raw_b)
                        return
                    self._send_json({"ok": True, **doc})
                    return

                if path == "/api/trace/stream":
                    self._start_sse()
                    tb = app.trace_bus
                    last_seq = -1
                    while not app._closed.is_set():
                        snap = tb.snapshot()
                        cur_seq = int(snap.get("seq", 0))
                        if cur_seq != last_seq:
                            last_seq = cur_seq
                            if not self._send_sse("trace", snap):
                                break
                        else:
                            try:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                            except (BrokenPipeError, ConnectionResetError, OSError):
                                break
                        with tb.cond:
                            if tb.seq == last_seq:
                                tb.cond.wait(timeout=1.0)
                    return

                if path == "/api/events":
                    self._start_sse()
                    last_payload = ""
                    while not app._closed.is_set():
                        snap = app.build_live_snapshot()
                        payload_json = json.dumps(snap, sort_keys=True, ensure_ascii=False)
                        if payload_json != last_payload:
                            last_payload = payload_json
                            if not self._send_sse("snapshot", snap):
                                break
                        else:
                            try:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                            except (BrokenPipeError, ConnectionResetError, OSError):
                                break
                        with app._event_cond:
                            app._event_cond.wait(timeout=1.5)
                    return

                if path == "/api/catalog":
                    qs = parse_qs(urlparse(self.path).query)
                    q = (qs.get("q") or [""])[0]
                    category = (qs.get("category") or [""])[0]
                    self._send_json({
                        "entries": search_catalog(query=q, category=category),
                        "packs": search_mcp_packs(query=q, category=category),
                    })
                    return

                if path == "/api/accounts":
                    am = app.accounts
                    active = am.get_active()
                    self._send_json({
                        "active_id": active.id,
                        "active": app._serialize_account(active),
                        "accounts": [app._serialize_account(a) for a in am.list_accounts()],
                    })
                    return

                if path == "/api/notes":
                    from tools.obsidian import ObsidianVault
                    qs = parse_qs(urlparse(self.path).query)
                    name = (qs.get("name") or [""])[0].strip()
                    q = (qs.get("q") or [""])[0].strip()
                    folder = (qs.get("folder") or [""])[0].strip()
                    allowed, reason = self._check_ui_gate("obsidian", "obsidian_list", "ui")
                    vault = ObsidianVault(vault_path=app.account_paths.vault_dir)
                    if not allowed:
                        self._send_json({
                            "enabled": False,
                            "reason": reason,
                            "notes": [],
                            "vault_root": str(vault.root),
                        })
                        return
                    if name:
                        norm_req = name.replace("\\", "/").lstrip("/").lower()
                        if norm_req.startswith("credentials/") or norm_req in ("credentials", "index.md"):
                            if norm_req != "index.md":
                                self._send_json({"error": "Credential index is protected; manage secrets in the Vault tab."}, HTTPStatus.FORBIDDEN)
                                return
                        self._send_json({"enabled": True, "name": name, "content": vault.read_note(name)})
                    elif q:
                        self._send_json({"enabled": True, "query": q, "matches": vault.search_notes(q)})
                    else:
                        self._send_json({
                            "enabled": True,
                            "notes": vault.list_notes(folder),
                            "vault_root": str(vault.root),
                        })
                    return

                if path == "/api/rag":
                    from tools.rag import LocalRAG
                    allowed, reason = self._check_ui_gate("rag", "rag_query", "ui")
                    rag = LocalRAG(db_path=app.account_paths.rag_db)
                    active = app.accounts.get_active()
                    if not allowed:
                        self._send_json({
                            "enabled": False,
                            "reason": reason,
                            "status": rag.status(),
                            "active_account_id": active.id,
                            "documents": [],
                        })
                        return
                    self._send_json({
                        "enabled": True,
                        "status": rag.status(),
                        "active_account_id": active.id,
                        "documents": rag.list_documents(),
                    })
                    return

                if path == "/api/setup/status":
                    from core.setup_wizard import setup_status
                    rt = getattr(app.baxx, "runtime", None) if app.baxx else None
                    self._send_json(setup_status(runtime=rt))
                    return

                if path == "/api/persona":
                    from core.persona import VALID_EXPRESSIVENESS, VALID_TONES
                    self._send_json({
                        "ok": True,
                        "persona": app.persona.state.to_dict(),
                        "valid_tones": list(VALID_TONES),
                        "valid_expressiveness": list(VALID_EXPRESSIVENESS),
                    })
                    return

                if path == "/api/chats/search":
                    qs = parse_qs(urlparse(self.path).query)
                    q = (qs.get("q") or [""])[0]
                    self._send_json({"ok": True, "query": q, "results": app.chats.search_chats(q)})
                    return

                if path == "/api/chats":
                    qs = parse_qs(urlparse(self.path).query)
                    cid = (qs.get("id") or [""])[0].strip()
                    raw_limit = (qs.get("msg_limit") or [""])[0].strip()
                    msg_limit: int | None = None
                    if raw_limit:
                        try:
                            parsed_lim = int(raw_limit)
                            if parsed_lim > 0:
                                msg_limit = parsed_lim
                        except ValueError:
                            pass
                    cs = app.chats
                    if cid:
                        try:
                            chat = cs.get_chat(cid)
                        except KeyError as exc:
                            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                            return
                        if msg_limit is not None:
                            all_msgs = chat.get("messages") or []
                            if len(all_msgs) > msg_limit:
                                chat["total_messages"] = len(all_msgs)
                                chat["truncated_messages"] = len(all_msgs) - msg_limit
                                chat["messages"] = all_msgs[-msg_limit:]
                        self._send_json({"ok": True, "chat": chat})
                        return
                    view = cs.list_view()
                    if msg_limit is not None and isinstance(view.get("active_chat"), dict):
                        ac = view["active_chat"]
                        all_msgs = ac.get("messages") or []
                        if len(all_msgs) > msg_limit:
                            ac["total_messages"] = len(all_msgs)
                            ac["truncated_messages"] = len(all_msgs) - msg_limit
                            ac["messages"] = all_msgs[-msg_limit:]
                    self._send_json({"ok": True, **view})
                    return

                if path == "/api/attachments":
                    self._send_json({
                        "ok": True,
                        "attachments": app.attachments.list_attachments(),
                    })
                    return

                if path.startswith("/api/attachments/"):
                    fname = unquote(path[len("/api/attachments/"):])
                    fpath = app.attachments.get_path(fname)
                    if fpath is None:
                        self._send_json({"error": "Attachment not found in active account."}, HTTPStatus.NOT_FOUND)
                        return
                    raw_bytes = fpath.read_bytes()
                    ext = fpath.suffix.lower()
                    ctype = (
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        if ext == ".xlsx"
                        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    )
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(raw_bytes)))
                    self.send_header("Content-Disposition", f'attachment; filename="{fpath.name}"')
                    self._send_security_headers()
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return

                if path == "/api/reports":
                    qs = parse_qs(urlparse(self.path).query)
                    rid = (qs.get("id") or [""])[0].strip()
                    summary_only = (qs.get("summary") or [""])[0].strip() in ("1", "true", "yes")
                    rm = app.reports
                    if rid:
                        item = rm.get_report(rid)
                        if item is None:
                            self._send_json({"error": f"Report {rid!r} not found."}, HTTPStatus.NOT_FOUND)
                            return
                        self._send_json({"ok": True, "report": item, "path": str(rm.path)})
                        return
                    self._send_json({
                        "ok": True,
                        "path": str(rm.path),
                        "reports": rm.list_summaries(limit=50) if summary_only else rm.list_reports(limit=50),
                    })
                    return

                if path == "/api/vault":
                    sv = app.secret_vault
                    st = sv.status()
                    entries = sv.list_entries() if st["unlocked"] else []
                    self._send_json({"ok": True, "status": st, "entries": entries})
                    return

                from core.ui.routes_workbench import handle_workbench_get
                if handle_workbench_get(self, app, path):
                    return

                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self) -> None:
            if not self._check_local_host():
                return
            app.touch()
            path = urlparse(self.path).path

            if path == "/api/remote/login":
                if not self._check_origin_only():
                    return
                if not app.remote_enabled or not app.remote_token:
                    self._send_json({"error": "Remote access disabled"}, HTTPStatus.FORBIDDEN)
                    return
                try:
                    data = self._read_json()
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                    return
                if app.remote_fail_count >= 10:
                    time.sleep(0.5)
                tok = str(data.get("token") or "").strip()
                if not tok or not secrets.compare_digest(tok, app.remote_token):
                    app.remote_fail_count += 1
                    self._send_json({"error": "Invalid remote passcode"}, HTTPStatus.FORBIDDEN)
                    return
                sid = app.issue_remote_session(self.headers.get("User-Agent") or "")
                body = json.dumps({"ok": True, "remote_sessions_count": len(app.remote_sessions)}).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Set-Cookie", self._remote_cookie_header(sid))
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(body)
                return

            if not self._check_csrf_and_origin() or not self._require_remote_auth_if_needed():
                return

            try:
                if path == "/api/repo/inspect":
                    ctype = self.headers.get("Content-Type") or ""
                    body = self._read_body()
                    fields, file_part = _parse_multipart(ctype, body)
                    if not file_part:
                        self._send_json({"error": "Please select a .zip or .tar.gz archive."}, HTTPStatus.BAD_REQUEST)
                        return
                    fname, file_bytes = file_part
                    if not fname.lower().endswith((".zip", ".tar.gz", ".tgz")):
                        self._send_json({"error": "Only .zip, .tar.gz, or .tgz files are supported."}, HTTPStatus.BAD_REQUEST)
                        return
                    suffix = ".tar.gz" if fname.lower().endswith(".tar.gz") else (".tgz" if fname.lower().endswith(".tgz") else ".zip")
                    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                        tf.write(file_bytes)
                        tmp_path = Path(tf.name)
                    try:
                        proposal = app.installer.inspect_archive(
                            tmp_path,
                            repo_url=fields.get("repo_url", ""),
                            archive_filename=fname,
                        )
                    finally:
                        try:
                            tmp_path.unlink()
                        except OSError:
                            pass
                    self._send_json({"proposal": proposal.to_dict()})
                    return

                data = self._read_json()

                if path == "/api/repo/fetch-url":
                    catalog_id = str(data.get("catalog_id") or "").strip()
                    repo_url = str(data.get("url") or "").strip()
                    entry = None
                    if catalog_id and not repo_url:
                        entry = get_catalog_entry(catalog_id)
                        if entry is None:
                            self._send_json({"error": f"Unknown catalog item: {catalog_id!r}"}, HTTPStatus.BAD_REQUEST)
                            return
                        repo_url = entry["repo_url"]
                    if not repo_url:
                        self._send_json({"error": "Please provide a GitHub repository URL or catalog_id."}, HTTPStatus.BAD_REQUEST)
                        return
                    proposal = app.installer.inspect_github_repo(repo_url)
                    payload: dict[str, Any] = {"proposal": proposal.to_dict()}
                    if entry:
                        payload["catalog_entry"] = entry
                    self._send_json(payload)
                    return

                if path == "/api/repo/verify-install":
                    staging_id = str(data.get("staging_id") or "")
                    res = app.installer.verify_and_install(
                        staging_id=staging_id,
                        verified=data,
                        integration_manager=app.im,
                        mcp_manager=app.mcp,
                        permission_policy=app.pol,
                    )
                    self._send_json(res)
                    return

                if path == "/api/repo/cancel":
                    ok = app.installer.discard_staging(str(data.get("staging_id") or ""))
                    self._send_json({"cancelled": ok})
                    return

                if path == "/api/catalog/install-mcp":
                    pack_id = str(data.get("pack_id") or "").strip()
                    res = install_mcp_pack(
                        pack_id,
                        mcp_manager=app.mcp,
                        integration_manager=app.im,
                        capability_registry=app.cr,
                        activation_manager=app.am,
                        permission_policy=app.pol,
                        repo_installer=app.installer,
                        data_root=app.account_paths.root,
                        auto_approve=False,
                    )
                    self._send_json(res)
                    return

                if path == "/api/tools/approve":
                    tool = str(data.get("tool") or "").strip()
                    policy = str(data.get("policy") or "ask").strip().lower()
                    optional_caps = {
                        "obsidian": ["obsidian_read", "obsidian_write", "obsidian_list"],
                        "rag": ["rag_query", "rag_index"],
                        "coding_agent": ["coding_agent"],
                    }
                    if tool in optional_caps and app.im is not None and not app.im.is_integrated(tool):
                        caps = optional_caps[tool]
                        if app.im.registry.get(tool) is None:
                            app.im.discover(tool, description=f"Built-in {tool} tool")
                        app.im.proposal(tool)
                        app.im.approve(tool, capabilities=caps)
                        app.im.registry.mark_integrated(tool)
                        if app.cr is not None:
                            for cap in caps:
                                try:
                                    app.cr.register(capability=cap, tool_name=tool, resource_name=tool, priority=100)
                                except Exception:
                                    pass
                        if app.am is not None and not app.am.is_active(tool):
                            app.am.activate_tool(tool, caps)
                    res = app.installer.grant_permission(
                        baxx_tool=tool,
                        policy=policy,
                        integration_manager=app.im,
                        capability_registry=app.cr,
                        activation_manager=app.am,
                        mcp_manager=app.mcp,
                        permission_policy=app.pol,
                    )
                    if tool in optional_caps and app.pol is not None:
                        for cap in optional_caps[tool]:
                            app.pol.capabilities[cap] = policy
                        app.pol.save()
                    app.notify_change()
                    self._send_json(res)
                    return

                if path in ("/api/tools/deny", "/api/tools/revoke"):
                    tool = str(data.get("tool") or "").strip()
                    res = app.installer.revoke_permission(
                        baxx_tool=tool,
                        activation_manager=app.am,
                        mcp_manager=app.mcp,
                        permission_policy=app.pol,
                    )
                    if app.pol is not None:
                        for cap in ("rag_query", "rag_index", "obsidian_read", "obsidian_write", "obsidian_list", "coding_agent"):
                            if cap.startswith(tool + "_") or (tool == "coding_agent" and cap == "coding_agent"):
                                app.pol.capabilities[cap] = "deny"
                        app.pol.save()
                    app.notify_change()
                    self._send_json(res)
                    return

                if path == "/api/tools/activate":
                    tool = str(data.get("tool") or "").strip()
                    want_active = bool(data.get("active", True))
                    if want_active:
                        if app.im and not app.im.is_integrated(tool):
                            self._send_json(
                                {"error": f"{tool} is waiting for permission / integration first."},
                                HTTPStatus.FORBIDDEN,
                            )
                            return
                        caps = [b.capability for b in app.cr.all() if b.tool_name == tool] if app.cr else None
                        out = app.ensure_tool_usable(tool, caps)
                        self._send_json(out, HTTPStatus.OK if out.get("ok") else HTTPStatus.SERVICE_UNAVAILABLE)
                    else:
                        r = app.am.deactivate(tool)
                        self._send_json({"ok": r.success, "state": r.state.value, "message": r.message})
                    return

                if path == "/api/tools/test":
                    tool = str(data.get("tool") or "").strip()
                    res = app.installer.dry_run_discover(baxx_tool=tool, mcp_manager=app.mcp)
                    self._send_json(res)
                    return

                if path in ("/api/tools/provision-env", "/api/tools/provision"):
                    tool = str(data.get("tool") or "").strip()
                    res = app.installer.provision_isolated_env(baxx_tool=tool, mcp_manager=app.mcp)
                    self._send_json(res)
                    return

                if path == "/api/tools/smoke-test":
                    tool = str(data.get("tool") or "").strip()
                    res = app.installer.smoke_test_tool(baxx_tool=tool, mcp_manager=app.mcp)
                    self._send_json(res)
                    return

                if path == "/api/tools/uninstall":
                    tool = str(data.get("tool") or "").strip()
                    removed = app.installer.uninstall_tool(
                        baxx_tool=tool,
                        activation_manager=app.am,
                        mcp_manager=app.mcp,
                        permission_policy=app.pol,
                        capability_registry=app.cr,
                        integration_manager=app.im,
                    )
                    self._send_json({"removed": removed, "tool": tool})
                    return

                if path in ("/api/chat", "/api/chat/stream"):
                    msg = str(data.get("message") or "").strip()
                    if not msg:
                        self._send_json({"error": "Message cannot be empty."}, HTTPStatus.BAD_REQUEST)
                        return
                    approved_once = {
                        str(t).strip()
                        for t in (data.get("approved_tools") or [])
                        if str(t).strip()
                    }
                    if path == "/api/chat/stream":
                        self._start_sse()
                        try:
                            payload = self._run_chat_turn(
                                msg,
                                approved_once,
                                emit=lambda ev, obj: self._send_sse(ev, obj),
                            )
                            self._send_sse("done", payload)
                        except Exception as exc:
                            self._send_sse("error", {"error": redact_secrets(f"{type(exc).__name__}: {exc}")})
                        return

                    self._send_json(self._run_chat_turn(msg, approved_once))
                    return

                if path == "/api/accounts":
                    am = app.accounts
                    name = str(data.get("name") or "").strip()
                    desc = str(data.get("description") or "").strip()
                    activate = bool(data.get("activate", True))
                    acct = am.create_account(name=name, description=desc, activate=activate)
                    if activate:
                        acct = app.switch_account(acct.id)
                    else:
                        app.notify_change()
                    self._send_json({
                        "ok": True,
                        "active_id": am.get_active().id,
                        "account": app._serialize_account(acct),
                    })
                    return

                if path == "/api/accounts/activate":
                    aid = str(data.get("id") or "").strip()
                    try:
                        acct = app.switch_account(aid)
                    except KeyError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                        return
                    self._send_json({"ok": True, "active_id": acct.id, "account": app._serialize_account(acct)})
                    return

                if path == "/api/accounts/rename":
                    aid = str(data.get("id") or "").strip()
                    new_name = str(data.get("name") or "").strip()
                    try:
                        acct = app.accounts.rename_account(aid, new_name)
                    except (KeyError, ValueError) as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                        return
                    app.notify_change()
                    self._send_json({"ok": True, "account": app._serialize_account(acct)})
                    return

                if path == "/api/accounts/delete":
                    aid = str(data.get("id") or "").strip()
                    try:
                        deleted = app.accounts.delete_account(aid, purge_data=bool(data.get("purge_data", True)))
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                        return
                    active = app.switch_account(app.accounts.get_active().id)
                    self._send_json({"ok": True, "deleted": deleted, "active_id": active.id})
                    return

                if path == "/api/chats/new":
                    from core.chats import PendingFeedbackError
                    cs = app.chats
                    try:
                        new_chat, prev_summary = cs.start_new_chat(require_feedback=True)
                    except PendingFeedbackError as exc:
                        self._send_json(
                            {
                                "error": str(exc),
                                "needs_feedback": True,
                                "summary": exc.summary,
                                "view": cs.list_view(),
                            },
                            HTTPStatus.CONFLICT,
                        )
                        return
                    if hasattr(app.baxx, "sync_conversation_from_chat"):
                        app.baxx.sync_conversation_from_chat([])
                    app.notify_change()
                    self._send_json({
                        "ok": True,
                        "active_chat": new_chat,
                        "previous_summary": prev_summary,
                        "view": cs.list_view(),
                    })
                    return

                if path == "/api/chats/switch":
                    cid = str(data.get("id") or "").strip()
                    cs = app.chats
                    try:
                        chat = cs.switch_chat(cid)
                    except KeyError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                        return
                    if hasattr(app.baxx, "sync_conversation_from_chat"):
                        app.baxx.sync_conversation_from_chat(chat.get("messages") or [])
                    app.notify_change()
                    self._send_json({
                        "ok": True,
                        "was_compressed": bool(chat.get("was_compressed")),
                        "chat": chat,
                        "view": cs.list_view(),
                    })
                    return

                if path == "/api/chats/finish":
                    cid = str(data.get("id") or "").strip() or None
                    cs = app.chats
                    try:
                        summary = cs.summarize_chat(cid)
                        chat_obj = cs.get_chat(summary["id"])
                        app.adaptive.continuity.distill_chat(
                            chat_obj["id"],
                            chat_obj.get("messages") or [],
                            chat_title=str(chat_obj.get("title") or "Chat"),
                            persona=app.persona,
                        )
                    except KeyError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                        return
                    app.notify_change()
                    self._send_json({"ok": True, "summary": summary, "view": cs.list_view()})
                    return

                if path == "/api/chats/save":
                    cs = app.chats
                    cid = str(data.get("id") or "").strip() or cs.get_active_chat()["id"]
                    feedback = str(data.get("feedback") or "").strip()
                    try:
                        saved = cs.save_chat(cid, feedback=feedback)
                        app.adaptive.continuity.distill_chat(
                            saved["id"],
                            saved.get("messages") or [],
                            chat_title=str(saved.get("title") or "Chat"),
                            persona=app.persona,
                        )
                    except KeyError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                        return
                    app.notify_change()
                    self._send_json({
                        "ok": True,
                        "chat": saved,
                        "ask_session_choice": True,
                        "view": cs.list_view(),
                    })
                    return

                if path == "/api/chats/rename":
                    cs = app.chats
                    cid = str(data.get("id") or "").strip() or cs.get_active_chat()["id"]
                    title = str(data.get("title") or "").strip()
                    try:
                        updated = cs.rename_chat(cid, title)
                    except (KeyError, ValueError) as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                        return
                    app.notify_change()
                    self._send_json({"ok": True, "chat": updated, "view": cs.list_view()})
                    return

                if path == "/api/chats/remember":
                    cs = app.chats
                    cid = str(data.get("id") or "").strip() or cs.get_active_chat()["id"]
                    feedback = str(data.get("feedback") or "").strip()
                    try:
                        takeaway = str(data.get("takeaway") or "").strip() or cs.suggest_takeaway(cid)
                        saved = cs.save_chat(cid, feedback=feedback)
                    except KeyError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                        return
                    stored = False
                    mem = getattr(app.baxx, "memory", None)
                    if mem is not None and hasattr(mem, "remember"):
                        try:
                            stored = bool(mem.remember(takeaway, category="chat_takeaway"))
                        except PermissionError as exc:
                            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                            return
                    app.notify_change()
                    self._send_json({
                        "ok": True,
                        "stored": stored,
                        "takeaway": takeaway,
                        "chat": saved,
                        "ask_session_choice": True,
                        "view": cs.list_view(),
                    })
                    return

                if path == "/api/chats/delete":
                    cs = app.chats
                    cid = str(data.get("id") or "").strip() or cs.get_active_chat()["id"]
                    deleted = cs.delete_chat(cid)
                    if not deleted:
                        self._send_json({"error": f"Chat {cid!r} not found."}, HTTPStatus.NOT_FOUND)
                        return
                    active = cs.get_active_chat()
                    if hasattr(app.baxx, "sync_conversation_from_chat"):
                        app.baxx.sync_conversation_from_chat(active.get("messages") or [])
                    app.notify_change()
                    self._send_json({"ok": True, "deleted": True, "active_chat": active, "view": cs.list_view()})
                    return

                if path == "/api/attachments/export":
                    title = str(data.get("title") or "data").strip()
                    headers = [str(h) for h in (data.get("headers") or [])]
                    rows = list(data.get("rows") or [])
                    fmt = str(data.get("format") or "xlsx").strip().lower()
                    if not headers:
                        self._send_json({"error": "Table headers are required."}, HTTPStatus.BAD_REQUEST)
                        return
                    try:
                        att = app.attachments.create_table_attachment(title, headers, rows, fmt=fmt)
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json({"ok": True, "attachment": att})
                    return

                if path == "/api/reports":
                    from core.reports import build_debug_snapshot
                    reason = str(data.get("reason") or "incorrect_output").strip()
                    note = str(data.get("note") or "").strip()
                    prompt_ov = data.get("prompt")
                    output_ov = data.get("output")
                    err_ov = data.get("error")
                    if hasattr(app.baxx, "report_last"):
                        saved = app.baxx.report_last(
                            reason=reason,
                            note=note,
                            prompt_override=str(prompt_ov) if prompt_ov is not None else None,
                            output_override=str(output_ov) if output_ov is not None else None,
                            error_override=str(err_ov) if err_ov is not None else None,
                        )
                    else:
                        trace = getattr(app.baxx, "_last_turn_trace", None) or getattr(app.baxx, "_current_trace", None)
                        entry = build_debug_snapshot(
                            app.baxx,
                            reason=reason,
                            note=note,
                            trace=trace,
                            prompt_override=str(prompt_ov) if prompt_ov is not None else None,
                            output_override=str(output_ov) if output_ov is not None else None,
                            error_override=str(err_ov) if err_ov is not None else None,
                        )
                        saved = app.reports.save_report(entry)
                    app.notify_change()
                    self._send_json({"ok": True, "report": saved, "path": str(app.reports.path)})
                    return

                if path == "/api/reports/clear":
                    cleared = app.reports.clear_reports()
                    app.notify_change()
                    self._send_json({"ok": True, "cleared": cleared})
                    return

                if path == "/api/persona":
                    pm = app.persona
                    try:
                        if bool(data.get("reset", False)):
                            pm.reset()
                        if "tone" in data and data["tone"] is not None:
                            pm.set_tone(str(data["tone"]))
                        if "expressiveness" in data and data["expressiveness"] is not None:
                            pm.set_expressiveness(str(data["expressiveness"]))
                        if "user_name" in data and data["user_name"] is not None:
                            pm.set_user_name(str(data["user_name"]))
                        if "location" in data and data["location"] is not None:
                            pm.set_location(str(data["location"]))
                        changed_flags = False
                        if "use_emojis" in data and data["use_emojis"] is not None:
                            pm.state.use_emojis = bool(data["use_emojis"])
                            changed_flags = True
                        if "use_ascii_art" in data and data["use_ascii_art"] is not None:
                            pm.state.use_ascii_art = bool(data["use_ascii_art"])
                            changed_flags = True
                        if changed_flags:
                            pm._save()
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                        return
                    app.notify_change()
                    self._send_json({"ok": True, "persona": pm.state.to_dict()})
                    return

                if path == "/api/notes":
                    from tools.obsidian import ObsidianVault
                    name = str(data.get("name") or "").strip()
                    content = str(data.get("content") or "")
                    if not name:
                        self._send_json({"error": "Note name is required."}, HTTPStatus.BAD_REQUEST)
                        return
                    if name.replace("\\", "/").lstrip("/").lower().startswith("credentials/"):
                        self._send_json({"error": "Use the Vault panel to manage credential entries."}, HTTPStatus.FORBIDDEN)
                        return
                    allowed, reason = self._check_ui_gate("obsidian", "obsidian_write", name)
                    if not allowed:
                        self._send_json({"error": f"Obsidian tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
                        return
                    vault = ObsidianVault(vault_path=app.account_paths.vault_dir)
                    msg = vault.write_note(
                        name, content, append=bool(data.get("append", False))
                    )
                    self._send_json({"ok": True, "message": msg, "name": name, "notes": vault.list_notes()})
                    return

                if path == "/api/notes/delete":
                    from tools.obsidian import ObsidianVault
                    name = str(data.get("name") or "").strip()
                    if not name:
                        self._send_json({"error": "Note name is required."}, HTTPStatus.BAD_REQUEST)
                        return
                    allowed, reason = self._check_ui_gate("obsidian", "obsidian_write", name)
                    if not allowed:
                        self._send_json({"error": f"Obsidian tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
                        return
                    vault = ObsidianVault(vault_path=app.account_paths.vault_dir)
                    res = vault.delete_note(name)
                    if not res.get("deleted"):
                        self._send_json({"error": res.get("error") or "Note not found."}, HTTPStatus.NOT_FOUND)
                        return
                    self._send_json({"ok": True, **res, "notes": vault.list_notes()})
                    return

                if path == "/api/rag/index":
                    from tools.rag import LocalRAG
                    allowed, reason = self._check_ui_gate("rag", "rag_index", "ui")
                    if not allowed:
                        self._send_json({"error": f"RAG tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
                        return
                    rag = LocalRAG(db_path=app.account_paths.rag_db)
                    directory = str(data.get("directory") or "").strip()
                    if directory:
                        res = rag.index_directory(directory)
                        self._send_json({"ok": True, **res, "documents": rag.list_documents(), "status": rag.status()})
                        return
                    title = str(data.get("title") or "").strip()
                    text = str(data.get("text") or "")
                    if not title or not text.strip():
                        self._send_json({"error": "Provide both document title and text (or directory)."}, HTTPStatus.BAD_REQUEST)
                        return
                    safe_name = Path(title.replace("\\", "/")).name
                    chunks = rag.index_text(text=text, source=safe_name, title=title)
                    app.notify_change()
                    self._send_json({
                        "ok": True,
                        "source": safe_name,
                        "chunks": chunks,
                        "documents": rag.list_documents(),
                        "status": rag.status(),
                    })
                    return

                if path == "/api/rag/upload":
                    import base64
                    from tools.rag import LocalRAG, extract_text_from_upload
                    allowed, reason = self._check_ui_gate("rag", "rag_index", "ui-upload")
                    if not allowed:
                        self._send_json({"error": f"RAG tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
                        return
                    filename = str(data.get("filename") or "").strip()
                    b64_payload = str(data.get("content_b64") or "").strip()
                    if not filename or not b64_payload:
                        self._send_json({"error": "Provide both filename and file content."}, HTTPStatus.BAD_REQUEST)
                        return
                    try:
                        raw_bytes = base64.b64decode(b64_payload, validate=True)
                    except Exception:
                        self._send_json({"error": "Invalid base64 file payload."}, HTTPStatus.BAD_REQUEST)
                        return
                    if len(raw_bytes) > 5 * 1024 * 1024:
                        self._send_json({"error": "Uploaded document exceeds 5 MB limit."}, HTTPStatus.BAD_REQUEST)
                        return
                    extracted = extract_text_from_upload(filename, raw_bytes)
                    if not extracted.strip():
                        self._send_json({"error": "No readable text found in uploaded file."}, HTTPStatus.BAD_REQUEST)
                        return
                    safe_name = Path(filename.replace("\\", "/")).name or "upload.txt"
                    rag = LocalRAG(db_path=app.account_paths.rag_db)
                    chunks = rag.index_text(text=extracted, source=safe_name, title=safe_name)
                    app.notify_change()
                    self._send_json({
                        "ok": True,
                        "source": safe_name,
                        "chunks": chunks,
                        "documents": rag.list_documents(),
                        "status": rag.status(),
                    })
                    return

                if path == "/api/rag/delete":
                    from tools.rag import LocalRAG
                    allowed, reason = self._check_ui_gate("rag", "rag_index", "ui-delete")
                    if not allowed:
                        self._send_json({"error": f"RAG tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
                        return
                    source = str(data.get("source") or "").strip()
                    if not source:
                        self._send_json({"error": "Document source/title is required."}, HTTPStatus.BAD_REQUEST)
                        return
                    rag = LocalRAG(db_path=app.account_paths.rag_db)
                    deleted = rag.delete_document(source)
                    app.notify_change()
                    self._send_json({"ok": True, "deleted": deleted, "status": rag.status(), "documents": rag.list_documents()})
                    return

                if path == "/api/rag/query":
                    from tools.rag import LocalRAG
                    allowed, reason = self._check_ui_gate("rag", "rag_query", "ui")
                    if not allowed:
                        self._send_json({"error": f"RAG tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
                        return
                    rag = LocalRAG(db_path=app.account_paths.rag_db)
                    query = str(data.get("query") or "").strip()
                    if not query:
                        self._send_json({"error": "Query cannot be empty."}, HTTPStatus.BAD_REQUEST)
                        return
                    top_k = max(1, min(10, int(data.get("top_k") or 4)))
                    results = rag.query(query, top_k=top_k)
                    self._send_json({"ok": True, "query": query, "results": results})
                    return

                if path == "/api/research":
                    query = str(data.get("query") or "").strip()
                    deep = bool(data.get("deep", False))
                    if not query:
                        self._send_json({"error": "Research query cannot be empty."}, HTTPStatus.BAD_REQUEST)
                        return
                    if app.gate and getattr(app.gate, "mode", "enforce") == "enforce":
                        reg_rec = app.im.registry.get("research") if app.im else None
                        explicit_pol = app.pol.tools.get("research") if app.pol else None
                        if reg_rec is not None:
                            allowed, reason = app.gate.check("research", detail=query[:80])
                            if not allowed:
                                self._send_json(
                                    {"error": f"Research blocked by permissions: {reason}"},
                                    HTTPStatus.FORBIDDEN,
                                )
                                return
                        elif explicit_pol == "deny":
                            self._send_json(
                                {"error": "Research blocked by permissions: policy:deny"},
                                HTTPStatus.FORBIDDEN,
                            )
                            return
                    rt = getattr(app.baxx, "runtime", None)
                    if rt is not None and not rt.is_healthy():
                        if getattr(rt, "server_path", None) and getattr(rt, "model_path", None) and Path(rt.model_path).is_file():
                            rt.start()
                    if deep:
                        r = app.baxx._get_deep_research_manager().research(query)
                    else:
                        r = app.baxx._get_research_manager().research(query)
                    raw_ans = getattr(r, "answer", r)
                    if hasattr(raw_ans, "answer"):
                        answer_text = str(getattr(raw_ans, "answer") or "")
                    else:
                        answer_text = str(raw_ans or "")
                    raw_items = (
                        getattr(r, "sources", None)
                        or getattr(r, "evidence", None)
                        or getattr(raw_ans, "evidence", None)
                        or ()
                    )
                    sources = []
                    seen_urls: set[str] = set()
                    for s in raw_items:
                        u = str(getattr(s, "url", "") or "")
                        if u and u in seen_urls:
                            continue
                        if u:
                            seen_urls.add(u)
                        snip = getattr(s, "snippet", None) or getattr(s, "text", None) or getattr(s, "content", None) or ""
                        sources.append({
                            "title": str(getattr(s, "title", "") or u),
                            "url": u,
                            "snippet": str(snip)[:240],
                        })
                    self._send_json({
                        "ok": True,
                        "query": query,
                        "answer": answer_text,
                        "sources": sources,
                    })
                    return

                if path == "/api/setup/download-model":
                    from core.setup_wizard import download_recommended_model
                    model_id = str(data.get("model_id") or "").strip() or None
                    res = download_recommended_model(model_id=model_id)
                    rt = getattr(app.baxx, "runtime", None)
                    if rt is not None and res.get("path"):
                        rt.model_path = Path(res["path"])
                    self._send_json(res)
                    return

                if path == "/api/setup/install-engine":
                    from core.setup_wizard import download_llama_server
                    res = download_llama_server()
                    rt = getattr(app.baxx, "runtime", None)
                    if rt is not None and res.get("path"):
                        rt.server_path = str(res["path"])
                    self._send_json(res)
                    return

                if path == "/api/setup/privacy":
                    from core.setup_wizard import set_privacy_level
                    level = str(data.get("privacy_level") or "").strip()
                    res = set_privacy_level(level)
                    app.notify_change()
                    self._send_json(res)
                    return

                if path == "/api/remote/disconnect":
                    sid = self._extract_remote_cookie_sid()
                    if data.get("all"):
                        app.revoke_all_remote_sessions()
                        remaining = 0
                    else:
                        remaining = app.revoke_remote_session(sid)
                    payload = {
                        "ok": True,
                        "disconnected": True,
                        "standby": app.remote_enabled and remaining == 0,
                        "remote_sessions_count": remaining,
                    }
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Set-Cookie", self._remote_cookie_header("", max_age=0))
                    self._send_security_headers()
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if path == "/api/ui/shutdown":
                    if self._is_remote_request():
                        # Mobile disconnect puts the laptop UI/tunnel in standby instead of terminating it
                        sid = self._extract_remote_cookie_sid()
                        remaining = app.revoke_remote_session(sid)
                        payload = {
                            "closing": True,
                            "disconnected": True,
                            "standby": app.remote_enabled and remaining == 0,
                            "remote_sessions_count": remaining,
                        }
                        body = json.dumps(payload).encode("utf-8")
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Set-Cookie", self._remote_cookie_header("", max_age=0))
                        self._send_security_headers()
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self._send_json({"closing": True, "standby": False})
                    app.request_shutdown()
                    return

                if path == "/api/vault/init":
                    st = app.secret_vault.init_vault(str(data.get("passphrase") or ""))
                    sync_res = app.browser_manager.sync_ui_cookies_to_vault()
                    from core.trace_store import emit_trace_step
                    emit_trace_step("vault", "core/vault.py:SecretVault.init_vault", "Initialized encrypted SecretVault")
                    app.notify_change()
                    self._send_json({
                        "ok": True,
                        "status": st,
                        "entries": app.secret_vault.list_entries(),
                        "browser_sync": sync_res,
                    })
                    return

                if path == "/api/vault/unlock":
                    st = app.secret_vault.unlock(str(data.get("passphrase") or ""))
                    sync_res = app.browser_manager.sync_ui_cookies_to_vault()
                    restore_res = app.browser_manager.restore_vault_cookies_to_ui()
                    from core.trace_store import emit_trace_step
                    emit_trace_step("vault", "core/vault.py:SecretVault.unlock", "Unlocked SecretVault & synced browser cookies")
                    app.notify_change()
                    self._send_json({
                        "ok": True,
                        "status": st,
                        "entries": app.secret_vault.list_entries(),
                        "browser_sync": sync_res,
                        "browser_restore": restore_res,
                    })
                    return

                if path == "/api/vault/lock":
                    if app.secret_vault.is_unlocked():
                        app.browser_manager.sync_ui_cookies_to_vault()
                    app.secret_vault.lock()
                    app.browser_manager._wipe_transient_state()
                    if app.mcp is not None:
                        app.mcp.disconnect_vault_servers()
                    from core.trace_store import emit_trace_step
                    emit_trace_step("vault", "core/vault.py:SecretVault.lock", "Locked SecretVault & wiped transient browser state")
                    app.notify_change()
                    self._send_json({"ok": True, "status": app.secret_vault.status(), "entries": []})
                    return

                if path == "/api/vault/reset":
                    if str(data.get("confirm") or "").strip() != "RESET_VAULT":
                        raise ValueError("Reset requires explicit confirmation ('RESET_VAULT').")
                    st = app.secret_vault.reset_vault()
                    app.browser_manager._wipe_transient_state()
                    if app.mcp is not None:
                        app.mcp.disconnect_vault_servers()
                    app.notify_change()
                    self._send_json({"ok": True, "status": st, "entries": []})
                    return

                if path == "/api/vault/entry":
                    name = str(data.get("name") or "").strip()
                    kind = str(data.get("kind") or "secret").strip().lower()
                    url = str(data.get("url") or "").strip()
                    username = str(data.get("username") or "").strip()
                    notes = str(data.get("notes") or "").strip()
                    pinned = data.get("pinned_hosts") if isinstance(data.get("pinned_hosts"), list) else None
                    secret_fields: dict[str, Any] = {}
                    if kind == "api_key":
                        key_val = str(data.get("api_key") or data.get("value") or "").strip()
                        if not key_val:
                            raise ValueError("API key value cannot be empty.")
                        secret_fields = {"api_key": key_val}
                    elif kind == "login":
                        pwd = str(data.get("password") or data.get("value") or "")
                        if not pwd:
                            raise ValueError("Password cannot be empty.")
                        secret_fields = {"password": pwd}
                    else:
                        val = str(data.get("value") or "")
                        if not val:
                            raise ValueError("Secret value cannot be empty.")
                        secret_fields = {"value": val}
                    meta = app.secret_vault.set_entry(
                        name,
                        kind,
                        secret_fields,
                        url=url,
                        pinned_hosts=pinned,
                        username=username,
                        notes=notes,
                    )
                    linked_api = app.web_api_manager.link_vault_api(name, url=url) if kind == "api_key" else None
                    self._send_json({
                        "ok": True,
                        "entry": meta,
                        "entries": app.secret_vault.list_entries(),
                        "linked_api": linked_api,
                    })
                    return

                if path == "/api/vault/delete":
                    deleted = app.secret_vault.delete_entry(str(data.get("name") or ""))
                    self._send_json({"ok": True, "deleted": deleted, "entries": app.secret_vault.list_entries()})
                    return

                if path == "/api/vault/reveal":
                    sec = app.secret_vault.get_secret_internal(str(data.get("name") or ""))
                    kind = sec.get("kind") or "secret"
                    fields = sec.get("secret_fields") or {}
                    if kind == "browser_state":
                        cookies = ((fields.get("storage_state") or {}).get("cookies") or [])
                        domains: dict[str, int] = {}
                        for c in cookies:
                            if isinstance(c, dict):
                                d = str(c.get("domain") or "").lstrip(".").lower() or "(unknown)"
                                domains[d] = domains.get(d, 0) + 1
                        self._send_json({
                            "ok": True,
                            "name": sec["name"],
                            "kind": kind,
                            "cookie_count": len(cookies),
                            "domains": dict(sorted(domains.items())),
                        })
                        return
                    secret_val = str(
                        fields.get("password")
                        or fields.get("api_key")
                        or fields.get("token")
                        or fields.get("value")
                        or ""
                    )
                    self._send_json({
                        "ok": True,
                        "name": sec["name"],
                        "kind": kind,
                        "username": sec.get("username", ""),
                        "url": sec.get("url", ""),
                        "secret": secret_val,
                    })
                    return

                if path == "/api/vault/sync-obsidian":
                    msg = app.secret_vault.sync_obsidian_index()
                    self._send_json({"ok": True, "message": msg})
                    return

                if path == "/api/web-apis/toggle":
                    res = app.web_api_manager.set_enabled(str(data.get("name") or ""), bool(data.get("enabled", True)))
                    from core.trace_store import emit_trace_step
                    emit_trace_step("web_api", "core/apis.py:WebAPIManager.set_enabled", f"Toggled API {res.get('name')} -> enabled={res.get('enabled')}")
                    app.notify_change()
                    self._send_json({"ok": True, "api": res})
                    return

                if path == "/api/web-apis/test":
                    res = app.web_api_manager.test_api(str(data.get("name") or ""))
                    from core.trace_store import emit_trace_step
                    emit_trace_step("web_api", "core/apis.py:WebAPIManager.test_api", f"Tested Web API {data.get('name')} -> ok={res.get('ok')}", details={"ok": res.get("ok"), "status": res.get("status")})
                    app.notify_change()
                    self._send_json(res)
                    return

                if path == "/api/web-apis/register":
                    res = app.web_api_manager.register_api(
                        str(data.get("name") or ""),
                        str(data.get("base_url") or ""),
                        auth_type=str(data.get("auth_type") or "none"),
                        auth_param=str(data.get("auth_param") or ""),
                        vault_entry=str(data.get("vault_entry") or ""),
                        api_key_env=str(data.get("api_key_env") or ""),
                        description=str(data.get("description") or ""),
                    )
                    app.notify_change()
                    self._send_json({"ok": True, "api": res})
                    return

                from core.ui.routes_workbench import handle_workbench_post
                if handle_workbench_post(self, app, path, data):
                    return

                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

            except PermissionError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
            except (ValueError, KeyError, FileNotFoundError) as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                from core.mcp.client import MCPError
                from core.vault import VaultAuthError, VaultLockedError
                if isinstance(exc, (VaultAuthError, VaultLockedError)):
                    self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
                    return
                if isinstance(exc, MCPError):
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
                    return
                self._send_json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return BaxxUIHandler


def find_cloudflared_binary() -> str | None:
    """Locate `cloudflared` in PATH or project `models/bin` for outbound HTTPS tunnels."""
    found = shutil.which("cloudflared")
    if found:
        return found
    base_dir = Path(__file__).resolve().parent.parent.parent
    exe = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    for cand in (
        base_dir / "models" / "bin" / exe,
        Path.home() / ".local" / "bin" / exe,
    ):
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue
    return None


def start_quick_tunnel(
    port: int,
    wait_seconds: float = 12.0,
) -> tuple[subprocess.Popen | None, str | None, str | None]:
    """Start an outbound-only Cloudflare Quick Tunnel forwarding HTTPS -> `127.0.0.1:<port>`."""
    bin_path = find_cloudflared_binary()
    if not bin_path:
        return None, None, "cloudflared binary not found"

    proc = subprocess.Popen(
        [bin_path, "tunnel", "--url", f"http://127.0.0.1:{int(port)}", "--no-autoupdate"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    found_url: list[str] = []
    done_ev = threading.Event()

    def _reader() -> None:
        if proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                m = _TRYCLOUDFLARE_RE.search(line)
                if m and not found_url:
                    found_url.append(m.group(0))
                    done_ev.set()
        except Exception:
            pass

    threading.Thread(target=_reader, daemon=True).start()
    done_ev.wait(timeout=max(1.0, float(wait_seconds)))
    if proc.poll() is not None and not found_url:
        return None, None, f"cloudflared exited early (rc={proc.returncode})"
    if not found_url:
        return proc, None, "tunnel started; URL not emitted within wait window"
    return proc, found_url[0], None


def start_ui_server(
    baxx: Any = None,
    port: int = 8765,
    background: bool = True,
    host: str | None = None,
    idle_timeout: float | None = None,
    remote_mode: bool = False,
    remote_token: str | None = None,
    allowed_remote_hosts: set[str] | None = None,
    ai_profile_only: bool = False,
    ai_profile_token: str | None = None,
    ram_probe: Any = None,
) -> tuple[ThreadingHTTPServer, str]:
    """Start the Baxx Tool Installer & Permissions UI server (defaults to 127.0.0.1)."""
    bind_host = (host or os.environ.get("BAXX_UI_BIND", "127.0.0.1")).strip()
    if bind_host not in ("127.0.0.1", "0.0.0.0"):
        raise PermissionError(f"Blocked unsafe UI bind host: {bind_host!r}")
    env_remote = os.environ.get("BAXX_UI_REMOTE", "").strip().lower() in ("1", "true", "yes")
    env_token = os.environ.get("BAXX_UI_REMOTE_TOKEN", "").strip() or None
    env_hosts = {
        h.strip().lower()
        for h in os.environ.get("BAXX_UI_REMOTE_HOSTS", "").split(",")
        if h.strip()
    }
    env_ai_profile = os.environ.get("BAXX_UI_AI_PROFILE_ONLY", "").strip().lower() in ("1", "true", "yes")
    use_remote = bool(remote_mode or env_remote or remote_token or env_token)
    effective_idle = (0.0 if use_remote else 600.0) if idle_timeout is None else float(idle_timeout)
    app = BaxxUIApp(
        baxx=baxx,
        remote_enabled=use_remote,
        remote_token=remote_token or env_token,
        allowed_remote_hosts=allowed_remote_hosts or env_hosts,
        ai_profile_only=bool(ai_profile_only or env_ai_profile),
        ai_profile_token=ai_profile_token,
        ram_probe=ram_probe,
    )
    httpd = _BaxxHTTPServer((bind_host, port), make_handler(app))
    httpd._baxx_ui_app = app  # type: ignore[attr-defined]
    app.httpd = httpd
    actual_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{actual_port}"

    if effective_idle > 0:
        def _idle_watchdog() -> None:
            while not app._closed.is_set():
                time.sleep(min(15.0, max(0.5, effective_idle / 4.0)))
                if time.monotonic() - app.last_activity >= effective_idle:
                    app.request_shutdown()
                    break

        threading.Thread(target=_idle_watchdog, daemon=True).start()

    if background:
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        return httpd, url

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app._closed.set()
        httpd.shutdown()
        httpd.server_close()
    return httpd, url


if __name__ == "__main__":
    import signal as _signal
    import sys as _sys
    p = int(os.environ.get("BAXX_UI_PORT", "8765"))
    want_remote = "--remote" in _sys.argv[1:] or os.environ.get("BAXX_UI_REMOTE", "").strip().lower() in ("1", "true", "yes")
    if want_remote:
        srv, base_url = start_ui_server(port=p, background=True, idle_timeout=0.0, remote_mode=True)
        ui_app = srv._baxx_ui_app  # type: ignore[attr-defined]
        tok = ui_app.remote_token
        actual_port = srv.server_address[1]
        print(f"Baxx Remote UI listening at {base_url}")
        print(f"Remote Passcode: {tok}")
        tproc, turl, terr = start_quick_tunnel(actual_port)
        if turl:
            print(f"Mobile Tunnel URL: {turl}/?token={tok}")
        else:
            print(f"Tunnel not auto-started ({terr}); run: cloudflared tunnel --url http://127.0.0.1:{actual_port}")

        def _cutoff(*_a: Any) -> None:
            ui_app._closed.set()
            ui_app.revoke_all_remote_sessions()

        for _sig_name in ("SIGINT", "SIGTERM", "SIGHUP"):
            _sig = getattr(_signal, _sig_name, None)
            if _sig is not None:
                try:
                    _signal.signal(_sig, _cutoff)
                except (OSError, ValueError):
                    pass
        try:
            while not ui_app._closed.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            ui_app._closed.set()
            ui_app.revoke_all_remote_sessions()
            if tproc is not None:
                try:
                    tproc.terminate()
                    tproc.wait(timeout=3)
                except Exception:
                    try:
                        tproc.kill()
                    except Exception:
                        pass
            srv.shutdown()
            srv.server_close()
    else:
        print(f"Baxx Tool Installer & Security UI listening at http://127.0.0.1:{p}")
        start_ui_server(port=p, background=False)
