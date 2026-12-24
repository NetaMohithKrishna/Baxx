"""Authenticated encrypted secret vault with safe Obsidian index sync.

Security properties:
  - Encrypted at rest with AES-256-GCM (random 16-byte salt + 12-byte nonce)
    using a key derived from the user's master passphrase via hashlib.scrypt.
  - Strictly per-account (`secrets.vault.enc`, mode 0600, atomic replacement).
  - Holds API keys, service logins, sensitive tokens, and encrypted browser
    profile storage_state (cookies/localStorage) in RAM ONLY while unlocked,
    auto-locking after an idle TTL or explicit lock()/shutdown().
  - NEVER writes raw secrets, passwords, API keys, or cookies into Obsidian
    Markdown files. `sync_obsidian_index()` writes only redacted metadata
    (`vault://<name>`, service label, username, pinned hosts) to
    `Credentials/Index.md`.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core.config import BASE_DIR
from core.integration.security import redact_secrets

DEFAULT_VAULT_SECRETS_PATH = BASE_DIR / "data" / "secrets.vault.enc"
_AAD = b"baxx-secret-vault-v1"
_VALID_KINDS = ("api_key", "login", "secret", "browser_state")
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,63}$")


class VaultError(RuntimeError):
    """Raised on vault state, authentication, or validation errors."""


class VaultLockedError(VaultError):
    """Raised when an operation requires an unlocked SecretVault."""


class VaultAuthError(VaultError):
    """Raised when master passphrase authentication fails."""


def _normalize_name(name: str) -> str:
    clean = re.sub(r"[^a-z0-9._:-]+", "_", (name or "").strip().lower()).strip("_.")
    if not clean or not _NAME_RE.match(clean):
        raise ValueError(f"Invalid vault entry name {name!r}; use lowercase letters, digits, '.', '_', ':', '-'.")
    return clean


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    if not passphrase:
        raise ValueError("Passphrase cannot be empty.")
    return hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


class SecretVault:
    """Per-account AES-256-GCM secret store with safe Obsidian reference sync."""

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        obsidian_dir: str | Path | None = None,
        default_ttl: float = 900.0,
    ) -> None:
        env_path = os.environ.get("BAXX_SECRET_VAULT_FILE", "").strip()
        self.path = Path(path) if path else (Path(env_path) if env_path else DEFAULT_VAULT_SECRETS_PATH)
        self.obsidian_dir = Path(obsidian_dir) if obsidian_dir else None
        self.default_ttl = max(30.0, float(default_ttl))
        self._lock = threading.RLock()
        self._key: bytearray | None = None
        self._salt: bytes | None = None
        self._entries: dict[str, dict[str, Any]] | None = None
        self._expires_at: float = 0.0
        self._failed_attempts: int = 0
        self._locked_until: float = 0.0

    # ------------------------------------------------------------------
    # State & authentication
    # ------------------------------------------------------------------

    def is_initialized(self) -> bool:
        return self.path.is_file() and self.path.stat().st_size > 0

    def _check_expiry_locked(self) -> None:
        if self._key is not None and self._expires_at > 0 and time.monotonic() >= self._expires_at:
            self.lock()

    def is_unlocked(self) -> bool:
        with self._lock:
            self._check_expiry_locked()
            return self._key is not None and self._entries is not None

    def status(self) -> dict[str, Any]:
        with self._lock:
            initialized = self.is_initialized()
            unlocked = self.is_unlocked()
            rem = max(0.0, self._expires_at - time.monotonic()) if unlocked else 0.0
            meta_count = len(self._entries or {}) if unlocked else self._peek_public_count()
            return {
                "initialized": initialized,
                "unlocked": unlocked,
                "path": str(self.path),
                "ttl_remaining_s": round(rem, 1),
                "entries_count": meta_count,
                "failed_attempts": self._failed_attempts,
            }

    def _peek_public_count(self) -> int:
        if not self.is_initialized():
            return 0
        try:
            env = json.loads(self.path.read_text(encoding="utf-8"))
            return int(env.get("entry_count") or 0)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            return 0

    def _touch_locked(self) -> None:
        if self._key is not None:
            self._expires_at = time.monotonic() + self.default_ttl

    def _persist_locked(self) -> None:
        if self._key is None or self._salt is None or self._entries is None:
            raise VaultLockedError("SecretVault is locked.")
        plaintext = json.dumps(
            {"version": 1, "entries": self._entries},
            ensure_ascii=False,
        ).encode("utf-8")
        nonce = os.urandom(12)
        aes = AESGCM(bytes(self._key))
        ct = aes.encrypt(nonce, plaintext, _AAD)
        envelope = {
            "version": 1,
            "kdf": "scrypt",
            "n": 16384,
            "r": 8,
            "p": 1,
            "salt_b64": base64.b64encode(self._salt).decode("ascii"),
            "nonce_b64": base64.b64encode(nonce).decode("ascii"),
            "ciphertext_b64": base64.b64encode(ct).decode("ascii"),
            "entry_count": len(self._entries),
            "updated_at": time.time(),
        }
        _atomic_write_bytes(
            self.path,
            json.dumps(envelope, indent=2, ensure_ascii=False).encode("utf-8"),
        )

    def init_vault(self, passphrase: str, *, ttl_seconds: float | None = None) -> dict[str, Any]:
        clean = str(passphrase or "")
        if len(clean) < 6:
            raise ValueError("Master passphrase must be at least 6 characters long.")
        with self._lock:
            if self.is_initialized():
                raise VaultError("SecretVault is already initialized; unlock it or change passphrase instead.")
            salt = os.urandom(16)
            key = _derive_key(clean, salt)
            self._salt = salt
            self._key = bytearray(key)
            self._entries = {}
            self._expires_at = time.monotonic() + (float(ttl_seconds) if ttl_seconds else self.default_ttl)
            self._failed_attempts = 0
            self._persist_locked()
            self._auto_sync_obsidian()
            return self.status()

    def unlock(self, passphrase: str, *, ttl_seconds: float | None = None) -> dict[str, Any]:
        with self._lock:
            if not self.is_initialized():
                raise VaultError("SecretVault is not initialized yet. Run init first.")
            now = time.monotonic()
            if self._locked_until > now:
                wait_s = round(self._locked_until - now, 1)
                raise VaultAuthError(f"Too many wrong passphrases; wait {wait_s}s before retrying.")

            try:
                env = json.loads(self.path.read_text(encoding="utf-8"))
                salt = base64.b64decode(env["salt_b64"])
                nonce = base64.b64decode(env["nonce_b64"])
                ct = base64.b64decode(env["ciphertext_b64"])
            except Exception as exc:
                raise VaultError(f"Corrupt SecretVault file: {exc}") from exc

            candidate = _derive_key(str(passphrase or ""), salt)
            aes = AESGCM(candidate)
            try:
                raw = aes.decrypt(nonce, ct, _AAD)
            except InvalidTag as exc:
                self._failed_attempts += 1
                if self._failed_attempts >= 5:
                    self._locked_until = time.monotonic() + min(60.0, 2.0 ** (self._failed_attempts - 4))
                raise VaultAuthError("Invalid master passphrase.") from exc

            payload = json.loads(raw.decode("utf-8"))
            entries = payload.get("entries")
            if not isinstance(entries, dict):
                entries = {}

            self._salt = salt
            self._key = bytearray(candidate)
            self._entries = dict(entries)
            self._expires_at = time.monotonic() + (float(ttl_seconds) if ttl_seconds else self.default_ttl)
            self._failed_attempts = 0
            self._locked_until = 0.0
            return self.status()

    def lock(self) -> None:
        with self._lock:
            if self._key is not None:
                for i in range(len(self._key)):
                    self._key[i] = 0
                self._key = None
            if self._entries is not None:
                self._entries.clear()
                self._entries = None
            self._salt = None
            self._expires_at = 0.0

    def reset_vault(self) -> dict[str, Any]:
        """Permanently delete the encrypted vault file and reset Credentials/Index.md."""
        with self._lock:
            self.lock()
            self._failed_attempts = 0
            self._locked_until = 0.0
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
            if self.obsidian_dir is not None:
                try:
                    self._write_obsidian_index([])
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                    logger.debug("Fallback skipped in core/vault.py: %s", exc)
            return self.status()

    def change_passphrase(self, old_passphrase: str, new_passphrase: str) -> dict[str, Any]:
        if len(str(new_passphrase or "")) < 6:
            raise ValueError("New master passphrase must be at least 6 characters long.")
        with self._lock:
            self.unlock(old_passphrase)
            salt = os.urandom(16)
            new_key = _derive_key(str(new_passphrase), salt)
            self._salt = salt
            self._key = bytearray(new_key)
            self._persist_locked()
            return self.status()

    # ------------------------------------------------------------------
    # Entry CRUD (metadata redacted; raw secrets brokered internally)
    # ------------------------------------------------------------------

    @staticmethod
    def _sanitize_meta(entry: dict[str, Any]) -> dict[str, Any]:
        secret_fields = entry.get("secret_fields") or {}
        return {
            "name": entry["name"],
            "handle": f"vault://{entry['name']}",
            "kind": entry["kind"],
            "url": entry.get("url", ""),
            "pinned_hosts": list(entry.get("pinned_hosts") or []),
            "username": entry.get("username", ""),
            "notes": redact_secrets(entry.get("notes", "")),
            "secret_keys": sorted(str(k) for k in secret_fields.keys()),
            "updated_at": entry.get("updated_at"),
        }

    def _require_unlocked_locked(self) -> dict[str, dict[str, Any]]:
        self._check_expiry_locked()
        if self._key is None or self._entries is None:
            raise VaultLockedError("SecretVault is locked. Authenticate via `/vault unlock` first.")
        self._touch_locked()
        return self._entries

    def set_entry(
        self,
        name: str,
        kind: str,
        secret_fields: dict[str, Any],
        *,
        url: str = "",
        pinned_hosts: list[str] | None = None,
        username: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        norm_name = _normalize_name(name)
        clean_kind = (kind or "secret").strip().lower()
        if clean_kind not in _VALID_KINDS:
            raise ValueError(f"Unsupported vault kind {kind!r}; expected {_VALID_KINDS}.")
        if not isinstance(secret_fields, dict) or not secret_fields:
            raise ValueError("secret_fields must be a non-empty dictionary.")

        hosts = [str(h).strip().lower() for h in (pinned_hosts or []) if str(h).strip()]
        clean_url = str(url or "").strip()
        if clean_url:
            parsed = urlparse(clean_url)
            if parsed.hostname and parsed.hostname.lower() not in hosts:
                hosts.append(parsed.hostname.lower())

        with self._lock:
            entries = self._require_unlocked_locked()
            entries[norm_name] = {
                "name": norm_name,
                "kind": clean_kind,
                "url": clean_url,
                "pinned_hosts": hosts,
                "username": str(username or "").strip(),
                "notes": redact_secrets(str(notes or "")[:300]),
                "secret_fields": dict(secret_fields),
                "updated_at": time.time(),
            }
            self._persist_locked()
            self._auto_sync_obsidian()
            return self._sanitize_meta(entries[norm_name])

    def list_entries(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            entries = self._require_unlocked_locked()
            items = [
                self._sanitize_meta(e)
                for e in entries.values()
                if not kind or e.get("kind") == kind
            ]
            items.sort(key=lambda x: x["name"])
            return items

    def get_metadata(self, name: str) -> dict[str, Any] | None:
        norm = _normalize_name(name)
        with self._lock:
            entries = self._require_unlocked_locked()
            entry = entries.get(norm)
            return self._sanitize_meta(entry) if entry else None

    def get_secret_internal(self, name: str) -> dict[str, Any]:
        """Internal brokered lookup for WebAPIManager & BrowserProfileManager ONLY."""
        norm = _normalize_name(name)
        with self._lock:
            entries = self._require_unlocked_locked()
            entry = entries.get(norm)
            if entry is None:
                raise KeyError(f"Vault entry {norm!r} not found.")
            return {
                "name": entry["name"],
                "kind": entry["kind"],
                "url": entry.get("url", ""),
                "pinned_hosts": list(entry.get("pinned_hosts") or []),
                "username": entry.get("username", ""),
                "secret_fields": dict(entry.get("secret_fields") or {}),
            }

    def delete_entry(self, name: str) -> bool:
        norm = _normalize_name(name)
        with self._lock:
            entries = self._require_unlocked_locked()
            if norm not in entries:
                return False
            del entries[norm]
            self._persist_locked()
            self._auto_sync_obsidian()
            return True

    # ------------------------------------------------------------------
    # Safe Obsidian Vault Reference Index (zero raw secrets)
    # ------------------------------------------------------------------

    def _auto_sync_obsidian(self) -> None:
        if self.obsidian_dir is not None:
            try:
                self.sync_obsidian_index(self.obsidian_dir)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/vault.py: %s", exc)

    def _write_obsidian_index(self, entries: list[dict[str, Any]], vault_dir: str | Path | None = None) -> str:
        """Write redacted entry metadata into Obsidian (`Credentials/Index.md`)."""
        from tools.obsidian import ObsidianVault

        target_dir = Path(vault_dir) if vault_dir else self.obsidian_dir
        if target_dir is None:
            raise ValueError("Obsidian vault directory is not configured.")

        lines = [
            "# Encrypted Credentials Index (Redacted Metadata Only)",
            "",
            f"- Encrypted Vault File: `{self.path.name}` (AES-256-GCM + scrypt, `0600`)",
            "- Security Rule: Raw passwords, API keys, and browser cookies are **never** written to Obsidian.",
            "- Commands: `/vault unlock`, `/vault lock`, `/api ...`, `/browser ...`",
            "",
            "| Handle | Kind | Username / Label | Pinned Hosts | URL |",
            "|---|---|---|---|---|",
        ]
        if not entries:
            lines.append("| _(empty)_ | - | - | - | - |")
        else:
            for item in entries:
                if item.get("kind") == "browser_state":
                    n_hosts = len(item["pinned_hosts"] or [])
                    hosts = f"({n_hosts} encrypted site(s) in vault)" if n_hosts else "-"
                else:
                    hosts = ", ".join(item["pinned_hosts"]) if item["pinned_hosts"] else "-"
                user = item["username"] or "-"
                url = item["url"] or "-"
                lines.append(
                    f"| `{item['handle']}` | {item['kind']} | {user} | {hosts} | {url} |"
                )

        ov = ObsidianVault(vault_path=target_dir)
        return ov.write_note("Credentials/Index.md", "\n".join(lines) + "\n", append=False)

    def sync_obsidian_index(self, vault_dir: str | Path | None = None) -> str:
        """Write a redacted credential handle index into Obsidian (`Credentials/Index.md`)."""
        with self._lock:
            entries = self.list_entries()
        return self._write_obsidian_index(entries, vault_dir=vault_dir)
