"""Focused GitHub Repositories, Files, Issues & PRs MCP server (Vault-token ready)."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import base64
import json
import os
import re
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

try:
    from ._rpc import StdioMCPServer
except ImportError:  # pragma: no cover - direct script launch inside sandbox
    from _rpc import StdioMCPServer

_GITHUB_API_BASE = "https://api.github.com"
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_REF_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_TOKEN_REDACT_RE = re.compile(r"(gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|Bearer\s+\S+)")
_MAX_RESPONSE_BYTES = 1_500_000


def _redact_token(text: str) -> str:
    return _TOKEN_REDACT_RE.sub("[REDACTED_GITHUB_TOKEN]", str(text or ""))


def _validate_owner_repo(owner: Any, repo: Any) -> tuple[str, str]:
    ow = str(owner or "").strip()
    rp = str(repo or "").strip()
    if not _OWNER_RE.match(ow):
        raise ValueError(f"Invalid GitHub owner: {ow!r}")
    if not _REPO_RE.match(rp) or rp in (".", "..") or ".." in rp:
        raise ValueError(f"Invalid GitHub repository name: {rp!r}")
    return ow, rp


def _validate_repo_path(path: Any) -> str:
    raw = str(path or "").strip().lstrip("/")
    if not raw:
        return ""
    if "\x00" in raw or "\\" in raw:
        raise ValueError("Invalid repository path.")
    parts = [p for p in raw.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise ValueError("Path traversal segments are not allowed.")
    return "/".join(parts)


def _validate_ref(ref: Any) -> str:
    clean = str(ref or "").strip()
    if not clean:
        return ""
    if ".." in clean or clean.startswith("/") or not _REF_RE.match(clean):
        raise ValueError(f"Invalid git ref: {clean!r}")
    return clean


def _get_token() -> str:
    return (
        os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", "").strip()
        or os.environ.get("GITHUB_TOKEN", "").strip()
    )


class _PinnedGitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, hdrs, newurl):
        parsed = urlparse(newurl)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() != "api.github.com":
            raise PermissionError(f"Blocked off-host redirect to {newurl!r}")
        return super().redirect_request(req, fp, code, msg, hdrs, newurl)


def _github_request(
    endpoint: str,
    *,
    params: dict[str, Any] | None = None,
    method: str = "GET",
    json_body: dict[str, Any] | None = None,
    require_token: bool = False,
    opener: Any = None,
    timeout: float = 15.0,
) -> Any:
    clean_ep = "/" + endpoint.lstrip("/")
    url = f"{_GITHUB_API_BASE}{clean_ep}"
    if params:
        qs = urlencode({str(k): str(v) for k, v in params.items() if v not in ("", None)})
        if qs:
            url += "?" + qs

    token = _get_token()
    if require_token and not token:
        raise ValueError(
            "GitHub token required for this action. Unlock SecretVault and save an `api_key` entry named `github` "
            "(or set GITHUB_PERSONAL_ACCESS_TOKEN)."
        )

    headers = {
        "User-Agent": "Baxx-GitHub-MCP/1.0",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    body_bytes = None
    if json_body is not None:
        body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = Request(url, data=body_bytes, headers=headers, method=method.upper())
    http_opener = opener if opener is not None else build_opener(_PinnedGitHubRedirect())
    try:
        with http_opener.open(req, timeout=timeout) as resp:
            raw = resp.read(_MAX_RESPONSE_BYTES + 1)
            if len(raw) > _MAX_RESPONSE_BYTES:
                raise RuntimeError("GitHub API response exceeded safety byte cap.")
            return json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
    except HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read(1024).decode("utf-8", errors="replace")
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in tools/mcp_servers/github_mcp.py: %s", exc)
        detail = _redact_token(err_body or exc.reason)
        raise RuntimeError(f"GitHub HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"GitHub network error: {_redact_token(str(exc.reason))}") from exc


def tool_search_repos(args: dict[str, Any], *, opener: Any = None) -> dict[str, Any]:
    q = str(args.get("query") or "").strip()
    if not q:
        raise ValueError("query is required.")
    limit = max(1, min(15, int(args.get("limit") or 5)))
    data = _github_request("/search/repositories", params={"q": q, "per_page": limit}, opener=opener)
    items = []
    for r in (data.get("items") or [])[:limit]:
        items.append({
            "full_name": r.get("full_name"),
            "description": (r.get("description") or "")[:200],
            "stars": r.get("stargazers_count"),
            "language": r.get("language"),
            "default_branch": r.get("default_branch"),
            "url": r.get("html_url"),
        })
    return {"total_count": data.get("total_count", len(items)), "items": items}


def tool_get_repo(args: dict[str, Any], *, opener: Any = None) -> dict[str, Any]:
    owner, repo = _validate_owner_repo(args.get("owner"), args.get("repo"))
    r = _github_request(f"/repos/{owner}/{repo}", opener=opener)
    return {
        "full_name": r.get("full_name"),
        "description": r.get("description") or "",
        "default_branch": r.get("default_branch"),
        "stars": r.get("stargazers_count"),
        "forks": r.get("forks_count"),
        "open_issues": r.get("open_issues_count"),
        "language": r.get("language"),
        "topics": list(r.get("topics") or [])[:15],
        "license": ((r.get("license") or {}).get("spdx_id") if isinstance(r.get("license"), dict) else None),
        "private": bool(r.get("private", False)),
        "url": r.get("html_url"),
    }


def tool_list_repo_files(args: dict[str, Any], *, opener: Any = None) -> dict[str, Any]:
    owner, repo = _validate_owner_repo(args.get("owner"), args.get("repo"))
    subpath = _validate_repo_path(args.get("path") or "")
    ref = _validate_ref(args.get("ref") or "")
    ep = f"/repos/{owner}/{repo}/contents" + (f"/{quote(subpath, safe='/')}" if subpath else "")
    data = _github_request(ep, params={"ref": ref} if ref else None, opener=opener)
    if isinstance(data, dict):
        return {
            "path": data.get("path"),
            "type": data.get("type"),
            "size": data.get("size"),
        }
    entries = [
        {"name": item.get("name"), "path": item.get("path"), "type": item.get("type"), "size": item.get("size")}
        for item in (data or [])[:150]
        if isinstance(item, dict)
    ]
    return {"path": subpath or "/", "count": len(entries), "entries": entries}


def tool_get_file_content(args: dict[str, Any], *, opener: Any = None) -> dict[str, Any]:
    owner, repo = _validate_owner_repo(args.get("owner"), args.get("repo"))
    fpath = _validate_repo_path(args.get("path"))
    if not fpath:
        raise ValueError("path is required.")
    ref = _validate_ref(args.get("ref") or "")
    max_chars = max(200, min(60000, int(args.get("max_chars") or 12000)))
    data = _github_request(
        f"/repos/{owner}/{repo}/contents/{quote(fpath, safe='/')}",
        params={"ref": ref} if ref else None,
        opener=opener,
    )
    if not isinstance(data, dict) or data.get("type") != "file":
        raise ValueError(f"Path {fpath!r} is not a file.")
    raw_b64 = str(data.get("content") or "")
    if not raw_b64:
        return {"path": data.get("path"), "size": data.get("size"), "content": ""}
    decoded = base64.b64decode(raw_b64).decode("utf-8", errors="replace")
    truncated = len(decoded) > max_chars
    return {
        "path": data.get("path"),
        "sha": data.get("sha"),
        "size": data.get("size"),
        "truncated": truncated,
        "content": decoded[:max_chars],
    }


def tool_list_issues_prs(args: dict[str, Any], *, opener: Any = None) -> dict[str, Any]:
    owner, repo = _validate_owner_repo(args.get("owner"), args.get("repo"))
    state = str(args.get("state") or "open").strip().lower()
    if state not in ("open", "closed", "all"):
        raise ValueError("state must be open, closed, or all.")
    kind = str(args.get("kind") or "all").strip().lower()
    if kind not in ("all", "issues", "pulls"):
        raise ValueError("kind must be all, issues, or pulls.")
    limit = max(1, min(30, int(args.get("limit") or 10)))

    ep = f"/repos/{owner}/{repo}/pulls" if kind == "pulls" else f"/repos/{owner}/{repo}/issues"
    raw = _github_request(ep, params={"state": state, "per_page": limit}, opener=opener)
    items = []
    for item in (raw or []):
        if not isinstance(item, dict):
            continue
        is_pr = "pull_request" in item or kind == "pulls"
        if kind == "issues" and is_pr:
            continue
        items.append({
            "number": item.get("number"),
            "kind": "pr" if is_pr else "issue",
            "title": item.get("title"),
            "state": item.get("state"),
            "author": ((item.get("user") or {}).get("login") if isinstance(item.get("user"), dict) else None),
            "comments": item.get("comments"),
            "url": item.get("html_url"),
        })
        if len(items) >= limit:
            break
    return {"count": len(items), "items": items}


def tool_get_pr_or_issue(args: dict[str, Any], *, opener: Any = None) -> dict[str, Any]:
    owner, repo = _validate_owner_repo(args.get("owner"), args.get("repo"))
    number = int(args.get("number") or 0)
    if number <= 0:
        raise ValueError("number must be a positive integer.")
    include_files = bool(args.get("include_files", False))

    issue = _github_request(f"/repos/{owner}/{repo}/issues/{number}", opener=opener)
    is_pr = "pull_request" in issue
    out: dict[str, Any] = {
        "number": issue.get("number"),
        "kind": "pr" if is_pr else "issue",
        "title": issue.get("title"),
        "state": issue.get("state"),
        "author": ((issue.get("user") or {}).get("login") if isinstance(issue.get("user"), dict) else None),
        "body": str(issue.get("body") or "")[:6000],
        "labels": [lb.get("name") for lb in (issue.get("labels") or []) if isinstance(lb, dict)],
        "url": issue.get("html_url"),
    }
    if is_pr and include_files:
        files = _github_request(
            f"/repos/{owner}/{repo}/pulls/{number}/files",
            params={"per_page": 25},
            opener=opener,
        )
        out["changed_files"] = [
            {
                "filename": f.get("filename"),
                "status": f.get("status"),
                "additions": f.get("additions"),
                "deletions": f.get("deletions"),
                "patch": str(f.get("patch") or "")[:1500],
            }
            for f in (files or [])[:25]
            if isinstance(f, dict)
        ]
    return out


def tool_create_issue(args: dict[str, Any], *, opener: Any = None) -> dict[str, Any]:
    owner, repo = _validate_owner_repo(args.get("owner"), args.get("repo"))
    title = str(args.get("title") or "").strip()
    if not title:
        raise ValueError("title is required.")
    payload: dict[str, Any] = {"title": title, "body": str(args.get("body") or "")}
    labels = args.get("labels")
    if isinstance(labels, list):
        clean_labels = [str(lb).strip() for lb in labels if str(lb).strip()][:10]
        if clean_labels:
            payload["labels"] = clean_labels

    created = _github_request(
        f"/repos/{owner}/{repo}/issues",
        method="POST",
        json_body=payload,
        require_token=True,
        opener=opener,
    )
    return {
        "created": True,
        "number": created.get("number"),
        "title": created.get("title"),
        "state": created.get("state"),
        "url": created.get("html_url"),
    }


def build_server() -> StdioMCPServer:
    server = StdioMCPServer(name="github", version="1.0.0")
    server.register(
        name="search_repos",
        description="Search public or accessible GitHub repositories by keyword/topic.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 5, "maximum": 15},
            },
            "required": ["query"],
        },
        handler=tool_search_repos,
    )
    server.register(
        name="get_repo",
        description="Get metadata (stars, forks, license, default branch, topics) for a GitHub repository.",
        input_schema={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
            },
            "required": ["owner", "repo"],
        },
        handler=tool_get_repo,
    )
    server.register(
        name="list_repo_files",
        description="List files and subdirectories in a GitHub repository path.",
        input_schema={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "path": {"type": "string", "default": ""},
                "ref": {"type": "string", "default": ""},
            },
            "required": ["owner", "repo"],
        },
        handler=tool_list_repo_files,
    )
    server.register(
        name="get_file_content",
        description="Read UTF-8 source or documentation file content from a GitHub repository.",
        input_schema={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "path": {"type": "string"},
                "ref": {"type": "string", "default": ""},
                "max_chars": {"type": "integer", "default": 12000, "maximum": 60000},
            },
            "required": ["owner", "repo", "path"],
        },
        handler=tool_get_file_content,
    )
    server.register(
        name="list_issues_prs",
        description="List open/closed issues and pull requests for a GitHub repository.",
        input_schema={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "state": {"type": "string", "enum": ["open", "closed", "all"], "default": "open"},
                "kind": {"type": "string", "enum": ["all", "issues", "pulls"], "default": "all"},
                "limit": {"type": "integer", "default": 10, "maximum": 30},
            },
            "required": ["owner", "repo"],
        },
        handler=tool_list_issues_prs,
    )
    server.register(
        name="get_pr_or_issue",
        description="Fetch full issue or pull request details (and optional changed file diffs for PRs).",
        input_schema={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "number": {"type": "integer"},
                "include_files": {"type": "boolean", "default": False},
            },
            "required": ["owner", "repo", "number"],
        },
        handler=tool_get_pr_or_issue,
    )
    server.register(
        name="create_issue",
        description="Create a new GitHub issue (requires authenticated SecretVault `github` token).",
        input_schema={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "title": {"type": "string"},
                "body": {"type": "string", "default": ""},
                "labels": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["owner", "repo", "title"],
        },
        handler=tool_create_issue,
    )
    return server


if __name__ == "__main__":
    sys.exit(build_server().serve_forever())
