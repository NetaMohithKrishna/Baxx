"""Multi-account manager with strict per-account tool & data isolation.

Initial startup provides strictly 1 primary account:
  - account_1 ("Account 1"): active by default, owns all existing tools & workspace data.

Users can create additional accounts (`account_2`, `account_3`, or custom names) anytime;
each new account starts completely isolated with ONLY general tools (calculator, date_time,
facts, memory) and no shared memory, notes, RAG docs, or external tools.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.config import BASE_DIR

GENERAL_TOOLS: tuple[str, ...] = ("calculator", "date_time", "facts", "memory")

_GENERAL_TOOL_CAPS: dict[str, tuple[str, ...]] = {
    "calculator": ("calculation",),
    "date_time": ("date_time",),
    "facts": ("factual_question",),
    "memory": ("memory_recall", "memory_write", "memory_delete"),
}

_LLM_CORE_CAPS: tuple[str, ...] = (
    "coding",
    "complex_reasoning",
    "large_model_synthesis",
    "summarization",
)

DEFAULT_ACCOUNTS_PATH = BASE_DIR / "data" / "accounts.json"
DEFAULT_ACCOUNTS_ROOT = BASE_DIR / "data" / "accounts"


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", (name or "").strip().lower()).strip("_")
    return slug[:36] or f"account_{int(time.time())}"


@dataclass(frozen=True)
class AccountPaths:
    account_id: str
    root: Path
    memory_file: Path
    persona_file: Path
    permissions_file: Path
    audit_file: Path
    registry_file: Path
    capabilities_file: Path
    activation_records_file: Path
    mcp_servers_file: Path
    installed_tools_dir: Path
    staging_dir: Path
    vault_dir: Path
    rag_db: Path
    databases_dir: Path
    reports_file: Path
    chats_dir: Path
    attachments_dir: Path
    vault_secrets_file: Path | None = None
    web_apis_file: Path | None = None
    browser_profile_dir: Path | None = None

    def to_dict(self) -> dict[str, str]:
        out = {
            "account_id": self.account_id,
            "root": str(self.root),
            "memory_file": str(self.memory_file),
            "persona_file": str(self.persona_file),
            "permissions_file": str(self.permissions_file),
            "audit_file": str(self.audit_file),
            "registry_file": str(self.registry_file),
            "capabilities_file": str(self.capabilities_file),
            "activation_records_file": str(self.activation_records_file),
            "mcp_servers_file": str(self.mcp_servers_file),
            "installed_tools_dir": str(self.installed_tools_dir),
            "staging_dir": str(self.staging_dir),
            "vault_dir": str(self.vault_dir),
            "rag_db": str(self.rag_db),
            "databases_dir": str(self.databases_dir),
            "reports_file": str(self.reports_file),
            "chats_dir": str(self.chats_dir),
            "attachments_dir": str(self.attachments_dir),
        }
        if self.vault_secrets_file is not None:
            out["vault_secrets_file"] = str(self.vault_secrets_file)
        if self.web_apis_file is not None:
            out["web_apis_file"] = str(self.web_apis_file)
        if self.browser_profile_dir is not None:
            out["browser_profile_dir"] = str(self.browser_profile_dir)
        return out


@dataclass
class Account:
    id: str
    name: str
    description: str = ""
    general_only: bool = True
    is_initial: bool = False
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


class AccountManager:
    """Manages isolated user accounts with atomic 0600 persistence."""

    def __init__(
        self,
        path: str | Path | None = None,
        accounts_root: str | Path | None = None,
    ) -> None:
        env_file = os.environ.get("BAXX_ACCOUNTS_FILE")
        env_root = os.environ.get("BAXX_ACCOUNTS_ROOT")
        self.path = Path(path) if path else (Path(env_file) if env_file else DEFAULT_ACCOUNTS_PATH)
        self.accounts_root = (
            Path(accounts_root)
            if accounts_root
            else (Path(env_root) if env_root else DEFAULT_ACCOUNTS_ROOT)
        )
        self._isolated_primary = (
            self.accounts_root.resolve() != DEFAULT_ACCOUNTS_ROOT.resolve()
            or os.environ.get("BAXX_ACCOUNTS_ISOLATE_PRIMARY") == "1"
        )
        self._accounts: dict[str, Account] = {}
        self.active_id: str = "account_1"
        self._load()

    def _seed_initial_accounts(self) -> None:
        now = time.time()
        self._accounts = {
            "account_1": Account(
                id="account_1",
                name="Account 1",
                description="Primary account with all existing tools and workspace data.",
                general_only=False,
                is_initial=True,
                created_at=now,
            ),
        }
        self.active_id = "account_1"

    def _load(self) -> None:
        if not self.path.exists():
            self._seed_initial_accounts()
            self._ensure_all_storages()
            self._save()
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._seed_initial_accounts()
            self._ensure_all_storages()
            self._save()
            return

        if not isinstance(data, dict) or not isinstance(data.get("accounts"), list):
            self._seed_initial_accounts()
            self._ensure_all_storages()
            self._save()
            return

        loaded: dict[str, Account] = {}
        for raw in data.get("accounts") or []:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            aid = str(raw["id"]).strip().lower()
            if not aid:
                continue
            loaded[aid] = Account(
                id=aid,
                name=str(raw.get("name") or aid)[:64],
                description=str(raw.get("description") or "")[:200],
                general_only=bool(raw.get("general_only", aid != "account_1")),
                is_initial=bool(raw.get("is_initial", aid == "account_1")),
                created_at=float(raw.get("created_at") or time.time()),
            )

        if "account_1" not in loaded:
            self._seed_initial_accounts()
            for aid, acct in loaded.items():
                if aid not in self._accounts:
                    self._accounts[aid] = acct
        else:
            self._accounts = loaded

        aid = str(data.get("active_id") or "account_1").strip().lower()
        self.active_id = aid if aid in self._accounts else "account_1"
        self._ensure_all_storages()

    def _save(self) -> None:
        payload = {
            "version": 1,
            "active_id": self.active_id,
            "accounts": [a.to_dict() for a in self._accounts.values()],
        }
        _atomic_write_json(self.path, payload)

    def get_paths(self, account_id: str | None = None) -> AccountPaths:
        aid = _slugify(account_id or self.active_id)
        if aid == "account_1" and not self._isolated_primary:
            return AccountPaths(
                account_id="account_1",
                root=BASE_DIR / "data",
                memory_file=BASE_DIR / "memory.json",
                persona_file=BASE_DIR / "data" / "persona.json",
                permissions_file=BASE_DIR / "permissions.json",
                audit_file=BASE_DIR / "data" / "audit.jsonl",
                registry_file=BASE_DIR / "data" / "integrations" / "registry.json",
                capabilities_file=BASE_DIR / "data" / "integrations" / "capabilities.json",
                activation_records_file=BASE_DIR / "data" / "activation" / "records.json",
                mcp_servers_file=BASE_DIR / "data" / "mcp" / "servers.json",
                installed_tools_dir=BASE_DIR / "data" / "installed_tools",
                staging_dir=BASE_DIR / "data" / "staging",
                vault_dir=BASE_DIR / "data" / "vault",
                rag_db=BASE_DIR / "data" / "rag" / "baxx_rag.db",
                databases_dir=BASE_DIR / "data" / "databases",
                reports_file=BASE_DIR / "data" / "reports.jsonl",
                chats_dir=BASE_DIR / "data" / "chats",
                attachments_dir=BASE_DIR / "data" / "attachments",
                vault_secrets_file=BASE_DIR / "data" / "secrets.vault.enc",
                web_apis_file=BASE_DIR / "data" / "web_apis.json",
                browser_profile_dir=BASE_DIR / "data" / "browser_profile",
            )

        root = self.accounts_root / aid
        return AccountPaths(
            account_id=aid,
            root=root,
            memory_file=root / "memory.json",
            persona_file=root / "persona.json",
            permissions_file=root / "permissions.json",
            audit_file=root / "audit.jsonl",
            registry_file=root / "integrations" / "registry.json",
            capabilities_file=root / "integrations" / "capabilities.json",
            activation_records_file=root / "activation" / "records.json",
            mcp_servers_file=root / "mcp" / "servers.json",
            installed_tools_dir=root / "installed_tools",
            staging_dir=root / "staging",
            vault_dir=root / "vault",
            rag_db=root / "rag" / "baxx_rag.db",
            databases_dir=root / "databases",
            reports_file=root / "reports.jsonl",
            chats_dir=root / "chats",
            attachments_dir=root / "attachments",
            vault_secrets_file=root / "secrets.vault.enc",
            web_apis_file=root / "web_apis.json",
            browser_profile_dir=root / "browser_profile",
        )

    def _ensure_all_storages(self) -> None:
        for acct in self._accounts.values():
            self._ensure_account_storage(acct)

    def _ensure_account_storage(self, account: Account) -> AccountPaths:
        paths = self.get_paths(account.id)
        for d in (
            paths.root,
            paths.installed_tools_dir,
            paths.staging_dir,
            paths.vault_dir,
            paths.rag_db.parent,
            paths.databases_dir,
            paths.chats_dir,
            paths.attachments_dir,
            paths.registry_file.parent,
            paths.activation_records_file.parent,
            paths.mcp_servers_file.parent,
            *(
                (paths.browser_profile_dir,)
                if paths.browser_profile_dir is not None
                else ()
            ),
        ):
            d.mkdir(parents=True, exist_ok=True)
            try:
                d.chmod(0o700)
            except OSError:
                pass

        # Account 1 under production root already has the workspace state files.
        if account.id == "account_1" and not self._isolated_primary:
            return paths

        # Isolated account seeding: strictly general tools only (or all general when general_only=False in tests)
        if not paths.memory_file.exists():
            _atomic_write_json(paths.memory_file, [])

        if not paths.permissions_file.exists():
            perm_tools = {t: "allow" for t in GENERAL_TOOLS}
            if not account.general_only:
                perm_tools.update({
                    "obsidian": "allow",
                    "rag": "allow",
                    "coding_agent": "ask",
                    "mcp:*": "ask",
                })
            _atomic_write_json(
                paths.permissions_file,
                {
                    "version": 1,
                    "default_policy": "deny",
                    "tools": perm_tools,
                    "capabilities": {} if account.general_only else {"rag_index": "ask"},
                },
            )

        if not paths.mcp_servers_file.exists():
            _atomic_write_json(
                paths.mcp_servers_file,
                {"version": 1, "servers": [], "tools_cache": {}},
            )

        seed_tools = list(GENERAL_TOOLS)
        if not account.general_only:
            seed_tools.extend(["obsidian", "rag", "coding_agent"])

        if not paths.registry_file.exists():
            reg_payload: dict[str, Any] = {
                "baxx_qwen7b": {
                    "name": "baxx_qwen7b",
                    "version": "builtin",
                    "description": "Built-in Qwen 2.5 7B local reasoning model.",
                    "state": "integrated",
                    "capabilities": list(_LLM_CORE_CAPS),
                    "evidence": {
                        "total_uses": 0,
                        "successful_uses": 0,
                        "failed_uses": 0,
                        "capability_usage": {},
                        "workflow_usage": {},
                    },
                    "confidence": 0.0,
                }
            }
            for t in seed_tools:
                caps = list(_GENERAL_TOOL_CAPS.get(t) or (t,))
                reg_payload[t] = {
                    "name": t,
                    "version": "",
                    "description": f"Built-in {t} tool",
                    "state": "integrated",
                    "capabilities": caps,
                    "evidence": {
                        "total_uses": 0,
                        "successful_uses": 0,
                        "failed_uses": 0,
                        "capability_usage": {},
                        "workflow_usage": {},
                    },
                    "confidence": 0.0,
                }
            _atomic_write_json(paths.registry_file, reg_payload)

        if not paths.capabilities_file.exists():
            cap_list = [
                {
                    "capability": cap,
                    "tool_name": "baxx_qwen7b",
                    "resource_name": "qwen7b",
                    "priority": 100,
                }
                for cap in _LLM_CORE_CAPS
            ]
            for t in seed_tools:
                for cap in _GENERAL_TOOL_CAPS.get(t, (t,)):
                    cap_list.append({
                        "capability": cap,
                        "tool_name": t,
                        "resource_name": t,
                        "priority": 100,
                    })
            _atomic_write_json(paths.capabilities_file, cap_list)

        if not paths.activation_records_file.exists():
            act_payload: dict[str, Any] = {
                "baxx_qwen7b": {
                    "activated_capabilities": list(_LLM_CORE_CAPS),
                    "bindings": [
                        {
                            "capability": cap,
                            "priority": 100,
                            "resource_name": "qwen7b",
                            "tool_name": "baxx_qwen7b",
                        }
                        for cap in _LLM_CORE_CAPS
                    ],
                    "last_error": "",
                    "package_id": "baxx_qwen7b",
                    "resources_started": [],
                    "state": "active",
                }
            }
            for t in seed_tools:
                caps = list(_GENERAL_TOOL_CAPS.get(t) or (t,))
                act_payload[t] = {
                    "activated_capabilities": caps,
                    "bindings": [
                        {
                            "capability": cap,
                            "priority": 100,
                            "resource_name": t,
                            "tool_name": t,
                        }
                        for cap in caps
                    ],
                    "last_error": "",
                    "package_id": t,
                    "resources_started": [],
                    "state": "active",
                }
            _atomic_write_json(paths.activation_records_file, act_payload)

        return paths

    def list_accounts(self) -> list[Account]:
        return list(self._accounts.values())

    def get(self, account_id: str) -> Account | None:
        return self._accounts.get((account_id or "").strip().lower())

    def get_active(self) -> Account:
        return self._accounts.get(self.active_id) or self._accounts["account_1"]

    def set_active(self, account_id: str) -> Account:
        aid = (account_id or "").strip().lower()
        if aid not in self._accounts:
            raise KeyError(f"Unknown account: {account_id!r}")
        self.active_id = aid
        self._ensure_account_storage(self._accounts[aid])
        self._save()
        return self._accounts[aid]

    def create_account(
        self,
        name: str = "",
        *,
        description: str = "",
        activate: bool = True,
    ) -> Account:
        clean_name = " ".join((name or "").split())[:64]
        if not clean_name:
            n = len(self._accounts) + 1
            while f"account_{n}" in self._accounts:
                n += 1
            clean_name = f"Account {n}"
            aid = f"account_{n}"
        else:
            base = _slugify(clean_name)
            aid = base
            i = 2
            while aid in self._accounts:
                aid = f"{base[:30]}_{i}"
                i += 1

        acct = Account(
            id=aid,
            name=clean_name,
            description=(description or "Isolated account with only general tools.")[:200],
            general_only=True,
            is_initial=False,
            created_at=time.time(),
        )
        self._accounts[aid] = acct
        self._ensure_account_storage(acct)
        if activate:
            self.active_id = aid
        self._save()
        return acct

    def rename_account(self, account_id: str, new_name: str) -> Account:
        aid = (account_id or "").strip().lower()
        acct = self._accounts.get(aid)
        if acct is None:
            raise KeyError(f"Unknown account: {account_id!r}")
        clean = " ".join((new_name or "").split())[:64]
        if not clean:
            raise ValueError("Account name cannot be empty.")
        acct.name = clean
        self._save()
        return acct

    def delete_account(self, account_id: str, *, purge_data: bool = False) -> bool:
        aid = (account_id or "").strip().lower()
        acct = self._accounts.get(aid)
        if acct is None:
            return False
        if acct.is_initial or aid == "account_1":
            raise ValueError(f"Primary account {aid!r} cannot be deleted.")
        del self._accounts[aid]
        if self.active_id == aid:
            self.active_id = "account_1"
        self._save()
        if purge_data:
            target = (self.accounts_root / aid).resolve()
            root_res = self.accounts_root.resolve()
            if target != root_res and root_res in target.parents and target.exists():
                shutil.rmtree(target, ignore_errors=True)
        return True
