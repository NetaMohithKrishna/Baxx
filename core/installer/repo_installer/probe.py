from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from .archive_scan import PERMISSION_LABELS, classify_trust_tier, translate_warning

logger = logging.getLogger(__name__)


class _ProbeMixin:
    _SAFE_PROBE_INPUT_NAMES = ("text", "input", "query", "value", "msg", "message", "expr", "expression", "name")
    _UNSAFE_PROBE_NAME_TOKENS = (
        "delete", "remove", "drop", "write", "save", "exec", "run",
        "install", "create", "update", "insert", "send", "post", "kill", "reset", "clear", "cli_",
    )

    def probe_tool_io_profiles(
        self,
        tools: list[Any],
        client: Any,
        *,
        sample_input: str = "test",
    ) -> list[dict[str, Any]]:
        """Safely probe read-only MCP tools with a harmless sample input to list real inputs & outputs.

        Never calls mutating, destructive, or `cli_*` tools. Private/dunder schema kwargs (`_...`)
        are stripped from reported inputs. Verified working tools are sorted first.
        """
        profiles: list[dict[str, Any]] = []
        for t in tools or ():
            tname = str(getattr(t, "name", "") or "")
            low = tname.lower()
            schema = getattr(t, "input_schema", None) or {}
            raw_props = schema.get("properties") if isinstance(schema, dict) else {}
            inputs = [k for k in (raw_props or {}).keys() if not str(k).startswith("_")]
            required = [k for k in (schema.get("required") or []) if not str(k).startswith("_")]

            is_unsafe = any(tok in low for tok in self._UNSAFE_PROBE_NAME_TOKENS)
            probe_arg = next((k for k in inputs if k.lower() in self._SAFE_PROBE_INPUT_NAMES), None)
            can_probe = (not is_unsafe) and (probe_arg is not None) and (len(required) <= 1) and (
                not required or required[0] == probe_arg
            )

            profile: dict[str, Any] = {
                "name": tname,
                "inputs": inputs,
                "required": required,
                "probed": False,
                "ok": False,
                "output_type": "unknown",
                "output_preview": "",
                "status": "untested_side_effect_risk" if is_unsafe else "untested_signature_only",
            }
            if can_probe and client is not None and callable(getattr(client, "call_tool", None)):
                profile["probed"] = True
                try:
                    call_res = client.call_tool(tname, {probe_arg: sample_input})
                    ok_call = bool(getattr(call_res, "ok", False))
                    txt = str(getattr(call_res, "text", "") or "").strip()
                    profile["ok"] = ok_call
                    if ok_call:
                        profile["output_type"] = "str" if txt else "empty"
                        profile["output_preview"] = txt.replace("\n", " ")[:120]
                        profile["status"] = "verified" if txt else "verified_empty"
                    else:
                        profile["output_preview"] = str(getattr(call_res, "error", "") or "")[:120]
                        profile["status"] = "probe_failed"
                except Exception as exc:
                    profile["ok"] = False
                    profile["output_preview"] = str(exc)[:120]
                    profile["status"] = "probe_error"
            profiles.append(profile)

        profiles.sort(key=lambda p: (0 if p["ok"] else (1 if p["probed"] else 2), p["name"]))
        return profiles

    def dry_run_discover(self, baxx_tool: str, mcp_manager: Any) -> dict[str, Any]:
        """Connect temporarily (read-only tools/list + safe I/O probe) without enabling or granting permission."""
        if mcp_manager is None:
            raise RuntimeError("MCPManager not available.")
        from core.mcp.client import connect_mcp_client

        tool_name = baxx_tool[4:] if baxx_tool.startswith("mcp:") else baxx_tool
        cfg = mcp_manager.get_server(tool_name)
        if cfg is None:
            raise KeyError(f"Unknown MCP server: {tool_name!r}")
        was_enabled = cfg.enabled
        client = connect_mcp_client(cfg)
        try:
            tools = client.list_tools()
            io_profiles = self.probe_tool_io_profiles(tools, client) if not cfg.allow_network else []
            mcp_manager._tools_cache[tool_name] = tools
            mcp_manager._save()
            caps = [t.capability for t in tools]
            manifest = self.load_manifest()
            if baxx_tool in manifest and caps:
                manifest[baxx_tool]["proposed_capabilities"] = caps
                if io_profiles:
                    manifest[baxx_tool]["io_profiles"] = io_profiles
                self.save_manifest(manifest)
            self.audit.log("repo_dry_run_discover", baxx_tool, "ok", f"{len(tools)} tools discovered")
            return {
                "tool": baxx_tool,
                "discovered_tools": [t.to_dict() for t in tools],
                "io_profiles": io_profiles,
                "capabilities": caps,
                "still_locked": not was_enabled,
            }
        finally:
            client.close()

    def smoke_test_tool(self, baxx_tool: str, mcp_manager: Any) -> dict[str, Any]:
        """Run a sandboxed read-only MCP startup & tools/list + safe I/O probe returning structured pass/fail."""
        from core.mcp.client import is_bwrap_available

        try:
            res = self.dry_run_discover(baxx_tool, mcp_manager)
            names = [t["name"] for t in res.get("discovered_tools") or []]
            io_profiles = list(res.get("io_profiles") or [])
            verified_tools = [p["name"] for p in io_profiles if p.get("ok")]
            manifest = self.load_manifest()
            if baxx_tool in manifest:
                manifest[baxx_tool]["smoke_test_ok"] = bool(names)
                if io_profiles:
                    manifest[baxx_tool]["io_profiles"] = io_profiles
                self.save_manifest(manifest)
            return {
                "ok": bool(names),
                "tool": baxx_tool,
                "discovered_tools": names,
                "verified_tools": verified_tools,
                "io_profiles": io_profiles,
                "still_locked": res.get("still_locked", True),
                "sandboxed": is_bwrap_available(),
                "error": "" if names else "Tool started but exposed 0 callable tools.",
            }
        except Exception as exc:
            self.audit.log("repo_smoke_test", baxx_tool, "fail", str(exc))
            return {
                "ok": False,
                "tool": baxx_tool,
                "discovered_tools": [],
                "still_locked": True,
                "sandboxed": is_bwrap_available(),
                "error": str(exc),
            }

    def list_tools_status(
        self,
        integration_manager: Any,
        capability_registry: Any,
        activation_manager: Any,
        permission_policy: Any,
    ) -> list[dict[str, Any]]:
        manifest = self.load_manifest()
        records = integration_manager.registry.all() if integration_manager else []
        cap_by_tool: dict[str, list[str]] = {}
        if capability_registry:
            for b in capability_registry.all():
                cap_by_tool.setdefault(b.tool_name, []).append(b.capability)

        seen: set[str] = set()
        out: list[dict[str, Any]] = []

        for rec in sorted(records, key=lambda r: r.name):
            seen.add(rec.name)
            meta = manifest.get(rec.name) or {}
            pol = permission_policy.resolve(rec.name) if permission_policy else "deny"
            active = bool(activation_manager and activation_manager.is_active(rec.name))
            reg_caps = cap_by_tool.get(rec.name, [])
            ev = rec.evidence
            warnings = meta.get("security_warnings", [])
            trust = classify_trust_tier(warnings, allow_network=False, detected_kind=meta.get("detected_kind", "python_library"))
            out.append({
                "name": rec.name,
                "version": rec.version or meta.get("version", ""),
                "description": rec.description or meta.get("description", ""),
                "state": rec.state.value,
                "permission": pol,
                "permission_label": PERMISSION_LABELS.get(pol, pol),
                "active": active,
                "in_capability_registry": bool(reg_caps),
                "capabilities": reg_caps or list(meta.get("proposed_capabilities") or rec.capabilities or []),
                "repo_url": meta.get("repo_url", ""),
                "installed_from_repo": rec.name in manifest,
                "dependencies": meta.get("dependencies", []),
                "isolated_venv": bool(meta.get("isolated_venv")),
                "smoke_test_ok": meta.get("smoke_test_ok"),
                "security_warnings": warnings,
                "plain_warnings": meta.get("plain_warnings") or trust["plain_warnings"],
                "trust_tier": meta.get("trust_tier") or trust["trust_tier"],
                "trust_label": meta.get("trust_label") or trust["trust_label"],
                "trust_summary": meta.get("trust_summary") or trust["trust_summary"],
                "uses": ev.total_uses if ev else 0,
                "successes": ev.successful_uses if ev else 0,
                "failures": ev.failed_uses if ev else 0,
            })

        for name, meta in manifest.items():
            if name in seen:
                continue
            pol = permission_policy.resolve(name) if permission_policy else "deny"
            warnings = meta.get("security_warnings", [])
            trust = classify_trust_tier(warnings, allow_network=False, detected_kind=meta.get("detected_kind", "python_library"))
            out.append({
                "name": name,
                "version": meta.get("version", ""),
                "description": meta.get("description", ""),
                "state": "proposed",
                "permission": pol,
                "permission_label": PERMISSION_LABELS.get(pol, pol),
                "active": False,
                "in_capability_registry": False,
                "capabilities": meta.get("proposed_capabilities", []),
                "repo_url": meta.get("repo_url", ""),
                "installed_from_repo": True,
                "dependencies": meta.get("dependencies", []),
                "isolated_venv": bool(meta.get("isolated_venv")),
                "smoke_test_ok": meta.get("smoke_test_ok"),
                "security_warnings": warnings,
                "plain_warnings": meta.get("plain_warnings") or trust["plain_warnings"],
                "trust_tier": meta.get("trust_tier") or trust["trust_tier"],
                "trust_label": meta.get("trust_label") or trust["trust_label"],
                "trust_summary": meta.get("trust_summary") or trust["trust_summary"],
                "uses": 0,
                "successes": 0,
                "failures": 0,
            })

        return out
