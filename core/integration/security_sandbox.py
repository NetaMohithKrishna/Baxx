"""Child environment sanitization, bubblewrap sandboxing, and MCP arg validation."""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


_SAFE_CHILD_ENV_KEYS = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "PYTHONUTF8",
    "PYTHONIOENCODING",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "WINDIR",
    "TMP",
    "TEMP",
    "TMPDIR",
)

_BLOCKED_CHILD_ENV_KEYS = {
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
    "DYLD_INSERT_LIBRARIES",
    "DYLD_LIBRARY_PATH",
    "PYTHONSTARTUP",
    "NODE_OPTIONS",
    "BASH_ENV",
    "ENV",
    "IFS",
}


def build_safe_child_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal subprocess environment stripped of .env/API secrets."""
    env: dict[str, str] = {}
    for k in _SAFE_CHILD_ENV_KEYS:
        if k in os.environ:
            env[k] = os.environ[k]
    if extra_env:
        for k, v in extra_env.items():
            ku = str(k).strip().upper()
            if ku in _BLOCKED_CHILD_ENV_KEYS:
                raise PermissionError(f"Blocked unsafe child environment variable: {k!r}")
            env[str(k)] = str(v)
    return env


@functools.lru_cache(maxsize=1)
def is_bwrap_available() -> bool:
    """Return True if Linux bubblewrap (bwrap) exists and user namespaces work."""
    if not sys.platform.startswith("linux"):
        return False
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return False
    probe_cmd = [bwrap, "--ro-bind", "/usr", "/usr"]
    for src_dir, dst_dir in (("/bin", "/bin"), ("/lib", "/lib"), ("/lib64", "/lib64")):
        if Path(src_dir).exists():
            probe_cmd.extend(["--ro-bind", src_dir, dst_dir])
    probe_cmd.extend(["--tmpfs", "/tmp", "--unshare-pid", "--die-with-parent", "/usr/bin/env"])
    try:
        proc = subprocess.run(probe_cmd, capture_output=True, timeout=3)
        return proc.returncode == 0
    except OSError:
        return False


def build_bwrap_command(
    command: list[str],
    allow_network: bool = False,
    extra_ro_dirs: list[Path] | None = None,
    extra_rw_dirs: list[Path] | None = None,
    cwd: str | None = None,
) -> list[str]:
    """Wrap a child command in a minimal Linux bubblewrap filesystem & PID sandbox."""
    bwrap = shutil.which("bwrap") or "bwrap"
    argv: list[str] = [bwrap]

    for sys_path in (
        "/usr", "/bin", "/lib", "/lib64", "/lib32",
        "/etc/alternatives", "/etc/ld.so.cache", "/etc/ssl",
    ):
        if Path(sys_path).exists():
            argv.extend(["--ro-bind", sys_path, sys_path])

    if allow_network and Path("/etc/resolv.conf").exists():
        argv.extend(["--ro-bind", "/etc/resolv.conf", "/etc/resolv.conf"])

    # Empty tmpfs for /tmp and /home MUST come before binding venv/tool/workspace paths under /home
    argv.extend([
        "--dev", "/dev",
        "--proc", "/proc",
        "--tmpfs", "/tmp",
        "--tmpfs", "/home",
        "--dir", "/home/baxx",
        "--setenv", "HOME", "/home/baxx",
    ])

    for py_root in sorted({Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()}):
        if py_root.exists():
            argv.extend(["--ro-bind", str(py_root), str(py_root)])

    rw_resolved: list[Path] = []
    seen_rw: set[Path] = set()
    for d in extra_rw_dirs or []:
        rd = Path(d).resolve()
        if rd.exists() and rd not in seen_rw and rd != Path("/"):
            seen_rw.add(rd)
            rw_resolved.append(rd)

    seen_ro: set[Path] = set()
    for d in extra_ro_dirs or []:
        rd = Path(d).resolve()
        if rd.exists() and rd not in seen_ro and rd not in seen_rw and rd != Path("/"):
            seen_ro.add(rd)
            argv.extend(["--ro-bind", str(rd), str(rd)])

    for rd in rw_resolved:
        argv.extend(["--bind", str(rd), str(rd)])

    argv.extend([
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--die-with-parent",
        "--new-session",
    ])
    if not allow_network:
        argv.append("--unshare-net")
    if cwd:
        rcwd = Path(cwd).resolve()
        allowed_bases = seen_rw | seen_ro
        if any(rcwd == b or rcwd.is_relative_to(b) for b in allowed_bases):
            argv.extend(["--chdir", str(rcwd)])
        else:
            argv.extend(["--chdir", "/tmp"])
    else:
        argv.extend(["--chdir", "/tmp"])

    argv.append("--")
    argv.extend(command)
    return argv


def wrap_sandbox_command(
    command: list[str],
    *,
    env_var: str = "BAXX_MCP_SANDBOX",
    allow_network: bool = False,
    extra_ro_dirs: list[Path] | None = None,
    extra_rw_dirs: list[Path] | None = None,
    cwd: str | None = None,
    error_cls: type[Exception] = PermissionError,
    available_fn: Any = None,
) -> tuple[list[str], bool]:
    """Optionally wrap command in bwrap according to sandbox env mode (enforce|auto|off)."""
    _sec_mod = sys.modules.get("core.integration.security")
    avail = (
        available_fn
        if available_fn is not None
        else getattr(_sec_mod, "is_bwrap_available", is_bwrap_available)
    )
    mode = os.environ.get(env_var, "auto").strip().lower()
    if mode == "enforce":
        if not avail():
            raise error_cls(f"OS sandbox (bwrap) required by {env_var}=enforce but unavailable")
        return build_bwrap_command(
            command,
            allow_network=allow_network,
            extra_ro_dirs=extra_ro_dirs,
            extra_rw_dirs=extra_rw_dirs,
            cwd=cwd,
        ), True
    if mode == "auto" and avail():
        return build_bwrap_command(
            command,
            allow_network=allow_network,
            extra_ro_dirs=extra_ro_dirs,
            extra_rw_dirs=extra_rw_dirs,
            cwd=cwd,
        ), True
    return list(command), False


def extra_ro_dirs_for_binary(binary: str | Path) -> list[Path]:
    """Return non-system parent root dir for a resolved executable (e.g. a custom venv)."""
    if not binary:
        return []
    resolved = shutil.which(str(binary)) or str(binary)
    try:
        p = Path(resolved).resolve()
    except OSError:
        return []
    if str(p).startswith(("/usr/", "/bin/", "/lib/", "/lib64/")):
        return []
    root = p.parent.parent if p.parent.name in ("bin", "Scripts") else p.parent
    return [root] if root.is_dir() and root != Path("/") else []


def validate_mcp_arguments(
    server_name: str,
    tool_name: str,
    arguments: dict[str, Any] | None,
) -> tuple[bool, str]:
    """Inspect MCP tool arguments for SSRF URLs, sensitive file paths, and shell injections."""
    if not arguments:
        return True, "ok"

    url_hints = ("url", "uri", "href", "link", "target", "endpoint", "website")
    path_hints = ("path", "file", "dir", "folder", "cwd", "root")

    def _walk(obj: Any, key_hint: str = "") -> tuple[bool, str]:
        if isinstance(obj, dict):
            for k, v in obj.items():
                ok, reason = _walk(v, str(k).lower())
                if not ok:
                    return False, reason
            return True, "ok"
        if isinstance(obj, list):
            for item in obj:
                ok, reason = _walk(item, key_hint)
                if not ok:
                    return False, reason
            return True, "ok"
        if isinstance(obj, str):
            s = obj.strip()
            if "\x00" in s:
                return False, "null byte in argument"
            if any(h in key_hint for h in url_hints) or re.match(r"^(?:https?|file|ftp|gopher|javascript|data):", s, re.I):
                from core.integration.security import validate_public_url
                try:
                    validate_public_url(s)
                except PermissionError as exc:
                    return False, str(exc)
            if any(h in key_hint for h in path_hints) or re.match(r"^(?:/etc/|/proc/|/sys/|/dev/|/root/|~/\.ssh|~/\.env)", s):
                from core.integration.security import validate_safe_read_path
                try:
                    validate_safe_read_path(s)
                except PermissionError as exc:
                    return False, str(exc)
            from core.integration.security import _DANGEROUS_CMD_PATTERNS
            for pat in _DANGEROUS_CMD_PATTERNS:
                if pat.search(s):
                    return False, f"blocked dangerous command/path pattern in argument {key_hint or 'value'}"
        return True, "ok"

    return _walk(arguments)


