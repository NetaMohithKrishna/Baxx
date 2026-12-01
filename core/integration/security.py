"""Security policy enforcement, SSRF/path/secret guards, and audit logging."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import sys
import time
from pathlib import Path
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
    "registry.json", ".netrc", ".npmrc", ".pypirc",
}

_SENSITIVE_EXTS = (".pem", ".key", ".p12", ".pfx", ".kdbx", ".jks", ".keystore")

_SECRET_PATTERNS = (
    (re.compile(r"\x00"), "null byte detected"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key material"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key"),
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
    re.compile(r"(?:/etc/shadow|/etc/sudoers|~/\.ssh|/\.ssh/id_)", re.IGNORECASE),
)


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_private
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


def redact_secrets(text: str) -> str:
    """Redact potential secrets before writing audit logs."""
    out = str(text or "")
    out = re.sub(r"\x00", "", out)
    out = re.sub(r"\b(?:sk|gsk|ghp|gho|glpat)[_-]?[A-Za-z0-9]{16,}\b", "[REDACTED_TOKEN]", out)
    out = re.sub(r"\bBearer\s+[A-Za-z0-9._\-]{16,}\b", "Bearer [REDACTED]", out, flags=re.IGNORECASE)
    return out


def validate_mcp_arguments(
    server_name: str,
    tool_name: str,
    arguments: dict[str, Any] | None,
) -> tuple[bool, str]:
    """Inspect MCP tool arguments for SSRF URLs, sensitive file paths, and shell injections."""
    if not arguments:
        return True, "ok"

    url_keys = {"url", "uri", "href", "link", "target", "endpoint", "website"}
    path_keys = {"path", "file", "filepath", "filename", "dir", "directory", "folder", "cwd"}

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
            if key_hint in url_keys or re.match(r"^(?:https?|file|ftp|gopher|javascript|data):", s, re.I):
                try:
                    validate_public_url(s)
                except PermissionError as exc:
                    return False, str(exc)
            if key_hint in path_keys:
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
    """Append-only JSONL audit logger for security decisions."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_AUDIT_PATH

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

    @staticmethod
    def confirm_interactive(tool: str, capability: str | None = None, detail: str = "") -> bool:
        """Prompt user [y/N] in interactive TTY; fail-closed False otherwise."""
        if not sys.stdin.isatty():
            return False
        target = capability or tool
        extra = f" ({detail})" if detail else ""
        try:
            ans = input(f"[SECURITY] Allow {target}{extra}? [y/N]: ").strip().lower()
            return ans in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            return False
