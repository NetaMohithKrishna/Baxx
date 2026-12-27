"""Lazy subsystem property accessors mixin for BaxxUIApp."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from pathlib import Path
from typing import Any

from core.installer import RepoInstaller

logger = logging.getLogger(__name__)


class _BaxxAppAccessorsMixin:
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
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                    logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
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
