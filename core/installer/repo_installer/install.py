from __future__ import annotations

import json
import logging
import re
import shutil
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from core.integration.models import IntegrationState
from core.integration.security import validate_public_url
from core.mcp.models import MCPServerConfig, MCPToolSpec

from .archive_scan import (
    PERMISSION_LABELS,
    RepoProposal,
    _safe_rel_path,
    _sanitize_tool_name,
    classify_trust_tier,
    translate_warning,
)

logger = logging.getLogger(__name__)


class _InstallMixin:
    @staticmethod
    def _generate_python_mcp_wrapper(
        tool_name: str,
        functions: list[dict[str, Any]],
    ) -> str:
        """Generate a stdio JSON-RPC 2.0 MCP server wrapping Python functions, classes, and CLIs."""
        fn_map_entries = []
        tool_defs = []
        for fn in functions:
            mod = fn["module"]
            fname = fn["name"]
            args = [a for a in (fn.get("args") or []) if not str(a).startswith("_")]
            doc = fn.get("doc") or f"Call {fname}"
            kind = fn.get("kind", "function")
            fn_map_entries.append({
                "name": fname,
                "module": mod,
                "kind": kind,
                "class_name": fn.get("class_name", ""),
                "method_name": fn.get("method_name", ""),
                "target": fn.get("target", ""),
                "args": args,
            })
            tool_defs.append({
                "name": fname,
                "description": doc,
                "inputSchema": {
                    "type": "object",
                    "properties": {a: {"type": "string"} for a in args},
                },
            })

        return (
            "#!/usr/bin/env python3\n"
            '"""Auto-generated Baxx MCP stdio wrapper."""\n'
            "import importlib, inspect, json, shlex, subprocess, sys\n"
            "from pathlib import Path\n\n"
            "_ROOT = Path(__file__).resolve().parent\n"
            "if (_ROOT / 'src').is_dir() and str(_ROOT / 'src') not in sys.path:\n"
            "    sys.path.insert(0, str(_ROOT / 'src'))\n"
            "if str(_ROOT) not in sys.path:\n"
            "    sys.path.insert(0, str(_ROOT))\n\n"
            f"TOOLS = {json.dumps(tool_defs, indent=2)}\n"
            f"DISPATCH = {json.dumps(fn_map_entries)}\n\n"
            "def _bind_kwargs(fn, raw_args):\n"
            "    sig = inspect.signature(fn)\n"
            "    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())\n"
            "    call_args = {}\n"
            "    for k, v in (raw_args or {}).items():\n"
            "        if not has_varkw and k not in sig.parameters:\n"
            "            continue\n"
            "        param = sig.parameters.get(k)\n"
            "        if param is not None and param.default is not inspect.Parameter.empty:\n"
            "            if v is None:\n"
            "                continue\n"
            "            if isinstance(param.default, str) and isinstance(v, str) and not v.strip():\n"
            "                continue\n"
            "            if isinstance(param.default, bool) and isinstance(v, str):\n"
            "                v = v.strip().lower() in ('1', 'true', 'yes')\n"
            "            elif isinstance(param.default, int) and not isinstance(param.default, bool) and isinstance(v, str):\n"
            "                try: v = int(v)\n"
            "                except ValueError: pass\n"
            "            elif isinstance(param.default, float) and isinstance(v, str):\n"
            "                try: v = float(v)\n"
            "                except ValueError: pass\n"
            "        call_args[k] = v\n"
            "    return call_args\n\n"
            "def _call(name, arguments):\n"
            "    for entry in DISPATCH:\n"
            "        if entry['name'] != name:\n"
            "            continue\n"
            "        kind = entry.get('kind', 'function')\n"
            "        mod_name = entry['module']\n"
            "        if kind == 'cli':\n"
            "            raw_cli = str((arguments or {}).get('args') or '')\n"
            "            target_fn = entry['target']\n"
            "            runner = (\n"
            "                'import importlib, shlex, sys; '\n"
            "                'mod = importlib.import_module(sys.argv[1]); '\n"
            "                'fn = getattr(mod, sys.argv[2]); '\n"
            "                'sys.argv = [sys.argv[1]] + shlex.split(sys.argv[3]); '\n"
            "                'fn()'\n"
            "            )\n"
            "            proc = subprocess.run(\n"
            "                [sys.executable, '-c', runner, mod_name, target_fn, raw_cli],\n"
            "                cwd=str(_ROOT),\n"
            "                capture_output=True,\n"
            "                text=True,\n"
            "                timeout=30,\n"
            "            )\n"
            "            if proc.returncode != 0:\n"
            "                raise RuntimeError((proc.stderr or proc.stdout or f'CLI exited {proc.returncode}').strip())\n"
            "            return (proc.stdout or proc.stderr or '(ok)').rstrip('\\r\\n')\n"
            "        mod = importlib.import_module(mod_name)\n"
            "        if kind == 'method':\n"
            "            cls = getattr(mod, entry['class_name'])\n"
            "            meth_name = entry['method_name']\n"
            "            raw_member = inspect.getattr_static(cls, meth_name)\n"
            "            if isinstance(raw_member, (staticmethod, classmethod)):\n"
            "                fn = getattr(cls, meth_name)\n"
            "            else:\n"
            "                fn = getattr(cls(), meth_name)\n"
            "        else:\n"
            "            fn = getattr(mod, entry['name'])\n"
            "        call_args = _bind_kwargs(fn, arguments)\n"
            "        res = fn(**call_args)\n"
            "        return str(res)\n"
            "    raise ValueError(f'Unknown tool: {name}')\n\n"
            "def main():\n"
            "    for line in sys.stdin:\n"
            "        line = line.strip()\n"
            "        if not line:\n"
            "            continue\n"
            "        msg = json.loads(line)\n"
            "        rid = msg.get('id')\n"
            "        if rid is None:\n"
            "            continue\n"
            "        method = msg.get('method')\n"
            "        if method == 'initialize':\n"
            f"            res = {{'protocolVersion': '2025-03-26', 'capabilities': {{'tools': {{}}}}, 'serverInfo': {{'name': {tool_name!r}, 'version': '0.1.0'}}}}\n"
            "        elif method == 'tools/list':\n"
            "            res = {'tools': TOOLS}\n"
            "        elif method == 'tools/call':\n"
            "            p = msg.get('params') or {}\n"
            "            try:\n"
            "                out = _call(p.get('name'), p.get('arguments') or {})\n"
            "                res = {'content': [{'type': 'text', 'text': out}], 'isError': False}\n"
            "            except Exception as exc:\n"
            "                res = {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True}\n"
            "        else:\n"
            "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': rid, 'error': {'code': -32601, 'message': 'Method not found'}}) + '\\n')\n"
            "            sys.stdout.flush()\n"
            "            continue\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': rid, 'result': res}) + '\\n')\n"
            "        sys.stdout.flush()\n\n\n"
            "if __name__ == '__main__':\n"
            "    main()\n"
        )

    def verify_and_install(
        self,
        staging_id: str,
        verified: dict[str, Any],
        integration_manager: Any,
        mcp_manager: Any = None,
        permission_policy: Any = None,
        *,
        human_confirmed: bool = True,
    ) -> dict[str, Any]:
        """Install verified staged repo into installed_tools/, keeping it LOCKED until permission is granted."""
        from ..guard import assert_human_install_allowed

        assert_human_install_allowed("repo_verify_install", human_confirmed=human_confirmed)
        clean_id = re.sub(r"[^A-Za-z0-9_-]", "", staging_id or "")
        stage_path = (self.staging_dir / clean_id).resolve()
        if not stage_path.is_dir():
            raise FileNotFoundError(f"Staging session {staging_id!r} not found or expired.")

        proposal_file = stage_path / ".baxx_proposal.json"
        orig = json.loads(proposal_file.read_text(encoding="utf-8")) if proposal_file.exists() else {}

        tool_name = _sanitize_tool_name(verified.get("tool_name") or orig.get("tool_name") or "tool")
        baxx_tool = f"mcp:{tool_name}"
        version = str(verified.get("version") or orig.get("version") or "0.1.0").strip()
        description = str(verified.get("description") or orig.get("description") or "").strip()
        repo_url = str(verified.get("repo_url") if "repo_url" in verified else orig.get("repo_url") or "").strip()
        if repo_url:
            repo_url = validate_public_url(repo_url)

        detected_kind = str(verified.get("detected_kind") or orig.get("detected_kind") or "python_library")
        if detected_kind not in ("python_library", "python_cli", "mcp_python", "mcp_node"):
            raise ValueError(f"Unsupported detected_kind: {detected_kind!r}")
        entrypoint = str(verified.get("entrypoint") or orig.get("entrypoint") or "_baxx_mcp_server.py")
        rel_entry = _safe_rel_path(entrypoint)
        exported_funcs = orig.get("exported_functions") or []
        selected_funcs = verified.get("selected_functions")
        if isinstance(selected_funcs, list) and exported_funcs:
            wanted = {str(x) for x in selected_funcs}
            filtered = [fn for fn in exported_funcs if fn.get("name") in wanted]
            if not filtered:
                raise ValueError("Please keep at least one detected function selected.")
            exported_funcs = filtered

        dest = (self.install_dir / tool_name).resolve()
        dest.relative_to(self.install_dir.resolve())
        entry_target = (dest / rel_entry).resolve()
        entry_target.relative_to(dest)
        if dest.exists():
            shutil.rmtree(dest)

        if proposal_file.exists():
            proposal_file.unlink()
        shutil.move(str(stage_path), str(dest))

        if detected_kind in ("python_library", "python_cli"):
            wrapper_code = self._generate_python_mcp_wrapper(tool_name, exported_funcs)
            (dest / "_baxx_mcp_server.py").write_text(wrapper_code, encoding="utf-8")
            command = [sys.executable, str(dest / "_baxx_mcp_server.py")]
        elif detected_kind == "mcp_node":
            command = ["node", str(dest / rel_entry)]
        else:
            command = [sys.executable, str(dest / rel_entry)]

        # Register as disabled in MCPManager until explicit permission is granted
        cached_specs: list[MCPToolSpec] = []
        if detected_kind in ("python_library", "python_cli"):
            for fn in exported_funcs[:12]:
                cached_specs.append(
                    MCPToolSpec(
                        server_name=tool_name,
                        name=fn["name"],
                        description=fn.get("doc") or "",
                        input_schema={
                            "type": "object",
                            "properties": {a: {"type": "string"} for a in (fn.get("args") or [])},
                        },
                    )
                )

        if mcp_manager is not None:
            mcp_manager.add_server(
                MCPServerConfig(
                    name=tool_name,
                    transport="stdio",
                    command=command,
                    enabled=False,  # stays disabled until permission is granted!
                    description=description,
                )
            )
            if cached_specs:
                mcp_manager._tools_cache[tool_name] = cached_specs
                mcp_manager._save()

        # Register in IntegrationManager as PROPOSED / AWAITING_APPROVAL (NOT INTEGRATED, NOT in CapabilityRegistry)
        rec = integration_manager.registry.get(baxx_tool)
        if rec is None:
            integration_manager.discover(baxx_tool, version=version, description=description)
        proposal_info = integration_manager.proposal(baxx_tool)

        # Ensure permissions.json stays explicitly 'deny' until user grants permission
        if permission_policy is not None:
            permission_policy.set_tool_policy(baxx_tool, "deny", persist=True)

        trust = classify_trust_tier(orig.get("security_warnings") or [], allow_network=False, detected_kind=detected_kind)
        manifest = self.load_manifest()
        manifest[baxx_tool] = {
            "tool_name": tool_name,
            "baxx_tool": baxx_tool,
            "version": version,
            "description": description,
            "repo_url": repo_url,
            "detected_kind": detected_kind,
            "install_path": str(dest),
            "command": command,
            "dependencies": orig.get("dependencies") or [],
            "security_warnings": orig.get("security_warnings") or [],
            "plain_warnings": trust["plain_warnings"],
            "trust_tier": trust["trust_tier"],
            "trust_label": trust["trust_label"],
            "trust_summary": trust["trust_summary"],
            "verified_by_user": True,
            "verified_at": round(time.time(), 3),
            "proposed_capabilities": [t.capability for t in cached_specs] or orig.get("proposed_capabilities") or [],
        }
        self.save_manifest(manifest)
        self.audit.log("repo_verified_install", baxx_tool, "awaiting_permission", repo_url, str(dest))

        prov_res = None
        if verified.get("install_deps") and (orig.get("dependencies") or (dest / "requirements.txt").is_file() or (dest / "pyproject.toml").is_file()):
            prov_res = self.provision_isolated_env(baxx_tool, mcp_manager=mcp_manager)

        smoke_res = None
        if verified.get("run_smoke_test") and mcp_manager is not None:
            smoke_res = self.smoke_test_tool(baxx_tool, mcp_manager=mcp_manager)

        return {
            "tool": baxx_tool,
            "state": proposal_info.get("state", "proposed"),
            "permission": "deny",
            "capability_registry_registered": False,
            "manifest": self.load_manifest().get(baxx_tool, manifest[baxx_tool]),
            "provision": prov_res,
            "smoke_test": smoke_res,
        }

    # ------------------------------------------------------------------
    # Step 3: Permission Grant / Revoke / Lifecycle Cycle
    # ------------------------------------------------------------------

    def grant_permission(
        self,
        baxx_tool: str,
        policy: str = "ask",
        integration_manager: Any = None,
        capability_registry: Any = None,
        activation_manager: Any = None,
        mcp_manager: Any = None,
        permission_policy: Any = None,
    ) -> dict[str, Any]:
        """Grant permission ('ask' or 'allow') -> INTEGRATED -> CapabilityRegistry -> Active."""
        if policy not in ("ask", "allow"):
            raise ValueError("Granting permission requires policy 'ask' or 'allow'.")

        manifest = self.load_manifest()
        meta = manifest.get(baxx_tool) or {}
        tool_name = meta.get("tool_name") or (baxx_tool[4:] if baxx_tool.startswith("mcp:") else baxx_tool)

        if mcp_manager is not None and mcp_manager.get_server(tool_name) is not None:
            cfg = mcp_manager.get_server(tool_name)
            cfg.enabled = True
            mcp_manager.add_server(cfg)
            tools = mcp_manager.approve_server(
                tool_name,
                policy=policy,
                integration_manager=integration_manager,
                capability_registry=capability_registry,
                activation_manager=activation_manager,
                permission_policy=permission_policy,
            )
            caps = [t.capability for t in tools]
        else:
            caps = list(meta.get("proposed_capabilities") or [baxx_tool])
            if integration_manager is not None:
                if not integration_manager.is_integrated(baxx_tool):
                    rec = integration_manager.registry.get(baxx_tool)
                    if rec is None:
                        integration_manager.discover(baxx_tool, description=meta.get("description", ""))
                    if integration_manager.registry.get(baxx_tool).state in (
                        IntegrationState.DISCOVERED,
                        IntegrationState.EVIDENCE_FOUND,
                        IntegrationState.PROPOSED,
                    ):
                        integration_manager.proposal(baxx_tool)
                    integration_manager.approve(baxx_tool, capabilities=caps)
                    integration_manager.registry.mark_integrated(baxx_tool)
            if capability_registry is not None:
                for cap in caps:
                    try:
                        capability_registry.register(cap, baxx_tool, baxx_tool, priority=50)
                    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                        logger.debug("Fallback skipped in core/installer/repo_installer.py: %s", exc)
            if activation_manager is not None and not activation_manager.is_active(baxx_tool):
                activation_manager.activate_tool(baxx_tool, caps)
            if permission_policy is not None:
                permission_policy.set_tool_policy(baxx_tool, policy, persist=True)

        self.audit.log("permission_grant", baxx_tool, policy, "user_approved_in_ui")
        return {"tool": baxx_tool, "policy": policy, "state": "integrated", "capabilities": caps}

    def revoke_permission(
        self,
        baxx_tool: str,
        activation_manager: Any = None,
        mcp_manager: Any = None,
        permission_policy: Any = None,
    ) -> dict[str, Any]:
        tool_name = baxx_tool[4:] if baxx_tool.startswith("mcp:") else baxx_tool
        if permission_policy is not None:
            permission_policy.set_tool_policy(baxx_tool, "deny", persist=True)
        if activation_manager is not None:
            try:
                activation_manager.deactivate(baxx_tool)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/installer/repo_installer.py: %s", exc)
        if mcp_manager is not None and mcp_manager.get_server(tool_name) is not None:
            cfg = mcp_manager.get_server(tool_name)
            cfg.enabled = False
            mcp_manager.add_server(cfg)
        self.audit.log("permission_revoke", baxx_tool, "deny", "user_revoked_in_ui")
        return {"tool": baxx_tool, "policy": "deny", "active": False}

    def uninstall_tool(
        self,
        baxx_tool: str,
        activation_manager: Any = None,
        mcp_manager: Any = None,
        permission_policy: Any = None,
        capability_registry: Any = None,
        integration_manager: Any = None,
    ) -> bool:
        self.revoke_permission(
            baxx_tool,
            activation_manager=activation_manager,
            mcp_manager=mcp_manager,
            permission_policy=permission_policy,
        )
        tool_name = baxx_tool[4:] if baxx_tool.startswith("mcp:") else baxx_tool
        if mcp_manager is not None:
            mcp_manager.remove_server(tool_name)
        if capability_registry is not None and hasattr(capability_registry, "remove_tool_bindings"):
            capability_registry.remove_tool_bindings(baxx_tool)
        if integration_manager is not None and hasattr(integration_manager, "registry"):
            reg = integration_manager.registry
            if hasattr(reg, "remove"):
                reg.remove(baxx_tool)
        if permission_policy is not None and hasattr(permission_policy, "remove_tool_policy"):
            permission_policy.remove_tool_policy(baxx_tool, persist=True)
        manifest = self.load_manifest()
        meta = manifest.pop(baxx_tool, None)
        self.save_manifest(manifest)
        target = (self.install_dir / tool_name).resolve()
        if target.parent == self.install_dir.resolve() and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        self.audit.log("repo_uninstall", baxx_tool, "removed")
        return meta is not None or not target.exists()

    def provision_isolated_env(
        self,
        baxx_tool: str,
        mcp_manager: Any = None,
    ) -> dict[str, Any]:
        """Create a per-tool isolated .venv (post-install opt-in) so third-party deps stay isolated."""
        import subprocess
        import venv

        manifest = self.load_manifest()
        meta = manifest.get(baxx_tool)
        if not meta:
            raise KeyError(f"Installed repo tool {baxx_tool!r} not found.")
        tool_dir = Path(meta["install_path"]).resolve()
        tool_dir.relative_to(self.install_dir.resolve())
        kind = meta.get("detected_kind", "python_library")

        if kind in ("python_library", "python_cli", "mcp_python"):
            venv_dir = tool_dir / ".venv"
            created_fresh = not venv_dir.exists()
            try:
                venv.create(venv_dir, with_pip=True)
                vpy = venv_dir / ("Scripts" if sys.platform.startswith("win") else "bin") / ("python.exe" if sys.platform.startswith("win") else "python")
                req_txt = tool_dir / "requirements.txt"
                has_pkg_build = (tool_dir / "pyproject.toml").is_file() or (tool_dir / "setup.py").is_file()
                if has_pkg_build:
                    # Python 3.12+ venvs include pip without setuptools/wheel; install build backend deps first.
                    subprocess.run(
                        [str(vpy), "-m", "pip", "install", "--no-input", "--quiet", "setuptools", "wheel"],
                        check=True,
                        cwd=str(tool_dir),
                    )
                if req_txt.is_file():
                    subprocess.run([str(vpy), "-m", "pip", "install", "--no-input", "-r", str(req_txt)], check=True, cwd=str(tool_dir))
                elif has_pkg_build:
                    subprocess.run([str(vpy), "-m", "pip", "install", "--no-input", "--no-build-isolation", "."], check=True, cwd=str(tool_dir))
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                if created_fresh and venv_dir.exists():
                    shutil.rmtree(venv_dir, ignore_errors=True)
                raise
            if mcp_manager is not None:
                tool_name = meta["tool_name"]
                cfg = mcp_manager.get_server(tool_name)
                if cfg and cfg.command:
                    cfg.command[0] = str(vpy)
                    mcp_manager.add_server(cfg)
                    meta["command"] = list(cfg.command)
                    meta["isolated_venv"] = str(venv_dir)
                    self.save_manifest(manifest)
            self.audit.log("repo_provision_env", baxx_tool, "ok", "isolated_venv")
            return {"tool": baxx_tool, "env_path": str(venv_dir), "python": str(vpy), "ok": True}

        if kind == "mcp_node" and (tool_dir / "package.json").is_file():
            subprocess.run(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund"], check=True, cwd=str(tool_dir))
            self.audit.log("repo_provision_env", baxx_tool, "ok", "npm_ignore_scripts")
            return {"tool": baxx_tool, "env_path": str(tool_dir / "node_modules")}

        return {"tool": baxx_tool, "env_path": str(tool_dir), "note": "no dependency manifest found"}
