"""Safe Git repository archive inspection, verification, and lifecycle installer."""

from .catalog import CURATED_CATALOG, get_catalog_entry, search_catalog
from .repo_installer import (
    PERMISSION_LABELS,
    RepoInstaller,
    RepoProposal,
    classify_trust_tier,
    normalize_github_archive_urls,
    safe_extract_archive,
    translate_warning,
)

__all__ = [
    "CURATED_CATALOG",
    "PERMISSION_LABELS",
    "RepoInstaller",
    "RepoProposal",
    "classify_trust_tier",
    "get_catalog_entry",
    "normalize_github_archive_urls",
    "safe_extract_archive",
    "search_catalog",
    "translate_warning",
]
