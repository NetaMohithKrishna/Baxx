"""Security policy enforcement, SSRF/path/secret guards, and audit logging."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import functools
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from core.config import BASE_DIR

VALID_POLICIES = ("allow", "ask", "deny")
DEFAULT_AUDIT_PATH = BASE_DIR / "data" / "audit.jsonl"

_SENSITIVE_DIR_PARTS = {
    ".ssh", ".gnupg", ".aws", ".kube", ".docker", ".pki",
    ".password-store", ".mozilla", ".config/chromium", ".config/google-chrome",
}

_SENSITIVE_SYSTEM_PREFIXES = (
    "/etc", "/proc", "/sys", "/dev", "/root", "/boot", "/var/log",
)

_SENSITIVE_FILENAMES = {
    ".env", "shadow", "passwd", "sudoers", "id_rsa", "id_ed25519",
    "id_ecdsa", "id_dsa", "authorized_keys", "known_hosts",
    "memory.json", "permissions.json", "audit.jsonl", "servers.json",
    "registry.json", "capabilities.json", "records.json", "installed_manifest.json",
    ".netrc", ".npmrc", ".pypirc", ".git-credentials", ".pgpass", ".my.cnf",
    ".bash_history", ".zsh_history", ".bashrc", ".zshrc", ".profile",
    "secrets.vault.enc", "web_apis.json", "browser_state.json", "cookies",
}

_SENSITIVE_EXTS = (".pem", ".key", ".p12", ".pfx", ".kdbx", ".jks", ".keystore", ".vault.enc")

_SECRET_PATTERNS = (
    (re.compile(r"\x00"), "null byte detected"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key material"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"), "Google API key"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"), "Slack token"),
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"), "HuggingFace token"),
    (re.compile(r"\b(?:sk|gsk|ghp|gho|glpat)[_-]?[A-Za-z0-9]{16,}\b"), "API token"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{16,}\b", re.IGNORECASE), "Bearer token"),
    (
        re.compile(
            r"\b(?:my\s+)?(?:password|passcode|passphrase|pin|api[_\s]?key|secret[_\s]?key|access[_\s]?token)\s+(?:is|=|:)\s+\S+",
            re.IGNORECASE,
        ),
        "credential/secret value",
    ),
)

_DANGEROUS_CMD_PATTERNS = (
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f[a-z]*\s+(?:/|\*|~)", re.IGNORECASE),
    re.compile(r"\bmkfs\.[a-z0-9]+\b", re.IGNORECASE),
    re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;"),
    re.compile(r"\b(?:curl|wget)\b[^|\n]+\|\s*(?:ba)?sh\b", re.IGNORECASE),
    re.compile(r"\bpowershell(?:\.exe)?\b[^\n]*-(?:enc|encodedcommand)\b", re.IGNORECASE),
    re.compile(r"(?:/dev/tcp/|\bnc\b[^\n]*\s-e\s)", re.IGNORECASE),
    re.compile(r"(?:/etc/shadow|/etc/sudoers|~/\.ssh|/\.ssh/id_)", re.IGNORECASE),
)


_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return _is_forbidden_ip(ip_obj.ipv4_mapped)
        if ip_obj in _NAT64_WELL_KNOWN or ip_obj in _NAT64_LOCAL:
            return True
        if ip_obj.sixtofour is not None and _is_forbidden_ip(ip_obj.sixtofour):
            return True
        if ip_obj.teredo is not None:
            return True
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET:
        return True
    return bool(
        (not ip_obj.is_global)
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_url(url: str) -> str:
    """Validate that a URL uses http(s) and does not target local/private networks (SSRF)."""
    raw = (url or "").strip()
    if not raw or "\x00" in raw:
        raise PermissionError("Invalid or empty URL.")

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise PermissionError(f"Blocked URL scheme {scheme!r}: only http/https allowed.")

    if parsed.username or parsed.password:
        raise PermissionError("Blocked URL with embedded credentials.")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise PermissionError("URL is missing a hostname.")

    if host in ("localhost", "ip6-localhost", "ip6-loopback") or host.endswith(
        (".local", ".internal", ".localhost", ".lan", ".home")
    ):
        raise PermissionError(f"Blocked internal/local hostname: {host!r}")

    # Reject integer/hex obfuscated IP literals (e.g. 2130706433 or 0x7f000001)
    if re.fullmatch(r"(?:0x[0-9a-f]+|\d+)", host, re.IGNORECASE):
        raise PermissionError(f"Blocked obfuscated numeric host: {host!r}")

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(host)
        if _is_forbidden_ip(ip_obj):
            raise PermissionError(f"Blocked private/loopback IP address: {host}")
        return raw
    except ValueError:
        pass

    # DNS resolution check (prevents DNS rebinding / localhost aliases)
    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        # Offline / sandboxed DNS: domain passed syntactic/host checks above
        return raw

    for _, _, _, _, sockaddr in infos:
        ip_str = sockaddr[0].split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if _is_forbidden_ip(ip_obj):
            raise PermissionError(
                f"Blocked SSRF target: {host!r} resolved to forbidden IP {ip_str}"
            )

    return raw


def safe_stream_download(
    url: str,
    dest_path: str | Path,
    *,
    max_bytes: int = 50 * 1024 * 1024,
    timeout: float = 30.0,
    allowed_hosts: tuple[str, ...] | None = None,
    headers: dict[str, str] | None = None,
    progress_cb: Any = None,
) -> Path:
    """Download a public HTTP(S) resource with SSRF validation on initial URL & every redirect."""
    clean_url = validate_public_url(url)
    if allowed_hosts:
        h0 = (urlparse(clean_url).hostname or "").lower()
        if not any(h0 == ah or h0.endswith("." + ah) for ah in allowed_hosts):
            raise PermissionError(f"Blocked download host {h0!r}: allowed hosts {allowed_hosts}")

    class _SSRFCheckedRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            validate_public_url(newurl)
            return super().redirect_request(req, fp, code, msg, hdrs, newurl)

    opener = urllib.request.build_opener(_SSRFCheckedRedirect)
    req_hdrs = {"User-Agent": "Baxx-SafeDownloader/4.0"}
    if headers:
        req_hdrs.update(headers)
    req = urllib.request.Request(clean_url, headers=req_hdrs)

    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    downloaded = 0
    try:
        with opener.open(req, timeout=timeout) as resp:
            cl_raw = resp.headers.get("Content-Length")
            total = int(cl_raw) if cl_raw and cl_raw.isdigit() else 0
            if total and total > max_bytes:
                raise PermissionError(f"Download size ({total} bytes) exceeds limit ({max_bytes} bytes).")
            with tmp.open("wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        raise PermissionError(f"Download exceeded {max_bytes} byte safety limit.")
                    out.write(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total)
        tmp.replace(dest)
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        tmp.unlink(missing_ok=True)
        raise
    return dest


def validate_safe_read_path(
    path: str | Path,
    allowed_roots: list[Path] | None = None,
) -> Path:
    """Validate a filesystem path is safe to read/index and not a sensitive secret/system file."""
    raw = str(path or "").strip()
    if not raw or "\x00" in raw:
        raise PermissionError("Blocked invalid or null-byte file path.")

    p = Path(raw).expanduser().resolve()
    p_str = str(p)
    parts_lower = {part.lower() for part in p.parts}
    name_lower = p.name.lower()

    for sys_prefix in _SENSITIVE_SYSTEM_PREFIXES:
        if p_str == sys_prefix or p_str.startswith(sys_prefix + "/"):
            raise PermissionError(f"Blocked access to protected system path: {p}")

    for sdir in _SENSITIVE_DIR_PARTS:
        if "/" in sdir:
            if sdir in p_str.lower():
                raise PermissionError(f"Blocked access to protected directory: {p}")
        elif sdir in parts_lower:
            raise PermissionError(f"Blocked access to protected directory: {p}")

    if (
        name_lower in _SENSITIVE_FILENAMES
        or name_lower.startswith(".env.")
        or name_lower.startswith(("credentials", "secrets", "id_rsa", "id_ed25519"))
        or name_lower.endswith(_SENSITIVE_EXTS)
    ):
        raise PermissionError(f"Blocked access to sensitive credential/config file: {p.name}")

    if allowed_roots:
        resolved_roots = [Path(r).expanduser().resolve() for r in allowed_roots]
        inside = False
        for root in resolved_roots:
            try:
                p.relative_to(root)
                inside = True
                break
            except ValueError:
                continue
        if not inside:
            raise PermissionError(f"Access denied: {p} is outside allowed workspace roots.")

    return p


def contains_secret_or_unsafe(text: str) -> tuple[bool, str]:
    """Return (True, reason) if text contains secrets, private keys, or null bytes."""
    val = str(text or "")
    for pat, reason in _SECRET_PATTERNS:
        if pat.search(val):
            return True, reason
    return False, ""


def _redact_vault_cli_secrets(text: str) -> str:
    """Mask inline passphrases/tokens/passwords inside `/vault ...` command strings."""
    import shlex as _shlex

    out = text
    if "/vault" not in out.lower():
        return out
    lines = out.splitlines(keepends=True)
    masked_lines: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if not stripped.lower().startswith("/vault"):
            masked_lines.append(line)
            continue
        suffix = "\n" if line.endswith("\n") else ""
        try:
            toks = _shlex.split(stripped)
        except ValueError:
            # Unterminated quote: mask everything after action if it's a secret subcommand.
            parts = stripped.split(maxsplit=2)
            if len(parts) >= 3 and parts[1].lower() in (
                "init", "unlock", "set", "add", "add-secret", "add-api", "add-login"
            ):
                masked_lines.append(f"{parts[0]} {parts[1]} [REDACTED]{suffix}")
            else:
                masked_lines.append(line)
            continue
        if len(toks) >= 2:
            act = toks[1].lower()
            if act in ("init", "unlock") and len(toks) >= 3:
                toks[2] = "[REDACTED]"
                masked_lines.append(" ".join(toks[:3]) + suffix)
                continue
            if act in ("add-secret", "set", "add") and len(toks) >= 4:
                toks[3] = "[REDACTED]"
                masked_lines.append(" ".join(toks[:4]) + suffix)
                continue
            if act == "add-api" and len(toks) >= 5:
                toks[4] = "[REDACTED]"
                masked_lines.append(" ".join(toks[:5]) + suffix)
                continue
            if act == "add-login" and len(toks) >= 6:
                toks[5] = "[REDACTED]"
                masked_lines.append(" ".join(toks[:6]) + suffix)
                continue
        masked_lines.append(line)
    return "".join(masked_lines)


def redact_secrets(text: str) -> str:
    """Redact potential secrets before writing audit logs or returning errors."""
    out = str(text or "")
    out = re.sub(r"\x00", "", out)
    out = _redact_vault_cli_secrets(out)
    out = re.sub(r"\b(?:sk|gsk|ghp|gho|glpat)[_-]?[A-Za-z0-9\-_]{10,}\b", "[REDACTED_TOKEN]", out)
    out = re.sub(r"\b(?:AIza[0-9A-Za-z\-_]{35}|AKIA[0-9A-Z]{16}|hf_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b", "[REDACTED_TOKEN]", out)
    out = re.sub(r"\bBearer\s+[A-Za-z0-9._\-]{16,}\b", "Bearer [REDACTED]", out, flags=re.IGNORECASE)
    return out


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
    avail = available_fn if available_fn is not None else is_bwrap_available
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
                try:
                    validate_public_url(s)
                except PermissionError as exc:
                    return False, str(exc)
            if any(h in key_hint for h in path_hints) or re.match(r"^(?:/etc/|/proc/|/sys/|/dev/|/root/|~/\.ssh|~/\.env)", s):
                try:
                    validate_safe_read_path(s)
                except PermissionError as exc:
                    return False, str(exc)
            for pat in _DANGEROUS_CMD_PATTERNS:
                if pat.search(s):
                    return False, f"blocked dangerous command/path pattern in argument {key_hint or 'value'}"
        return True, "ok"

    return _walk(arguments)


class SecurityAuditLogger:
    """Append-only JSONL audit logger with automatic size-capped tail rotation."""

    MAX_BYTES = 1_000_000
    KEEP_LINES = 500

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_AUDIT_PATH

    def _rotate_if_needed(self) -> None:
        try:
            if self.path.exists() and self.path.stat().st_size > self.MAX_BYTES:
                lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
                tail = lines[-self.KEEP_LINES :]
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text("\n".join(tail) + ("\n" if tail else ""), encoding="utf-8")
                os.chmod(tmp, 0o600)
                tmp.replace(self.path)
        except OSError:
            pass

    def log(
        self,
        event: str,
        tool: str,
        decision: str,
        reason: str = "",
        detail: str = "",
    ) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._rotate_if_needed()
            entry = {
                "ts": round(time.time(), 3),
                "event": event,
                "tool": tool,
                "decision": decision,
                "reason": redact_secrets(reason)[:240],
                "detail": redact_secrets(detail)[:240],
            }
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        except OSError:
            pass


class PermissionPolicy:
    """Enforces allow / ask / deny policies loaded from permissions.json."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            from core.config import PERMISSIONS_FILE
            self.path = Path(PERMISSIONS_FILE)
        else:
            self.path = Path(path)
        self.default_policy: str = "deny"
        self.tools: dict[str, str] = {}
        self.capabilities: dict[str, str] = {}
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.default_policy = "deny"
            self.tools = {}
            self.capabilities = {}
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.default_policy = "deny"
            return

        dp = str(data.get("default_policy", "deny")).strip().lower()
        self.default_policy = dp if dp in VALID_POLICIES else "deny"
        self.tools = {
            str(k): str(v).strip().lower()
            for k, v in (data.get("tools") or {}).items()
            if str(v).strip().lower() in VALID_POLICIES
        }
        self.capabilities = {
            str(k): str(v).strip().lower()
            for k, v in (data.get("capabilities") or {}).items()
            if str(v).strip().lower() in VALID_POLICIES
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "default_policy": self.default_policy,
            "tools": dict(sorted(self.tools.items())),
            "capabilities": dict(sorted(self.capabilities.items())),
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    def resolve(self, tool: str, capability: str | None = None) -> str:
        """Resolve effective policy ('allow' | 'ask' | 'deny') for tool/capability."""
        if capability and capability in self.capabilities:
            return self.capabilities[capability]
        if tool in self.tools:
            return self.tools[tool]
        # Wildcard prefix match (e.g., "mcp:demo:*" or "mcp:*")
        parts = tool.split(":")
        for idx in range(len(parts) - 1, 0, -1):
            wildcard = ":".join(parts[:idx]) + ":*"
            if wildcard in self.tools:
                return self.tools[wildcard]
        if "*" in self.tools:
            return self.tools["*"]
        return self.default_policy

    def set_tool_policy(self, tool: str, policy: str, persist: bool = True) -> None:
        pol = policy.strip().lower()
        if pol not in VALID_POLICIES:
            raise ValueError(f"Invalid policy {policy!r}; expected allow|ask|deny")
        self.tools[tool] = pol
        if persist:
            self.save()

    def remove_tool_policy(self, tool: str, persist: bool = True) -> bool:
        existed = tool in self.tools
        self.tools.pop(tool, None)
        for cap in [k for k in self.capabilities if k.startswith(f"{tool}:")]:
            self.capabilities.pop(cap, None)
        if persist:
            self.save()
        return existed

    @staticmethod
    def confirm_interactive(tool: str, capability: str | None = None, detail: str = "") -> bool:
        """Prompt user [y/N] in interactive TTY; fail-closed False otherwise."""
        if not sys.stdin.isatty():
            return False
        target = capability or tool
        clean_detail = " ".join(detail.split()) if detail else ""
        try:
            # Discard buffered leftover bytes (e.g. unconsumed paste/keystrokes) before prompting
            # so confirmation only reads an explicit user decision typed for this prompt.
            try:
                import termios

                fd = sys.stdin.fileno()
                termios.tcflush(fd, termios.TCIFLUSH)
                sys.stdout.write("\n")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/integration/security.py: %s", exc)
            sys.stdout.flush()
            from core.cli_theme import render_approval_prompt; ans = input(f"{render_approval_prompt(tool, target, clean_detail or 'policy:ask')}\n> ").strip().lower()
            return ans in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            return False
