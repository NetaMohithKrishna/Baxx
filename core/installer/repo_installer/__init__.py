"""Safe Git repo archive (.zip / .tar.gz) analyzer, verifier, and Baxx tool installer."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from core.config import BASE_DIR
from core.integration.security import SecurityAuditLogger, safe_stream_download

from .archive_scan import (
    GITHUB_ARCHIVE_HOSTS,
    MAX_ARCHIVE_BYTES,
    MAX_ARCHIVE_FILES,
    MAX_DOWNLOAD_BYTES,
    PERMISSION_LABELS,
    RepoProposal,
    _extract_setup_py_metadata,
    _safe_rel_path,
    _sanitize_tool_name,
    _scan_js_text,
    _scan_python_ast,
    _zero_arg_init_ok,
    classify_trust_tier,
    normalize_github_archive_urls,
    safe_extract_archive,
    translate_warning,
)
from .inspector import _InspectorMixin
from .install import _InstallMixin
from .probe import _ProbeMixin

logger = logging.getLogger(__name__)

DEFAULT_STAGING_DIR = BASE_DIR / "data" / "staging"
DEFAULT_INSTALL_DIR = BASE_DIR / "data" / "installed_tools"


class RepoInstaller(_InspectorMixin, _InstallMixin, _ProbeMixin):
    """Manages staged upload analysis, user verification, locked install, and permission approval."""

    def __init__(
        self,
        staging_dir: str | Path | None = None,
        install_dir: str | Path | None = None,
        audit_path: str | Path | None = None,
    ) -> None:
        self.staging_dir = Path(staging_dir) if staging_dir else DEFAULT_STAGING_DIR
        self.install_dir = Path(install_dir) if install_dir else DEFAULT_INSTALL_DIR
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.install_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.install_dir / "manifest.json"
        self.audit = SecurityAuditLogger(path=audit_path)

    # ------------------------------------------------------------------
    # Manifest persistence
    # ------------------------------------------------------------------

    def load_manifest(self) -> dict[str, dict[str, Any]]:
        if not self.manifest_path.exists():
            return {}
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save_manifest(self, data: dict[str, dict[str, Any]]) -> None:
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.manifest_path)


__all__ = [
    "GITHUB_ARCHIVE_HOSTS",
    "MAX_ARCHIVE_BYTES",
    "MAX_ARCHIVE_FILES",
    "MAX_DOWNLOAD_BYTES",
    "PERMISSION_LABELS",
    "RepoInstaller",
    "RepoProposal",
    "classify_trust_tier",
    "normalize_github_archive_urls",
    "safe_extract_archive",
    "safe_stream_download",
    "translate_warning",
]
