"""Isolated account binding helper for Baxx."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from core.memory import Memory

logger = logging.getLogger(__name__)


def bind_account(self, account_id: str, *, host_module=None):
    """Bind all tool, permission, memory, persona, and MCP subsystems to one isolated account."""
    from core.accounts import GENERAL_TOOLS
    from core.activation.manager import ActivationManager
    from core.dispatcher import CapabilityDispatcher
    from core.integration.manager import IntegrationManager
    from core.integration.registry import IntegrationRegistry
    from core.integration.tool_gate import ToolGate, resolve_mode
    from core.mcp import MCPManager
    from core.persona import PersonaManager
    from core.resources.capabilities import CapabilityRegistry
    from core.resources.manager import ResourceManager
    from core.resources.registry import ResourceRegistry

    if getattr(self, "browser_manager", None) is not None and hasattr(self.browser_manager, "close"):
        try:
            self.browser_manager.close()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in baxx.py: %s", exc)
    if getattr(self, "secret_vault", None) is not None:
        try:
            self.secret_vault.lock()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in baxx.py: %s", exc)
    self._research_manager = None
    self._deep_research_manager = None
    self._pending_blocked_task = None
    if getattr(self, "mcp_manager", None) is not None:
        try:
            self.mcp_manager.close_all()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in baxx.py: %s", exc)

    acct = self.account_manager.get(account_id) or self.account_manager.get_active()
    paths = self.account_manager.get_paths(acct.id)
    self.account_paths = paths

    mem_path = (
        Path(os.environ["BAXX_MEMORY_FILE"])
        if (acct.id == "account_1" and os.environ.get("BAXX_MEMORY_FILE"))
        else paths.memory_file
    )
    persona_path = (
        Path(os.environ["BAXX_PERSONA_FILE"])
        if (acct.id == "account_1" and os.environ.get("BAXX_PERSONA_FILE"))
        else paths.persona_file
    )

    self.memory = Memory(path=mem_path)
    self.persona = PersonaManager(path=persona_path)

    self.integration_registry = IntegrationRegistry(path=paths.registry_file)
    self.integration_manager = IntegrationManager(registry=self.integration_registry)
    self.capability_registry = CapabilityRegistry(
        integration_registry=self.integration_registry,
        path=paths.capabilities_file,
    )
    self.resource_registry = ResourceRegistry()
    self.resource_manager = ResourceManager(
        self.resource_registry,
        self.capability_registry,
    )
    self.activation_manager = ActivationManager(
        self.integration_registry,
        self.capability_registry,
        self.resource_manager,
        path=paths.activation_records_file,
    )
    self.tool_gate = ToolGate(
        activation=self.activation_manager,
        integration=self.integration_manager,
        mode=resolve_mode(),
        permissions_path=paths.permissions_file,
        audit_path=paths.audit_file,
    )
    self._tool_gate = self.tool_gate
    self._activation_manager = self.activation_manager
    self._integration_manager = self.integration_manager

    from core.tool_hub import ToolHub
    self.tool_hub = ToolHub(
        integration_manager=self.integration_manager,
        capability_registry=self.capability_registry,
        activation_manager=self.activation_manager,
        tool_gate=self.tool_gate,
    )

    from core.category_loader import BUILTIN_CATEGORIES_DIR, CategoryValidationError, load_categories
    _cat_dirs = (BUILTIN_CATEGORIES_DIR, paths.data_dir / "categories") if hasattr(paths, "data_dir") else (BUILTIN_CATEGORIES_DIR,)
    try:
        self.categories = load_categories(manifest_dirs=_cat_dirs, tool_hub=self.tool_hub)
    except (OSError, CategoryValidationError) as exc:
        import logging as _logging

        _logging.getLogger(__name__).warning("Category loader skipped due to manifest error: %s", exc)
        self.categories = {}

    self.dispatcher = CapabilityDispatcher(
        baxx=self,
        capability_registry=self.capability_registry,
        integration_manager=self.integration_manager,
        tool_gate=self.tool_gate,
        builtin_tools=GENERAL_TOOLS if acct.general_only else None,
        tool_hub=self.tool_hub,
    )

    self.mcp_manager = MCPManager(config_path=paths.mcp_servers_file)
    self.mcp_manager.restore_approved_servers(
        integration_manager=self.integration_manager,
        capability_registry=self.capability_registry,
        activation_manager=self.activation_manager,
        permission_policy=self.tool_gate.policy,
    )

    from core.reports import ReportManager
    reports_path = (
        Path(os.environ["BAXX_REPORTS_FILE"])
        if (acct.id == "account_1" and os.environ.get("BAXX_REPORTS_FILE"))
        else paths.reports_file
    )
    self.report_manager = ReportManager(path=reports_path)

    from core.chats import ChatStore
    chats_path = (
        Path(os.environ["BAXX_CHATS_DIR"])
        if (acct.id == "account_1" and os.environ.get("BAXX_CHATS_DIR"))
        else paths.chats_dir
    )
    self.chat_store = ChatStore(chats_dir=chats_path)
    self.chat_store.get_active_chat()

    from core.vault import SecretVault
    from core.apis import WebAPIManager
    from core.browser import BrowserProfileManager

    vault_path = (
        Path(os.environ["BAXX_SECRET_VAULT_FILE"])
        if (acct.id == "account_1" and os.environ.get("BAXX_SECRET_VAULT_FILE"))
        else paths.vault_secrets_file
    )
    web_apis_path = (
        Path(os.environ["BAXX_WEB_APIS_FILE"])
        if (acct.id == "account_1" and os.environ.get("BAXX_WEB_APIS_FILE"))
        else paths.web_apis_file
    )
    browser_dir = (
        Path(os.environ["BAXX_BROWSER_PROFILE_DIR"])
        if (acct.id == "account_1" and os.environ.get("BAXX_BROWSER_PROFILE_DIR"))
        else paths.browser_profile_dir
    )
    self.secret_vault = SecretVault(path=vault_path, obsidian_dir=paths.vault_dir)
    self.web_api_manager = WebAPIManager(
        path=web_apis_path,
        secret_vault=self.secret_vault,
        tool_gate=self.tool_gate,
    )
    self.browser_manager = BrowserProfileManager(
        profile_dir=browser_dir,
        secret_vault=self.secret_vault,
        tool_gate=self.tool_gate,
    )
    if getattr(self, "mcp_manager", None) is not None:
        self.mcp_manager.secret_vault = self.secret_vault
    from core.trace_store import TraceDocumentStore
    traces_dir = (
        Path(os.environ["BAXX_TRACES_DIR"])
        if (acct.id == "account_1" and os.environ.get("BAXX_TRACES_DIR"))
        else (paths.root / "traces")
    )
    self.trace_store = TraceDocumentStore(traces_dir=traces_dir)
    from core.adaptive import AdaptiveHookPipeline
    adaptive_dir = (
        Path(os.environ["BAXX_ADAPTIVE_DIR"])
        if (acct.id == "account_1" and os.environ.get("BAXX_ADAPTIVE_DIR"))
        else (paths.root / "adaptive")
    )
    self.adaptive = AdaptiveHookPipeline(adaptive_dir=adaptive_dir)
    from core.training import EvalRegressionGate, LoraPipelineManager, TrainingDatasetCurator
    self.curator = TrainingDatasetCurator(adaptive_dir=adaptive_dir)
    self.eval_gate = EvalRegressionGate(adaptive_dir=adaptive_dir)
    self.lora_manager = LoraPipelineManager(account_root=paths.root, adaptive_dir=adaptive_dir)
    active_lora = self.lora_manager.get_active_adapter()
    if getattr(self, "runtime", None) is not None and hasattr(self.runtime, "set_lora_adapters"):
        self.runtime.set_lora_adapters([active_lora] if active_lora else [], restart_if_running=False)
    import sys as _sys
    try:
        from core.integration.install import attach_gate
        attach_gate(self, host_module)
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
        logger.debug("Fallback skipped in baxx.py: %s", exc)
    return acct
