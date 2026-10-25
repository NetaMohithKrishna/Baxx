"""Slash command handlers for provider and chain management.

Dispatched by core.subsystem_commands.handle_subsystem_command.
Each handler receives (baxx, rest) where rest is the args string.

Commands:
  /providers                     list all providers
  /providers list                same
  /providers test <name>         health probe one provider
  /providers enable <name>
  /providers disable <name>
  /providers reload              reload registry.json from disk
  /providers show <name>         detail for one provider

  /chains                        list all chains
  /chains show <name>            chain entries + resolver status
  /chains set <name> p:m ...     replace chain entries
  /chains default <name>         set default chain
  /chains remove <name>          remove a chain
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# Providers
# ----------------------------------------------------------------------

def _format_provider(p, quota_tracker) -> str:
    """Format one provider for the list view."""
    status = "enabled" if p.enabled else "disabled"
    key_info = ""
    if p.api_key_env:
        has_key = bool(os.environ.get(p.api_key_env))
        key_info = f"  key={p.api_key_env} ({'set' if has_key else 'UNSET'})"

    # Quota snapshot
    quota = quota_tracker.status(p.name) if quota_tracker else {}
    rpd_count = quota.get("rpd_count", 0)
    rpm_count = quota.get("rpm_calls", 0)

    if p.rpd > 0:
        quota_info = f"  quota={rpd_count}/{p.rpd} rpd, {rpm_count}/{p.rpm} rpm"
    else:
        quota_info = "  quota=unlimited"

    caps = sorted({c for m in p.models for c in m.capabilities})
    cap_info = ", ".join(caps[:5]) + ("..." if len(caps) > 5 else "")

    return (
        f"  {p.name:<12} [{status:<8}] {p.display_name or p.name}\n"
        f"    models={len(p.models)}{key_info}{quota_info}\n"
        f"    cost={p.cost_tier}  trains_on_data={p.training_uses_data}  caps={cap_info}"
    )


def _cmd_providers(baxx, rest: str) -> None:
    from .registry import default_registry, RegistryError
    from .quota import QuotaTracker
    from .health import HealthChecker

    parts = rest.strip().split()
    action = parts[0].lower() if parts else "list"

    try:
        reg = default_registry()
    except RegistryError as exc:
        print(f"[providers] registry error: {exc}")
        return

    quota = QuotaTracker()

    # -------------------------------------------------- list (default)
    if action == "list":
        providers = reg.list()
        if not providers:
            print("[providers] registry is empty")
            return
        print(f"\n=== PROVIDERS ({len(providers)}) ===\n")
        for p in providers:
            print(_format_provider(p, quota))
            print()
        return

    # -------------------------------------------------- test
    if action == "test":
        if len(parts) < 2:
            print("usage: /providers test <name>")
            return
        name = parts[1]
        p = reg.get(name)
        if p is None:
            print(f"[providers] no such provider: {name}")
            return
        hc = HealthChecker(cache_ttl=0)  # bypass cache
        report = hc.check(p)
        if report.ok:
            print(f"[providers] {name}: OK  ({report.latency_ms:.0f}ms)")
        else:
            print(f"[providers] {name}: FAIL  {report.error}")
        return

    # -------------------------------------------------- show
    if action == "show":
        if len(parts) < 2:
            print("usage: /providers show <name>")
            return
        p = reg.get(parts[1])
        if p is None:
            print(f"[providers] no such provider: {parts[1]}")
            return
        print(f"\n=== {p.name} ===")
        print(f"  display_name: {p.display_name or p.name}")
        print(f"  base_url: {p.base_url}")
        print(f"  api_key_env: {p.api_key_env or '(none, local)'}")
        print(f"  training_uses_data: {p.training_uses_data}")
        print(f"  cost_tier: {p.cost_tier}")
        print(f"  rpm: {p.rpm}  rpd: {p.rpd}")
        print(f"  enabled: {p.enabled}")
        print(f"  models:")
        for m in p.models:
            caps = ", ".join(m.capabilities)
            print(f"    - {m.id}  ctx={m.context}  caps={caps}")
        print()
        return

    # -------------------------------------------------- enable/disable
    if action in ("enable", "disable"):
        if len(parts) < 2:
            print(f"usage: /providers {action} <name>")
            return
        try:
            if action == "enable":
                reg.enable(parts[1])
            else:
                reg.disable(parts[1])
            print(f"[providers] {action}d {parts[1]}")
        except RegistryError as exc:
            print(f"[providers] {exc}")
        return

    # -------------------------------------------------- reload
    if action == "reload":
        try:
            reg.reload()
            print(f"[providers] reloaded ({len(reg.list())} providers)")
        except RegistryError as exc:
            print(f"[providers] reload failed: {exc}")
        return

    print(f"[providers] unknown action {action!r}")
    print("usage: /providers [list|test|show|enable|disable|reload] [name]")


# ----------------------------------------------------------------------
# Chains
# ----------------------------------------------------------------------

def _cmd_chains(baxx, rest: str) -> None:
    from .registry import default_registry
    from .chains import ChainManager, ChainResolver
    from .quota import QuotaTracker
    from .health import HealthChecker

    parts = rest.strip().split()
    action = parts[0].lower() if parts else "list"

    chains = ChainManager()
    reg = default_registry()

    # -------------------------------------------------- list (default)
    if action == "list":
        names = chains.list_chains()
        default = chains.default_name()
        print(f"\n=== CHAINS ({len(names)}, default={default}) ===\n")
        for name in names:
            entries = chains.get(name)
            marker = " *" if name == default else ""
            print(f"  {name}{marker}  ({len(entries)} entries)")
            for e in entries:
                print(f"    - {e}")
            print()
        return

    # -------------------------------------------------- show
    if action == "show":
        if len(parts) < 2:
            print("usage: /chains show <name>")
            return
        name = parts[1]
        resolver = ChainResolver(
            registry=reg, chains=chains,
            quota=QuotaTracker(), health=HealthChecker(),
        )
        res = resolver.resolve(name)
        print(f"\n=== CHAIN {name} ===")
        print(res.format())
        print()
        return

    # -------------------------------------------------- set
    if action == "set":
        if len(parts) < 3:
            print("usage: /chains set <name> <provider:model> [more...]")
            return
        name = parts[1]
        entries = parts[2:]
        try:
            chains.set_chain(name, entries)
            print(f"[chains] {name} set to {len(entries)} entries:")
            for e in entries:
                print(f"  - {e}")
        except ValueError as exc:
            print(f"[chains] invalid entry: {exc}")
        return

    # -------------------------------------------------- default
    if action == "default":
        if len(parts) < 2:
            print("usage: /chains default <name>")
            return
        try:
            chains.set_default(parts[1])
            print(f"[chains] default = {parts[1]}")
        except ValueError as exc:
            print(f"[chains] {exc}")
        return

    # -------------------------------------------------- remove
    if action == "remove":
        if len(parts) < 2:
            print("usage: /chains remove <name>")
            return
        try:
            chains.remove_chain(parts[1])
            print(f"[chains] removed {parts[1]}")
        except ValueError as exc:
            print(f"[chains] {exc}")
        return

    print(f"[chains] unknown action {action!r}")
    print("usage: /chains [list|show|set|default|remove] [args]")
