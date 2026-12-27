from __future__ import annotations

import ast
import json
import logging
import re
import secrets
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from core.integration.security import validate_public_url

from .archive_scan import (
    GITHUB_ARCHIVE_HOSTS,
    MAX_DOWNLOAD_BYTES,
    RepoProposal,
    _extract_setup_py_metadata,
    _sanitize_tool_name,
    _scan_js_text,
    _scan_python_ast,
    _zero_arg_init_ok,
    classify_trust_tier,
    normalize_github_archive_urls,
    safe_extract_archive,
    translate_warning,
)

logger = logging.getLogger(__name__)


class _InspectorMixin:
    def inspect_archive(
        self,
        archive_path: str | Path,
        repo_url: str = "",
        archive_filename: str | None = None,
    ) -> RepoProposal:
        clean_url = (repo_url or "").strip()
        if clean_url:
            clean_url = validate_public_url(clean_url)

        staging_id = secrets.token_urlsafe(10)
        stage_path = self.staging_dir / staging_id
        safe_extract_archive(archive_path, stage_path)

        try:
            proposal = self._analyze_directory(
                stage_path,
                staging_id=staging_id,
                repo_url=clean_url,
                fallback_name=archive_filename or Path(archive_path).name,
            )
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            shutil.rmtree(stage_path, ignore_errors=True)
            raise

        # Store draft proposal metadata in staging
        prop_file = stage_path / ".baxx_proposal.json"
        prop_file.write_text(
            json.dumps(proposal.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        try:
            prop_file.chmod(0o600)
        except OSError:
            pass
        self.audit.log("repo_inspect", proposal.baxx_tool, "staged", proposal.repo_url)
        return proposal

    def inspect_github_repo(self, repo_url: str, timeout: float = 25.0) -> RepoProposal:
        """Download a public GitHub repo archive safely (SSRF-checked) and stage-inspect it."""
        clean_repo, candidates = normalize_github_archive_urls(repo_url)
        with tempfile.TemporaryDirectory(prefix="baxx-gh-") as tmp:
            tmp_dir = Path(tmp)
            last_err: Exception | None = None
            for url in candidates:
                suffix = ".tar.gz" if url.lower().endswith(".tar.gz") else (".tgz" if url.lower().endswith(".tgz") else ".zip")
                dest = tmp_dir / f"repo{suffix}"
                try:
                    __import__("core.installer.repo_installer", fromlist=["safe_stream_download"]).safe_stream_download(
                        url,
                        dest,
                        max_bytes=MAX_DOWNLOAD_BYTES,
                        timeout=timeout,
                        allowed_hosts=GITHUB_ARCHIVE_HOSTS,
                    )
                    return self.inspect_archive(
                        dest,
                        repo_url=clean_repo,
                        archive_filename=f"{clean_repo.rstrip('/').split('/')[-1]}{suffix}",
                    )
                except PermissionError:
                    raise
                except Exception as exc:
                    last_err = exc
                    continue
            raise ValueError(f"Could not fetch archive from {clean_repo}: {last_err}")

    def _analyze_directory(
        self,
        root: Path,
        staging_id: str,
        repo_url: str,
        fallback_name: str,
    ) -> RepoProposal:
        # Derive initial name from repo_url or archive filename
        raw_name = ""
        if repo_url:
            tail = repo_url.rstrip("/").split("/")[-1]
            raw_name = tail[:-4] if tail.endswith(".git") else tail
        if not raw_name:
            raw_name = re.sub(r"\.(?:zip|tar\.gz|tgz)$", "", fallback_name, flags=re.I)

        version = "0.1.0"
        description = ""
        deps: list[str] = []
        detected_kind = "python_library"
        entrypoint = ""
        command: list[str] = []

        # 1. pyproject.toml
        cli_specs: list[str] = []
        pyproject = root / "pyproject.toml"
        if pyproject.is_file():
            try:
                pdata = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="replace"))
                proj = pdata.get("project") or {}
                if proj.get("name"):
                    raw_name = str(proj["name"])
                if proj.get("version"):
                    version = str(proj["version"])
                if proj.get("description"):
                    description = str(proj["description"])
                for d in proj.get("dependencies") or []:
                    deps.append(str(d))
                for cname, target in (proj.get("scripts") or {}).items():
                    cli_specs.append(f"{cname}={target}")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/installer/repo_installer.py: %s", exc)

        # 1b. setup.py (static AST only, zero execution)
        setup_meta = _extract_setup_py_metadata(root / "setup.py")
        if setup_meta.get("name") and not pyproject.is_file():
            raw_name = str(setup_meta["name"])
        if setup_meta.get("version") and version == "0.1.0":
            version = str(setup_meta["version"])
        if setup_meta.get("description") and not description:
            description = str(setup_meta["description"])
        for d in setup_meta.get("dependencies") or []:
            if d not in deps:
                deps.append(d)
        for spec in setup_meta.get("console_scripts") or []:
            if spec not in cli_specs:
                cli_specs.append(spec)

        # 2. package.json
        pkg_json = root / "package.json"
        if pkg_json.is_file():
            try:
                ndata = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
                if ndata.get("name"):
                    raw_name = str(ndata["name"]).split("/")[-1]
                if ndata.get("version"):
                    version = str(ndata["version"])
                if ndata.get("description") and not description:
                    description = str(ndata["description"])
                nd_deps = list((ndata.get("dependencies") or {}).keys())
                deps.extend(nd_deps)
                if "@modelcontextprotocol/sdk" in nd_deps or "mcp" in raw_name.lower():
                    detected_kind = "mcp_node"
                    main_js = ndata.get("main") or "index.js"
                    entrypoint = str(main_js)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/installer/repo_installer.py: %s", exc)

        # 3. requirements.txt
        req_txt = root / "requirements.txt"
        if req_txt.is_file():
            for line in req_txt.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if s and not s.startswith("#") and s not in deps:
                    deps.append(s)

        # 4. README fallback for description
        if not description:
            for rname in ("README.md", "README.rst", "README.txt", "readme.md"):
                rp = root / rname
                if rp.is_file():
                    for line in rp.read_text(encoding="utf-8", errors="replace").splitlines():
                        s = line.strip()
                        if (
                            s
                            and not s.startswith(("#", "!", "[", "<", "=", "-", "_", "*", "`", "~", "|", ">"))
                            and re.search(r"[A-Za-z0-9]{3,}", s)
                        ):
                            description = s[:200]
                            break
                    if description:
                        break

        # 5. Static AST / text scan (Python + JS/TS)
        all_files = [p for p in root.rglob("*") if p.is_file()]
        py_files = sorted([p for p in all_files if p.suffix == ".py"])[:80]
        js_files = sorted([p for p in all_files if p.suffix in (".js", ".mjs", ".cjs", ".ts") and "node_modules" not in p.parts])[:80]
        warnings: list[str] = []
        exported_funcs: list[dict[str, Any]] = []
        mcp_py_candidate = ""

        for pf in py_files:
            scan = _scan_python_ast(pf, root)
            warnings.extend(scan["warnings"])
            if scan["is_mcp"] and not mcp_py_candidate:
                mcp_py_candidate = scan["rel"]
            exported_funcs.extend(scan["functions"])
        for jf in js_files:
            warnings.extend(_scan_js_text(jf, root))

        # Add parsed console_scripts CLI entrypoints
        cli_entries: list[dict[str, Any]] = []
        for spec in cli_specs:
            if "=" not in spec:
                continue
            cmd_name, target_spec = [x.strip() for x in spec.split("=", 1)]
            if ":" not in target_spec:
                continue
            mod_name, func_name = [x.strip() for x in target_spec.split(":", 1)]
            if cmd_name and mod_name and func_name:
                cli_entries.append({
                    "kind": "cli",
                    "module": mod_name,
                    "target": func_name,
                    "name": f"cli_{_sanitize_tool_name(cmd_name)}",
                    "args": ["args"],
                    "doc": f"Run '{cmd_name}' CLI entrypoint with arguments string.",
                })

        # Prefer standalone functions first, then class methods, then CLI entrypoints.
        # If console_scripts exist, treat zero-arg CLI target functions (like main())
        # as CLI entrypoints rather than standalone library APIs.
        cli_targets = {(c["module"], c["target"]) for c in cli_entries}
        fn_only = [
            f for f in exported_funcs
            if f.get("kind", "function") == "function"
            and not (
                cli_entries
                and (f.get("module"), f.get("name")) in cli_targets
                and not (f.get("args") or [])
            )
        ]
        meth_only = [f for f in exported_funcs if f.get("kind") == "method"]
        if cli_entries and not fn_only and not meth_only:
            combined_exports = cli_entries
        else:
            combined_exports = (fn_only or meth_only) + ([m for m in meth_only if fn_only] if len(fn_only) < 6 else []) + cli_entries

        # Deduplicate by normalized name and strip private/dunder kwargs (e.g. __detailed_return).
        deduped_exports: list[dict[str, Any]] = []
        seen_export_names: set[str] = set()
        for fn in combined_exports:
            norm_n = str(fn.get("name") or "").strip().lower()
            if not norm_n or norm_n in seen_export_names:
                continue
            seen_export_names.add(norm_n)
            clean_args = [a for a in (fn.get("args") or []) if not str(a).startswith("_")]
            cleaned_fn = dict(fn)
            cleaned_fn["args"] = clean_args
            deduped_exports.append(cleaned_fn)
        combined_exports = deduped_exports

        tool_name = _sanitize_tool_name(raw_name)
        baxx_tool = f"mcp:{tool_name}"

        if mcp_py_candidate:
            detected_kind = "mcp_python"
            entrypoint = mcp_py_candidate
            command = [sys.executable, str(self.install_dir / tool_name / entrypoint)]
        elif detected_kind == "mcp_node":
            command = ["node", str(self.install_dir / tool_name / (entrypoint or "index.js"))]
        elif not fn_only and not meth_only and cli_entries:
            detected_kind = "python_cli"
            entrypoint = "_baxx_mcp_server.py"
            command = [sys.executable, str(self.install_dir / tool_name / entrypoint)]
        else:
            detected_kind = "python_library"
            entrypoint = "_baxx_mcp_server.py"
            command = [sys.executable, str(self.install_dir / tool_name / entrypoint)]

        if not description:
            description = f"Tool installed from {repo_url or fallback_name}"

        # Proposed capabilities
        caps: list[str] = []
        if detected_kind in ("python_library", "python_cli") and combined_exports:
            for fn in combined_exports[:12]:
                caps.append(f"mcp:{tool_name}:{fn['name']}")
        elif detected_kind in ("mcp_python", "mcp_node"):
            caps.append(f"mcp:{tool_name}:discover_on_connect")

        uniq_warnings = sorted(set(warnings))[:15]
        trust = classify_trust_tier(uniq_warnings, allow_network=False, detected_kind=detected_kind)

        return RepoProposal(
            staging_id=staging_id,
            tool_name=tool_name,
            baxx_tool=baxx_tool,
            version=version,
            description=description,
            repo_url=repo_url,
            detected_kind=detected_kind,
            entrypoint=entrypoint,
            command=command,
            proposed_capabilities=caps,
            exported_functions=combined_exports[:12],
            dependencies=deps[:20],
            security_warnings=uniq_warnings,
            plain_warnings=trust["plain_warnings"],
            trust_tier=trust["trust_tier"],
            trust_label=trust["trust_label"],
            trust_summary=trust["trust_summary"],
            files_count=len(all_files),
        )

    def discard_staging(self, staging_id: str) -> bool:
        clean_id = re.sub(r"[^A-Za-z0-9_-]", "", staging_id or "")
        if not clean_id:
            return False
        stage_path = (self.staging_dir / clean_id).resolve()
        if stage_path.parent != self.staging_dir.resolve() or not stage_path.exists():
            return False
        shutil.rmtree(stage_path, ignore_errors=True)
        return True
