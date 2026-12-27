"""AES-256-GCM SecretVault slash commands."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from core.output import emit

logger = logging.getLogger(__name__)

def _prompt_secret(label: str, *, baxx=None) -> str:
    import getpass
    import sys as _sys
    if baxx is not None and getattr(baxx, "_in_web_ui", False):
        raise RuntimeError("WEB_UI_SECRET_PROMPT_BLOCKED")
    if _sys.stdin.isatty():
        return getpass.getpass(label)
    return input(label)


def _get_vault_stack(baxx):
    sv = getattr(baxx, "secret_vault", None)
    if sv is None:
        from core.vault import SecretVault
        ap = getattr(baxx, "account_paths", None)
        if ap is not None:
            sv = SecretVault(path=ap.vault_secrets_file, obsidian_dir=ap.vault_dir)
        else:
            sv = SecretVault()
        baxx.secret_vault = sv
    return sv


def _cmd_vault(baxx, rest: str):
    """Manage AES-256-GCM SecretVault & safe Obsidian index (/vault [status|init|unlock|lock|list|set|get|add-api|add-login|add-secret|delete|sync-obsidian|reset])."""
    import shlex
    from core.vault import VaultAuthError, VaultError, VaultLockedError

    def _emit_vault_step(action_name: str, summary: str) -> None:
        fn = getattr(baxx, "_trace_step", None)
        if callable(fn):
            try:
                fn("vault", "core/subsystem_commands.py:_cmd_vault", f"/vault {action_name}: {summary}")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)

    def _print_vault_lock_hint(st: dict) -> None:
        if not st.get("initialized"):
            emit("  Vault is not initialized yet. Run `/vault init` in CLI or create a vault in Setup → Vault.")
        else:
            cnt = int(st.get("entries_count") or 0)
            emit(
                f"  Vault is LOCKED ({cnt} encrypted entry/entries). "
                "Unlock in Setup → Vault or run `/vault unlock` in CLI first."
            )

    sv = _get_vault_stack(baxx)
    try:
        tokens = shlex.split(rest or "")
    except ValueError as exc:
        emit()
        emit(f"  Invalid /vault arguments: {exc}")
        emit()
        return

    raw_action = tokens[0].lower() if tokens else "status"
    alias_map = {
        "ls": "list",
        "set": "add-secret",
        "add": "add-secret",
        "rm": "delete",
        "remove": "delete",
        "del": "delete",
        "info": "get",
        "show": "get",
    }
    action = alias_map.get(raw_action, raw_action)
    args = tokens[1:]
    in_web_ui = bool(getattr(baxx, "_in_web_ui", False))

    emit()
    try:
        if action == "status":
            st = sv.status()
            emit(f"  Vault File   : {st['path']}")
            emit(f"  Initialized  : {st['initialized']}")
            emit(f"  State        : {'UNLOCKED' if st['unlocked'] else 'LOCKED'}")
            if st["unlocked"]:
                emit(f"  Auto-lock in : {st['ttl_remaining_s']}s")
            emit(f"  Entries      : {st['entries_count']}")
            _emit_vault_step("status", "UNLOCKED" if st["unlocked"] else "LOCKED")
        elif action == "init":
            st0 = sv.status()
            if st0.get("initialized"):
                emit("  SecretVault is already initialized. Run `/vault unlock` (or `/vault reset RESET_VAULT`).")
                _emit_vault_step("init", "already_initialized")
                emit()
                return
            if not args and in_web_ui:
                emit("  For passphrase privacy, initialize SecretVault in the Setup → Vault tab (masked input), or run `/vault init` in CLI.")
                _emit_vault_step("init", "directed_to_web_ui")
                emit()
                return
            p1 = args[0] if args else _prompt_secret("Create vault master passphrase (>=6 chars): ", baxx=baxx)
            if not args:
                p2 = _prompt_secret("Confirm passphrase: ", baxx=baxx)
                if p1 != p2:
                    emit("  Passphrases did not match.")
                    emit()
                    return
            st = sv.init_vault(p1)
            bm = getattr(baxx, "browser_manager", None)
            if bm is not None:
                bm.sync_ui_cookies_to_vault()
            emit(f"  Encrypted vault initialized and unlocked ({st['path']}, 0600).")
            _emit_vault_step("init", "initialized")
        elif action == "unlock":
            st0 = sv.status()
            if not st0.get("initialized"):
                emit("  Vault is not initialized yet. Run `/vault init` in CLI or create a vault in Setup → Vault.")
                _emit_vault_step("unlock", "not_initialized")
                emit()
                return
            if not args and in_web_ui:
                emit("  For passphrase privacy, unlock SecretVault in the Setup → Vault tab (masked input), or run `/vault unlock` in CLI.")
                _emit_vault_step("unlock", "directed_to_web_ui")
                emit()
                return
            pw = args[0] if args else _prompt_secret("Vault master passphrase: ", baxx=baxx)
            st = sv.unlock(pw)
            bm = getattr(baxx, "browser_manager", None)
            if bm is not None:
                bm.sync_ui_cookies_to_vault()
                bm.restore_vault_cookies_to_ui()
            emit(f"  Vault unlocked ({st['entries_count']} entries, auto-locks in {st['ttl_remaining_s']}s).")
            _emit_vault_step("unlock", f"unlocked ({st['entries_count']} entries)")
        elif action == "lock":
            bm = getattr(baxx, "browser_manager", None)
            if bm is not None:
                if sv.is_unlocked():
                    bm.sync_ui_cookies_to_vault()
                bm._wipe_transient_state()
            sv.lock()
            mcp_mgr = getattr(baxx, "mcp_manager", None)
            if mcp_mgr is not None:
                mcp_mgr.disconnect_vault_servers()
            emit("  SecretVault locked, AI browser cookies synced, and decrypted keys cleared from memory.")
            _emit_vault_step("lock", "locked")
        elif action == "list":
            st0 = sv.status()
            if not st0.get("unlocked"):
                _print_vault_lock_hint(st0)
                _emit_vault_step("list", "locked")
            else:
                items = sv.list_entries()
                if not items:
                    emit("  No credentials stored in vault yet.")
                else:
                    emit(f"  Vault Entries ({len(items)}, redacted):")
                    for item in items:
                        hosts = ", ".join(item["pinned_hosts"]) if item["pinned_hosts"] else "-"
                        emit(f"  • {item['handle']} [{item['kind']}] user={item['username'] or '-'} hosts={hosts}")
                _emit_vault_step("list", f"{len(items)} entries")
        elif action == "get":
            if not args:
                emit("Usage: /vault get <name>")
            else:
                st0 = sv.status()
                if not st0.get("unlocked"):
                    _print_vault_lock_hint(st0)
                    _emit_vault_step("get", "locked")
                else:
                    meta = sv.get_metadata(args[0])
                    if not meta:
                        emit(f"  No vault entry found for {args[0]!r}.")
                        _emit_vault_step("get", "not_found")
                    else:
                        hosts = ", ".join(meta["pinned_hosts"]) if meta["pinned_hosts"] else "-"
                        emit(f"  Handle  : {meta['handle']}")
                        emit(f"  Kind    : {meta['kind']}")
                        emit(f"  User    : {meta['username'] or '-'}")
                        emit(f"  Hosts   : {hosts}")
                        emit(f"  URL     : {meta['url'] or '-'}")
                        emit("  Secret  : [REDACTED — use Setup → Vault → Reveal in UI to view]")
                        _emit_vault_step("get", meta["handle"])
        elif action == "add-api":
            if len(args) < 2:
                emit("Usage: /vault add-api <name> <url_or_host> [api_key]")
            elif not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("add-api", "locked")
            elif len(args) < 3 and in_web_ui:
                emit("  Pass the API key or add it in Setup → Vault → '+ Add Password / API Key' (masked input).")
            else:
                name, target = args[0], args[1]
                key = args[2] if len(args) >= 3 else _prompt_secret(f"API key for {name}: ", baxx=baxx)
                pinned = [target] if "://" not in target else None
                url = target if "://" in target else ""
                meta = sv.set_entry(name, "api_key", {"api_key": key}, url=url, pinned_hosts=pinned)
                mgr = getattr(baxx, "web_api_manager", None)
                linked = mgr.link_vault_api(name, url=url) if mgr is not None else None
                extra = f" Auto-enabled Web API `{linked['name']}`." if linked else ""
                emit(f"  Saved encrypted API key {meta['handle']} (hosts: {meta['pinned_hosts']}). Obsidian index synced.{extra}")
                _emit_vault_step("add-api", meta["handle"])
        elif action == "add-login":
            if len(args) < 3:
                emit("Usage: /vault add-login <name> <login_url> <username> [password]")
            elif not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("add-login", "locked")
            elif len(args) < 4 and in_web_ui:
                emit("  Pass the password or add it in Setup → Vault → '+ Add Password / API Key' (masked input).")
            else:
                name, url, user = args[0], args[1], args[2]
                pwd = args[3] if len(args) >= 4 else _prompt_secret(f"Password for {user}@{url}: ", baxx=baxx)
                meta = sv.set_entry(name, "login", {"password": pwd}, url=url, username=user)
                emit(f"  Saved encrypted login {meta['handle']} for {user}. Obsidian index synced.")
                _emit_vault_step("add-login", meta["handle"])
        elif action == "add-secret":
            if not args:
                emit("Usage: /vault add-secret <name> [value]  (aliases: /vault set, /vault add)")
            elif not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("add-secret", "locked")
            elif len(args) < 2 and in_web_ui:
                emit("  Pass the value or add it in Setup → Vault → '+ Add Password / API Key' (masked input).")
            else:
                val = args[1] if len(args) >= 2 else _prompt_secret(f"Secret value for {args[0]}: ", baxx=baxx)
                meta = sv.set_entry(args[0], "secret", {"value": val})
                emit(f"  Saved encrypted secret {meta['handle']}.")
                _emit_vault_step("add-secret", meta["handle"])
        elif action == "delete":
            if not args:
                emit("Usage: /vault delete <name>  (aliases: rm, remove)")
            elif not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("delete", "locked")
            else:
                ok = sv.delete_entry(args[0])
                emit(f"  Deleted {args[0]!r}: {ok}")
                _emit_vault_step("delete", f"{args[0]}={ok}")
        elif action == "sync-obsidian":
            if not sv.is_unlocked():
                _print_vault_lock_hint(sv.status())
                _emit_vault_step("sync-obsidian", "locked")
            else:
                res = sv.sync_obsidian_index()
                emit(f"  {res} (redacted handles only — zero raw secrets written).")
                _emit_vault_step("sync-obsidian", "synced")
        elif action == "reset":
            if not args and in_web_ui:
                emit("  Pass `RESET_VAULT` (`/vault reset RESET_VAULT`) or use the Reset Vault button in Setup → Vault.")
                emit()
                return
            confirm = args[0] if args else _prompt_secret("Type RESET_VAULT to permanently delete secrets.vault.enc: ", baxx=baxx)
            if confirm != "RESET_VAULT":
                emit("  Cancelled (passphrase vault not deleted).")
                _emit_vault_step("reset", "cancelled")
            else:
                st = sv.reset_vault()
                mcp_mgr = getattr(baxx, "mcp_manager", None)
                if mcp_mgr is not None:
                    mcp_mgr.disconnect_vault_servers()
                emit(f"  Vault reset cleanly (initialized={st['initialized']}). Run `/vault init` to set a new passphrase.")
                _emit_vault_step("reset", "reset")
        else:
            emit(
                "Usage: /vault [status|init|unlock|lock|list|get|set|add-api|add-login|add-secret|delete|sync-obsidian|reset]"
            )
    except (VaultAuthError, VaultLockedError, VaultError, ValueError, KeyError) as exc:
        emit(f"  {exc}")
        _emit_vault_step(action, f"error: {type(exc).__name__}")
    except RuntimeError as exc:
        if "WEB_UI_SECRET_PROMPT_BLOCKED" in str(exc):
            emit("  Interactive passphrase prompt is disabled in Web UI chat; use the Setup → Vault tab.")
        else:
            raise
    emit()
