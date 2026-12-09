"""Local Obsidian Vault manager for Baxx.

Provides local-first note management for personal knowledge bases:
- List notes
- Read notes
- Write/append notes (atomic write, 0600 permissions)
- Append daily journal entries
- Keyword search across notes
"""

from __future__ import annotations

import os
import tempfile
import urllib.parse
from datetime import datetime
from pathlib import Path


from core.config import BASE_DIR

DEFAULT_VAULT_DIR = str(BASE_DIR / "data" / "vault")


class ObsidianVault:
    def __init__(self, vault_path: str | Path | None = None) -> None:
        if vault_path is None:
            vault_env = os.environ.get("BAXX_OBSIDIAN_VAULT")
            vault_path = vault_env if vault_env else DEFAULT_VAULT_DIR
        self.root = Path(vault_path).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve_note(self, name: str) -> Path:
        """Resolve note path ensuring it does not escape vault root."""
        clean = name.strip()
        if "\x00" in clean:
            raise ValueError(f"Invalid note path: null byte detected in {name!r}")
        unquoted = urllib.parse.unquote(clean)
        if "\x00" in unquoted:
            raise ValueError(f"Invalid note path: null byte detected in {name!r}")
        normalized = unquoted.replace("\\", "/").strip()
        if (
            normalized.startswith("~/")
            or normalized == "~"
            or ".." in normalized.split("/")
            or ".." in normalized
        ):
            raise PermissionError(f"Access denied: note path {name!r} escapes vault root")
        if not normalized.endswith(".md"):
            normalized += ".md"
        if normalized.startswith("/"):
            target = Path(normalized).resolve()
        else:
            target = (self.root / normalized).resolve()
        try:
            target.relative_to(self.root)
        except ValueError:
            raise PermissionError(f"Access denied: note path {name!r} escapes vault root")
        raw_target = Path(normalized) if normalized.startswith("/") else (self.root / normalized)
        if raw_target.is_symlink():
            raise PermissionError(f"Access denied: symlink notes are not allowed ({name!r})")
        return target

    def _safe_markdown_files(self, base_dir: Path) -> list[Path]:
        safe: list[Path] = []
        for p in sorted(base_dir.rglob("*.md")):
            if p.is_symlink():
                continue
            try:
                p.resolve().relative_to(self.root)
            except ValueError:
                continue
            safe.append(p)
        return safe

    def list_notes(self, folder: str = "", *, include_credentials: bool = False) -> list[str]:
        """List markdown notes relative to the vault root."""
        clean = folder.strip()
        if ".." in clean or clean.startswith("~") or "\x00" in clean:
            return []
        target_dir = (self.root / clean).resolve()
        try:
            target_dir.relative_to(self.root)
        except ValueError:
            return []
        if not target_dir.exists() or not target_dir.is_dir():
            return []
        out = []
        for p in self._safe_markdown_files(target_dir):
            rel = p.relative_to(self.root)
            if not include_credentials and rel.parts and rel.parts[0] == "Credentials":
                continue
            out.append(str(rel))
        return out

    def read_note(self, name: str) -> str:
        """Read note contents."""
        path = self._resolve_note(name)
        if not path.exists():
            # Try case-insensitive lookup
            candidates = [p for p in self._safe_markdown_files(self.root) if p.stem.lower() == name.lower()]
            if candidates:
                path = candidates[0]
            else:
                return f"Error: Note {name!r} not found in vault."
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            return f"Error reading {name!r}: {exc}"

    def write_note(self, name: str, content: str, append: bool = False) -> str:
        """Create or append to a note using atomic writes with 0600 permissions."""
        path = self._resolve_note(name)
        path.parent.mkdir(parents=True, exist_ok=True)

        existing = ""
        if append and path.exists():
            try:
                existing = path.read_text(encoding="utf-8")
                if existing and not existing.endswith("\n"):
                    existing += "\n"
            except OSError:
                existing = ""

        full_content = (existing + content).encode("utf-8")

        # Atomic write
        tmp_fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=".obsidian_tmp_")
        try:
            os.write(tmp_fd, full_content)
            os.close(tmp_fd)
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, str(path))
        except Exception as exc:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            return f"Error writing note {name!r}: {exc}"

        action = "Appended to" if append else "Saved"
        return f"{action} note {str(path.relative_to(self.root))!r} ({len(full_content)} bytes)."

    def daily_note(self, content: str) -> str:
        """Append a timestamped entry to today's daily note under daily/YYYY-MM-DD.md."""
        today = datetime.now().strftime("%Y-%m-%d")
        now_time = datetime.now().strftime("%I:%M %p")
        daily_rel = f"daily/{today}.md"
        entry = f"\n### {now_time}\n{content.strip()}\n"
        return self.write_note(daily_rel, entry, append=True)

    def search_notes(self, keyword: str, *, include_credentials: bool = False) -> list[dict[str, str]]:
        """Search all notes for a substring or keyword."""
        kw = keyword.lower().strip()
        if not kw:
            return []
        matches = []
        for path in self._safe_markdown_files(self.root):
            rel = path.relative_to(self.root)
            if not include_credentials and rel.parts and rel.parts[0] == "Credentials":
                continue
            try:
                text = path.read_text(encoding="utf-8")
                if kw in text.lower():
                    # Extract a snippet
                    idx = text.lower().find(kw)
                    start = max(0, idx - 40)
                    end = min(len(text), idx + 80)
                    snippet = text[start:end].replace("\n", " ").strip()
                    matches.append({
                        "note": str(rel),
                        "snippet": f"...{snippet}...",
                    })
            except OSError:
                continue
        return matches

    def delete_note(self, name: str) -> dict[str, object]:
        """Delete a Markdown note safely inside the vault root."""
        path = self._resolve_note(name)
        rel = str(path.relative_to(self.root))
        if rel.startswith("Credentials/"):
            raise PermissionError("Cannot delete managed encrypted vault metadata via Notes API.")
        if not path.exists():
            candidates = [
                p for p in self._safe_markdown_files(self.root)
                if p.relative_to(self.root).parts[0] != "Credentials"
                and (str(p.relative_to(self.root)).lower() == rel.lower() or p.stem.lower() == name.strip().lower())
            ]
            if candidates:
                path = candidates[0]
                rel = str(path.relative_to(self.root))
            else:
                return {"deleted": False, "note": rel, "error": f"Note {name!r} not found in vault."}
        path.unlink()
        parent = path.parent
        while parent != self.root:
            try:
                parent.rmdir()
                parent = parent.parent
            except OSError:
                break
        return {"deleted": True, "note": rel}
