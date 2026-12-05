"""Safe Git repository archive inspection, verification, and lifecycle installer."""

from .catalog import (
    CURATED_CATALOG,
    MCP_SERVER_PACKS,
    get_catalog_entry,
    get_mcp_pack,
    install_mcp_pack,
    search_catalog,
    search_mcp_packs,
)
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
    "MCP_SERVER_PACKS",
    "PERMISSION_LABELS",
    "RepoInstaller",
    "RepoProposal",
    "classify_trust_tier",
    "get_catalog_entry",
    "get_mcp_pack",
    "install_mcp_pack",
    "normalize_github_archive_urls",
    "safe_extract_archive",
    "search_catalog",
    "search_mcp_packs",
    "translate_warning",
]
