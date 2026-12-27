"""WebAPIManager HTTP client, credential resolution, quota, ToolGate, and directory."""

from __future__ import annotations

import gzip
import json
import logging
import os
import re
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request

from core.integration.security import redact_secrets

from .dev_queries import _DevQueriesMixin
from .general_queries import _GeneralQueriesMixin
from .search_queries import _SearchQueriesMixin
from .specs import (
    DEFAULT_WEB_APIS_PATH,
    _MAX_RESPONSE_BYTES,
    WebAPISpec,
    _atomic_write_json,
    _default_builtin_apis,
)

logger = logging.getLogger(__name__)


def _apis_pkg():
    import core.apis as pkg
    return pkg


class WebAPIManager(_SearchQueriesMixin, _DevQueriesMixin, _GeneralQueriesMixin):
    def __init__(
        self,
        path: str | Path | None = None,
        *,
        secret_vault: Any = None,
        tool_gate: Any = None,
    ) -> None:
        env_path = os.environ.get("BAXX_WEB_APIS_FILE", "").strip()
        self.path = Path(path) if path else (Path(env_path) if env_path else DEFAULT_WEB_APIS_PATH)
        self.tool_gate = tool_gate
        self.secret_vault = secret_vault
        self._lock = threading.RLock()
        self._apis: dict[str, WebAPISpec] = {}
        self._calls: dict[str, deque[float]] = {}
        self._load()

    def _load(self) -> None:
        self._apis = _default_builtin_apis()
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for name, entry in (data.get("apis") or {}).items():
            if not isinstance(entry, dict):
                continue
            entry = {**entry, "name": entry.get("name") or name}
            try:
                spec = WebAPISpec.from_dict(entry)
                self._apis[spec.name] = spec
            except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
                continue

    def _save(self) -> None:
        _atomic_write_json(
            self.path,
            {
                "version": 1,
                "apis": {name: spec.to_dict() for name, spec in sorted(self._apis.items())},
            },
        )

    def _resolve_api_key(self, spec: WebAPISpec, target_host: str) -> str | None:
        if spec.auth_type == "none" and not spec.vault_entry and not spec.api_key_env:
            return None
        if spec.vault_entry and self.secret_vault is not None and self.secret_vault.is_unlocked():
            try:
                sec = self.secret_vault.get_secret_internal(spec.vault_entry)
                pinned = sec.get("pinned_hosts") or []
                if pinned and target_host not in pinned and not any(target_host.endswith("." + h) for h in pinned):
                    raise PermissionError(
                        f"Vault key {spec.vault_entry!r} is pinned to {pinned}, not {target_host!r}."
                    )
                fields = sec.get("secret_fields") or {}
                token = str(fields.get("api_key") or fields.get("token") or fields.get("value") or "").strip()
                if token:
                    return token
            except KeyError:
                pass
        if spec.api_key_env:
            env_val = os.environ.get(spec.api_key_env, "").strip()
            if env_val:
                return env_val
        return None

    def _has_credential(self, spec: WebAPISpec) -> tuple[bool, str]:
        if spec.auth_type == "none":
            return True, "no-key"
        if spec.vault_entry and self.secret_vault is not None:
            if self.secret_vault.is_unlocked():
                try:
                    self.secret_vault.get_secret_internal(spec.vault_entry)
                    return True, f"vault://{spec.vault_entry}"
                except KeyError:
                    pass
            elif spec.vault_entry:
                # Hint that vault handle exists once unlocked
                pass
        if spec.api_key_env and os.environ.get(spec.api_key_env, "").strip():
            return True, f"env:{spec.api_key_env}"
        if spec.vault_entry:
            return False, f"locked/missing vault://{spec.vault_entry}" + (f" or {spec.api_key_env}" if spec.api_key_env else "")
        return False, f"missing env:{spec.api_key_env}" if spec.api_key_env else "missing key"

    def _call_json(self, name: str, endpoint_or_url: str = "", *, params: dict[str, Any] | None = None, method: str = "GET", json_body: dict[str, Any] | None = None, timeout: float = 12.0) -> dict[str, Any]:
        """Internal typed-result helper: routes through `call_result()`, logs failures, returns dict."""
        tres = self.call_result(name, endpoint_or_url, params=params, method=method, json_body=json_body, timeout=timeout)
        if tres.ok and isinstance(tres.data, dict):
            return tres.data
        logger.warning("WebAPI %s failed (code=%s retryable=%s gate=%s): %s", name, tres.code, tres.retryable, tres.gate_decision, tres.error)
        return {}

    def call_result(
        self, name: str, endpoint_or_url: str = "", *,
        params: dict[str, Any] | None = None, method: str = "GET",
        json_body: dict[str, Any] | None = None, timeout: float = 12.0,
    ):
        """Typed ToolResult wrapper around `call()` with retryable & gate classification."""
        from core.result import ToolResult
        kw = {k: v for k, v in (("params", params), ("method", method if method != "GET" else None), ("json_body", json_body), ("timeout", timeout if timeout != 12.0 else None)) if v is not None}
        try:
            return ToolResult.success(self.call(name, endpoint_or_url, **kw), gate_decision="allow")
        except PermissionError as exc:
            return ToolResult.failure("POLICY_DENIED", str(exc), retryable=False, gate_decision="deny")
        except KeyError as exc:
            return ToolResult.failure("UNKNOWN_API", str(exc), retryable=False)
        except ValueError as exc:
            return ToolResult.failure("INVALID_ARGS", str(exc), retryable=False)
        except TimeoutError as exc:
            return ToolResult.failure("TIMEOUT", str(exc), retryable=True)
        except HTTPError as exc:
            return ToolResult.failure(f"HTTP_{exc.code}", str(exc), retryable=(exc.code >= 500 or exc.code == 429))
        except (URLError, OSError) as exc:
            return ToolResult.failure("NETWORK_ERROR", str(exc), retryable=True)

    def list_apis(self) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for spec in sorted(self._apis.values(), key=lambda x: x.name):
                has_key, source = self._has_credential(spec)
                rpm_used, rpd_used = self._quota_usage(spec.name)
                out.append({
                    "name": spec.name,
                    "display_name": spec.display_name,
                    "base_url": spec.base_url,
                    "allowed_hosts": list(spec.allowed_hosts),
                    "auth_type": spec.auth_type,
                    "kind": spec.kind,
                    "enabled": spec.enabled,
                    "free_builtin": spec.free_builtin,
                    "credential_ready": has_key,
                    "credential_source": source,
                    "rpm_used": rpm_used,
                    "rpm_limit": spec.rpm,
                    "rpd_used": rpd_used,
                    "rpd_limit": spec.rpd,
                    "description": spec.description,
                })
            return out

    def get_api(self, name: str) -> WebAPISpec | None:
        with self._lock:
            return self._apis.get((name or "").strip().lower())

    def register_api(
        self,
        name: str,
        base_url: str,
        *,
        display_name: str = "",
        auth_type: str = "none",
        auth_param: str = "",
        api_key_env: str = "",
        vault_entry: str = "",
        allowed_hosts: list[str] | None = None,
        kind: str = "rest",
        description: str = "",
        enabled: bool = True,
    ) -> dict[str, Any]:
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
        if not clean_name:
            raise ValueError("API name cannot be empty.")
        clean_url = _apis_pkg().validate_public_url(base_url).rstrip("/")
        host = (urlparse(clean_url).hostname or "").lower()
        hosts = sorted({h.strip().lower() for h in (allowed_hosts or [host]) if h and h.strip()})
        if host and host not in hosts:
            hosts.append(host)
        if auth_type not in ("none", "bearer", "header", "query"):
            raise ValueError(f"Unsupported auth_type {auth_type!r}; use none, bearer, header, or query.")

        spec = WebAPISpec(
            name=clean_name,
            display_name=display_name or clean_name,
            base_url=clean_url,
            allowed_hosts=hosts,
            auth_type=auth_type,
            auth_param=auth_param,
            api_key_env=api_key_env,
            vault_entry=vault_entry.strip().lower(),
            enabled=bool(enabled),
            free_builtin=False,
            kind=kind,
            description=description,
        )
        with self._lock:
            self._apis[clean_name] = spec
            self._save()
            return next(a for a in self.list_apis() if a["name"] == clean_name)

    def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        key = (name or "").strip().lower()
        with self._lock:
            spec = self._apis.get(key)
            if spec is None:
                raise KeyError(f"Unknown Web API: {name!r}")
            spec.enabled = bool(enabled)
            self._save()
            return next(a for a in self.list_apis() if a["name"] == key)

    def link_vault_api(self, name: str, *, url: str = "") -> dict[str, Any] | None:
        """Auto-link and enable a Web API when a matching API key is stored in SecretVault."""
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
        if not clean_name:
            return None
        with self._lock:
            spec = self._apis.get(clean_name)
            if spec is not None:
                spec.vault_entry = clean_name
                spec.enabled = True
                self._save()
                return next(a for a in self.list_apis() if a["name"] == clean_name)
        clean_url = (url or "").strip()
        if clean_url and "://" in clean_url:
            low_hint = f"{clean_name} {clean_url}".lower()
            kind = (
                "search"
                if any(tok in low_hint for tok in ("search", "serper", "tavily", "brave", "exa", "searx", "serpapi", "kagi"))
                else ("finance" if any(tok in low_hint for tok in ("finnhub", "alphavantage", "polygon", "stock", "yahoo")) else "rest")
            )
            try:
                return self.register_api(
                    clean_name,
                    clean_url,
                    auth_type="bearer",
                    vault_entry=clean_name,
                    kind=kind,
                    description=f"Auto-linked from SecretVault entry `{clean_name}`.",
                    enabled=True,
                )
            except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
                return None
        return None

    def _quota_usage(self, name: str) -> tuple[int, int]:
        now = time.monotonic()
        dq = self._calls.setdefault(name, deque())
        day_ago = now - 86400.0
        while dq and dq[0] < day_ago:
            dq.popleft()
        min_ago = now - 60.0
        rpm = sum(1 for ts in dq if ts >= min_ago)
        return rpm, len(dq)

    def _check_and_record_quota(self, spec: WebAPISpec) -> None:
        rpm_used, rpd_used = self._quota_usage(spec.name)
        if rpm_used >= spec.rpm:
            raise RuntimeError(f"Rate limit reached for {spec.name}: {rpm_used}/{spec.rpm} rpm")
        if rpd_used >= spec.rpd:
            raise RuntimeError(f"Daily quota reached for {spec.name}: {rpd_used}/{spec.rpd} rpd")
        self._calls.setdefault(spec.name, deque()).append(time.monotonic())

    def call(
        self,
        name: str,
        endpoint_or_url: str = "",
        *,
        params: dict[str, Any] | None = None,
        method: str = "GET",
        json_body: dict[str, Any] | None = None,
        timeout: float = 12.0,
    ) -> dict[str, Any]:
        spec = self.get_api(name)
        if spec is None:
            raise KeyError(f"Unknown Web API: {name!r}")
        if not spec.enabled:
            raise PermissionError(f"Web API {spec.name!r} is disabled; enable it via `/api enable {spec.name}`.")

        if self.tool_gate is not None and callable(getattr(self.tool_gate, "authorize_policy", None)):
            allowed, reason = self.tool_gate.authorize_policy(
                f"api:{spec.name}",
                detail=f"{method.strip().upper()} {endpoint_or_url or spec.base_url}",
            )
            if not allowed and getattr(self.tool_gate, "mode", "enforce") == "enforce":
                raise PermissionError(f"Web API 'api:{spec.name}' blocked by ToolGate: {reason}")

        clean_method = method.strip().upper()
        if clean_method not in ("GET", "POST"):
            raise ValueError(f"Unsupported HTTP method {method!r}; only GET and POST are allowed.")

        ep = (endpoint_or_url or "").strip()
        if ep.startswith(("http://", "https://")):
            raw_url = ep
        elif ep.startswith("/"):
            raw_url = spec.base_url.rstrip("/") + ep
        elif ep.startswith("?"):
            raw_url = spec.base_url.rstrip("/") + ("&" + ep[1:] if "?" in spec.base_url else ep)
        elif ep:
            sep = "&" if "?" in spec.base_url else "?"
            if "=" in ep or spec.base_url.endswith("/v1") or spec.base_url.endswith("api.github.com"):
                raw_url = spec.base_url.rstrip("/") + "/" + ep.lstrip("/")
            else:
                raw_url = spec.base_url + (sep + ep if ep else "")
        else:
            raw_url = spec.base_url

        if params:
            qs = urlencode({str(k): str(v) for k, v in params.items()})
            raw_url += ("&" if "?" in raw_url else "?") + qs

        url = _apis_pkg().validate_public_url(raw_url)
        host = (urlparse(url).hostname or "").lower()
        allowed = spec.allowed_hosts or [(urlparse(spec.base_url).hostname or "").lower()]
        if not any(host == ah or host.endswith("." + ah) for ah in allowed):
            raise PermissionError(f"Blocked unpinned API host {host!r} for {spec.name!r} (allowed: {allowed}).")

        key = self._resolve_api_key(spec, host)
        if spec.auth_type != "none" and not key:
            raise PermissionError(
                f"API {spec.name!r} requires authentication (unlock vault `{spec.vault_entry}` or set {spec.api_key_env})."
            )

        self._check_and_record_quota(spec)

        headers = {
            "User-Agent": "Baxx-WebAPI/4.0 (https://github.com/NetaMohithKrishna/Baxx)",
            "Accept": "application/json, text/plain;q=0.9, */*;q=0.5",
        }
        if host == "cloudflare-dns.com":
            headers["Accept"] = "application/dns-json"
        elif host == "data.sec.gov":
            headers["User-Agent"] = "BaxxWebAPI contact@baxx.local"
        if key:
            if spec.auth_type in ("bearer", "none"):
                headers["Authorization"] = f"Bearer {key}"
            elif spec.auth_type == "header":
                headers[spec.auth_param or "X-API-Key"] = key
            elif spec.auth_type == "query":
                sep = "&" if "?" in url else "?"
                url = f"{url}{sep}{urlencode({spec.auth_param or 'api_key': key})}"

        body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8") if json_body is not None else None
        if body_bytes is not None:
            headers["Content-Type"] = "application/json"

        class _PinnedRedirect(HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, hdrs, newurl):
                validated = _apis_pkg().validate_public_url(newurl)
                nh = (urlparse(validated).hostname or "").lower()
                if not any(nh == ah or nh.endswith("." + ah) for ah in allowed):
                    raise PermissionError(f"Blocked cross-host redirect from {host!r} to {nh!r}.")
                return super().redirect_request(req, fp, code, msg, hdrs, validated)

        from core.trace_store import emit_trace_step
        emit_trace_step(
            "web_api",
            "core/apis.py:WebAPIManager.call",
            f"{clean_method} {spec.name} ({host})",
            why=f"Calling Web API '{spec.name}' (kind={spec.kind}, pinned host={host})",
            details={"api": spec.name, "method": clean_method, "host": host, "endpoint": ep or "/"},
        )
        req = Request(url, data=body_bytes, headers=headers, method=clean_method)
        opener = _apis_pkg().build_opener(_PinnedRedirect())
        t_api = time.monotonic()
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw_data = resp.read(_MAX_RESPONSE_BYTES + 1)
                if len(raw_data) > _MAX_RESPONSE_BYTES:
                    raise RuntimeError(f"API response exceeds {_MAX_RESPONSE_BYTES} byte safety limit.")
                status = resp.status
                ctype = (resp.headers.get("Content-Type") or "").lower()
                cenc = (resp.headers.get("Content-Encoding") or "").lower()
                if "gzip" in cenc or raw_data[:2] == b"\x1f\x8b":
                    raw_data = gzip.decompress(raw_data)[: _MAX_RESPONSE_BYTES + 1]
                    if len(raw_data) > _MAX_RESPONSE_BYTES:
                        raise RuntimeError(f"Decompressed API response exceeds {_MAX_RESPONSE_BYTES} byte safety limit.")
        except HTTPError as exc:
            emit_trace_step(
                "web_api",
                "core/apis.py:WebAPIManager.call",
                f"{spec.name} failed HTTP {exc.code}",
                why="External API returned HTTP error",
                details={"api": spec.name, "status": exc.code},
            )
            raise RuntimeError(f"API {spec.name} HTTP {exc.code}: {redact_secrets(str(exc.reason))}") from exc
        except URLError as exc:
            emit_trace_step(
                "web_api",
                "core/apis.py:WebAPIManager.call",
                f"{spec.name} network error",
                why="Network unreachable while calling Web API",
                details={"api": spec.name, "error": str(exc.reason)},
            )
            raise RuntimeError(f"API {spec.name} network error: {redact_secrets(str(exc.reason))}") from exc
        emit_trace_step(
            "web_api",
            "core/apis.py:WebAPIManager.call",
            f"{spec.name} -> HTTP {status} ({len(raw_data)} bytes in {round((time.monotonic() - t_api) * 1000.0, 1)} ms)",
            why="API response received cleanly and passed size/SSRF checks",
            details={"api": spec.name, "status": status, "bytes": len(raw_data), "content_type": ctype},
        )

        text = raw_data.decode("utf-8", errors="replace")
        if "json" in ctype or text.lstrip().startswith(("{", "[")):
            try:
                parsed: Any = json.loads(text)
            except json.JSONDecodeError:
                parsed = redact_secrets(text)
        else:
            parsed = redact_secrets(text)
        return {
            "ok": True,
            "api": spec.name,
            "status": status,
            "content_type": ctype,
            "data": parsed,
        }

    def test_api(self, name: str) -> dict[str, Any]:
        spec = self.get_api(name)
        if spec is None:
            raise KeyError(f"Unknown Web API: {name!r}")
        has_key, cred_src = self._has_credential(spec)
        if spec.auth_type != "none" and not has_key:
            return {"ok": False, "api": spec.name, "error": f"Credential unavailable ({cred_src})"}
        probe_ep = {
            "github": "/search/repositories?q=Baxx&per_page=1",
            "wikipedia": "?action=query&format=json&list=search&srsearch=Python&srlimit=1",
            "duckduckgo": "?q=Python&format=json&no_html=1&skip_disambig=1",
            "open_meteo": "/forecast?latitude=15.83&longitude=78.04&current_weather=true",
            "arxiv": "?search_query=all:transformer&max_results=1",
            "brave_search": "/web/search?q=Python&count=1",
            "tavily": "/search",
            "serper": "/search",
            "exa": "/search",
            "finnhub": "/quote?symbol=NVDA",
            "pypi": "/requests/json",
            "npm": "/express/latest",
            "huggingface_hub": "/models?search=qwen&limit=1",
            "hacker_news": "/search?query=python&hitsPerPage=1",
            "stackexchange": "/questions?order=desc&sort=activity&site=stackoverflow&pagesize=1",
            "openalex": "/works?search=transformer&per_page=1",
            "pubmed": "/esearch.fcgi?db=pubmed&term=crispr&retmax=1&retmode=json",
            "frankfurter": "/latest/USD",
            "dictionary": "/hello",
            "rest_countries": "/name/japan?fields=name,capital",
            "open_library": "/search.json?q=python&limit=1",
            "usgs_earthquakes": "/significant_week.geojson",
            "crates_io": "/crates?q=serde&per_page=1",
            "osv_cve": "/vulns/GHSA-jfh8-c2jp-5v3q",
            "crossref": "/works?query=transformer&rows=1",
            "semantic_scholar": "/paper/search?query=transformer&limit=1&fields=title,year",
            "wayback_machine": "/available?url=https://example.com",
            "reddit_json": "/search.json?q=python&limit=1",
            "coingecko": "/simple/price?ids=bitcoin&vs_currencies=usd",
            "nominatim_osm": "/?q=Tokyo&limit=1",
            "spaceflight_news": "/articles/?limit=1",
        }.get(spec.name, "")
        if spec.name == "tavily":
            tres = self.call_result(spec.name, probe_ep, method="POST", json_body={"query": "Python", "max_results": 1})
        elif spec.name == "serper":
            tres = self.call_result(spec.name, probe_ep, method="POST", json_body={"q": "Python", "num": 1})
        elif spec.name == "exa":
            tres = self.call_result(spec.name, probe_ep, method="POST", json_body={"query": "Python", "numResults": 1})
        else:
            tres = self.call_result(spec.name, probe_ep)
        if tres.ok and isinstance(tres.data, dict):
            return {"ok": True, "api": spec.name, "status": tres.data.get("status"), "credential_source": cred_src}
        return {"ok": False, "api": spec.name, "error": tres.error, "code": tres.code, "retryable": tres.retryable, "gate_decision": tres.gate_decision, "credential_source": cred_src}

    def search_directory(self, query: str = "", category: str = "") -> list[dict[str, Any]]:
        """Search the 60-entry on-demand Free API Directory with installed status per entry."""
        from core.api_directory import search_free_api_directory

        items = search_free_api_directory(query=query, category=category)
        with self._lock:
            installed = set(self._apis.keys())
        for item in items:
            item["installed"] = item["name"] in installed
            spec = self.get_api(item["name"])
            item["enabled"] = bool(spec and spec.enabled)
        return items

    def get_directory_categories(self) -> list[str]:
        from core.api_directory import get_directory_categories
        return get_directory_categories()

    def install_from_directory(self, name: str) -> dict[str, Any]:
        """Install and enable a curated zero-key or vault-keyed API preset from the directory."""
        from core.api_directory import get_directory_preset

        preset = get_directory_preset(name)
        if preset is None:
            raise KeyError(f"Unknown directory API preset: {name!r}")
        return self.register_api(
            preset["name"],
            preset["base_url"],
            display_name=preset.get("display_name") or preset["name"],
            allowed_hosts=list(preset.get("allowed_hosts") or []),
            auth_type=str(preset.get("auth_type") or "none"),
            auth_param=str(preset.get("auth_param") or ""),
            api_key_env=str(preset.get("api_key_env") or ""),
            vault_entry=str(preset.get("vault_entry") or preset["name"]),
            kind=preset.get("kind") or "rest",
            description=preset.get("description") or "",
            enabled=True,
        )

    def sync_public_apis(self) -> dict[str, Any]:
        """Download and index the community public-apis catalog into a local 0600 cache."""
        from core.api_directory import sync_public_apis_cache
        return sync_public_apis_cache()
