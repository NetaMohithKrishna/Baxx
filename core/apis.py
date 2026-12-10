"""Brokered external Web/Data API Manager with SecretVault & SSRF enforcement.

Stores only non-secret endpoint metadata (`web_apis.json`, mode 0600) per
account. Credentials are never stored in plaintext JSON: each API references
either an environment variable (`api_key_env`) or an authenticated
`SecretVault` handle (`vault_entry`). Secrets are injected solely for pinned
`allowed_hosts` and validated against SSRF on initial URL and redirects.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from core.config import BASE_DIR
from core.integration.security import redact_secrets, validate_public_url

DEFAULT_WEB_APIS_PATH = BASE_DIR / "data" / "web_apis.json"
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


@dataclass
class WebAPISpec:
    name: str
    display_name: str
    base_url: str
    allowed_hosts: list[str] = field(default_factory=list)
    auth_type: str = "none"  # none | bearer | header | query
    auth_param: str = ""  # header name or query param name
    api_key_env: str = ""
    vault_entry: str = ""
    rpm: int = 30
    rpd: int = 500
    enabled: bool = True
    free_builtin: bool = False
    kind: str = "rest"  # rest | search | weather | finance | research
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WebAPISpec":
        return cls(
            name=str(data["name"]).strip().lower(),
            display_name=str(data.get("display_name") or data["name"]),
            base_url=str(data["base_url"]).strip(),
            allowed_hosts=[str(h).strip().lower() for h in (data.get("allowed_hosts") or []) if str(h).strip()],
            auth_type=str(data.get("auth_type") or "none").strip().lower(),
            auth_param=str(data.get("auth_param") or "").strip(),
            api_key_env=str(data.get("api_key_env") or "").strip(),
            vault_entry=str(data.get("vault_entry") or "").strip().lower(),
            rpm=max(1, int(data.get("rpm") or 30)),
            rpd=max(1, int(data.get("rpd") or 500)),
            enabled=bool(data.get("enabled", True)),
            free_builtin=bool(data.get("free_builtin", False)),
            kind=str(data.get("kind") or "rest").strip().lower(),
            description=str(data.get("description") or "").strip(),
        )


def _default_builtin_apis() -> dict[str, WebAPISpec]:
    presets = (
        WebAPISpec(
            name="github",
            display_name="GitHub Public REST API",
            base_url="https://api.github.com",
            allowed_hosts=["api.github.com"],
            auth_type="none",
            api_key_env="GITHUB_TOKEN",
            vault_entry="github",
            rpm=30,
            rpd=500,
            enabled=True,
            free_builtin=True,
            kind="research",
            description="Search repositories, releases, and public repo metadata without scraping.",
        ),
        WebAPISpec(
            name="wikipedia",
            display_name="Wikipedia Search API",
            base_url="https://en.wikipedia.org/w/api.php",
            allowed_hosts=["en.wikipedia.org"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="research",
            description="Encyclopedia search and article summaries.",
        ),
        WebAPISpec(
            name="duckduckgo",
            display_name="DuckDuckGo Instant Answer API",
            base_url="https://api.duckduckgo.com",
            allowed_hosts=["api.duckduckgo.com"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="search",
            description="Zero-key topic summaries and related links.",
        ),
        WebAPISpec(
            name="open_meteo",
            display_name="Open-Meteo Weather & Geocoding API",
            base_url="https://api.open-meteo.com/v1",
            allowed_hosts=["api.open-meteo.com", "geocoding-api.open-meteo.com"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="weather",
            description="Real-time weather forecasts and location geocoding without API keys.",
        ),
        WebAPISpec(
            name="arxiv",
            display_name="arXiv Research Papers API",
            base_url="https://export.arxiv.org/api/query",
            allowed_hosts=["export.arxiv.org"],
            auth_type="none",
            rpm=20,
            rpd=500,
            enabled=True,
            free_builtin=True,
            kind="research",
            description="Search academic preprints and paper abstracts.",
        ),
        WebAPISpec(
            name="brave_search",
            display_name="Brave Search API (Optional Key)",
            base_url="https://api.search.brave.com/res/v1",
            allowed_hosts=["api.search.brave.com"],
            auth_type="header",
            auth_param="X-Subscription-Token",
            api_key_env="BRAVE_API_KEY",
            vault_entry="brave_search",
            rpm=20,
            rpd=500,
            enabled=False,
            free_builtin=False,
            kind="search",
            description="Web & news search API (uses SecretVault `brave_search` or BRAVE_API_KEY).",
        ),
        WebAPISpec(
            name="tavily",
            display_name="Tavily AI Search API (Optional Key)",
            base_url="https://api.tavily.com",
            allowed_hosts=["api.tavily.com"],
            auth_type="bearer",
            api_key_env="TAVILY_API_KEY",
            vault_entry="tavily",
            rpm=20,
            rpd=500,
            enabled=False,
            free_builtin=False,
            kind="search",
            description="AI-optimized web search & page extract API (uses SecretVault `tavily` or TAVILY_API_KEY).",
        ),
        WebAPISpec(
            name="finnhub",
            display_name="Finnhub Stock & Market News API (Optional Key)",
            base_url="https://finnhub.io/api/v1",
            allowed_hosts=["finnhub.io"],
            auth_type="query",
            auth_param="token",
            api_key_env="FINNHUB_API_KEY",
            vault_entry="finnhub",
            rpm=30,
            rpd=500,
            enabled=False,
            free_builtin=False,
            kind="finance",
            description="Stock quotes & company market news API (uses SecretVault `finnhub` or FINNHUB_API_KEY).",
        ),
        WebAPISpec(
            name="serper",
            display_name="Serper Google Search API (Optional Key)",
            base_url="https://google.serper.dev",
            allowed_hosts=["google.serper.dev"],
            auth_type="header",
            auth_param="X-API-KEY",
            api_key_env="SERPER_API_KEY",
            vault_entry="serper",
            rpm=30,
            rpd=500,
            enabled=False,
            free_builtin=False,
            kind="search",
            description="Google SERP search & news API (uses SecretVault `serper` or SERPER_API_KEY).",
        ),
        WebAPISpec(
            name="exa",
            display_name="Exa Neural Search API (Optional Key)",
            base_url="https://api.exa.ai",
            allowed_hosts=["api.exa.ai"],
            auth_type="header",
            auth_param="x-api-key",
            api_key_env="EXA_API_KEY",
            vault_entry="exa",
            rpm=20,
            rpd=500,
            enabled=False,
            free_builtin=False,
            kind="search",
            description="Neural web search & page text API (uses SecretVault `exa` or EXA_API_KEY).",
        ),
    )
    return {p.name: p for p in presets}


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


class WebAPIManager:
    """Manages public and SecretVault-authenticated Web APIs with quota & SSRF guards."""

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        secret_vault: Any = None,
    ) -> None:
        env_path = os.environ.get("BAXX_WEB_APIS_FILE", "").strip()
        self.path = Path(path) if path else (Path(env_path) if env_path else DEFAULT_WEB_APIS_PATH)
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
            except Exception:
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
        clean_url = validate_public_url(base_url).rstrip("/")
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
            except Exception:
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

        clean_method = method.strip().upper()
        if clean_method not in ("GET", "POST"):
            raise ValueError(f"Unsupported HTTP method {method!r}; only GET and POST are allowed.")

        ep = (endpoint_or_url or "").strip()
        if ep.startswith(("http://", "https://")):
            raw_url = ep
        elif ep.startswith("/"):
            raw_url = spec.base_url.rstrip("/") + ep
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

        url = validate_public_url(raw_url)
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
                validated = validate_public_url(newurl)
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
        opener = build_opener(_PinnedRedirect())
        t_api = time.monotonic()
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw_data = resp.read(_MAX_RESPONSE_BYTES + 1)
                if len(raw_data) > _MAX_RESPONSE_BYTES:
                    raise RuntimeError(f"API response exceeds {_MAX_RESPONSE_BYTES} byte safety limit.")
                status = resp.status
                ctype = (resp.headers.get("Content-Type") or "").lower()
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
        }.get(spec.name, "")
        try:
            if spec.name == "tavily":
                res = self.call(spec.name, probe_ep, method="POST", json_body={"query": "Python", "max_results": 1})
            elif spec.name == "serper":
                res = self.call(spec.name, probe_ep, method="POST", json_body={"q": "Python", "num": 1})
            elif spec.name == "exa":
                res = self.call(spec.name, probe_ep, method="POST", json_body={"query": "Python", "numResults": 1})
            else:
                res = self.call(spec.name, probe_ep)
            return {"ok": True, "api": spec.name, "status": res["status"], "credential_source": cred_src}
        except Exception as exc:
            return {"ok": False, "api": spec.name, "error": str(exc), "credential_source": cred_src}

    @staticmethod
    def _extract_generic_search_items(payload: Any, source_tag: str) -> list[dict[str, str]]:
        """Normalize heterogeneous JSON search responses into SearchResult dicts."""
        if not isinstance(payload, dict):
            rows = payload if isinstance(payload, list) else []
        else:
            rows = (
                payload.get("results")
                or payload.get("organic")
                or payload.get("items")
                or (payload.get("web") or {}).get("results")
                or payload.get("data")
                or []
            )
        if not isinstance(rows, list):
            return []
        items: list[dict[str, str]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = str(row.get("url") or row.get("link") or row.get("href") or "").strip()
            title = str(row.get("title") or row.get("name") or url).strip()
            body = str(
                row.get("snippet")
                or row.get("description")
                or row.get("content")
                or row.get("text")
                or row.get("body")
                or row.get("abstract")
                or ""
            ).strip()
            if title and url:
                items.append({"title": title, "href": url, "body": body[:600], "source": source_tag})
        return items

    def _query_finance_if_relevant(self, q: str) -> list[dict[str, str]]:
        """Query Finnhub quote API when enabled/keyed and prompt asks about stocks/markets."""
        if not re.search(r"\b(?:stock|share|closing|quote|ticker|nasdaq|nyse|earnings|market|nvda|aapl|msft|tsla|googl|amzn|meta)\b", q, re.I):
            return []
        spec = self.get_api("finnhub")
        if spec is None or not spec.enabled or not self._has_credential(spec)[0]:
            return []
        tickers = re.findall(r"\b([A-Z]{2,5})\b", q)
        name_map = {
            "nvidia": "NVDA", "apple": "AAPL", "microsoft": "MSFT",
            "tesla": "TSLA", "google": "GOOGL", "alphabet": "GOOGL",
            "amazon": "AMZN", "meta": "META", "amd": "AMD", "intel": "INTC",
        }
        for word, sym in name_map.items():
            if word in q.lower() and sym not in tickers:
                tickers.append(sym)
        skip = {"US", "USA", "CEO", "AI", "IPO", "GDP", "USD", "API", "THE", "AND", "FOR"}
        symbols = [t for t in tickers if t not in skip][:2]
        out: list[dict[str, str]] = []
        for sym in symbols:
            try:
                res = self.call("finnhub", "/quote", params={"symbol": sym})
                d = res.get("data") if isinstance(res.get("data"), dict) else {}
                c_price = d.get("c")
                pc_price = d.get("pc")
                if c_price:
                    out.append({
                        "title": f"{sym} Live Market Quote (Finnhub)",
                        "href": f"https://finnhub.io/api/v1/quote?symbol={sym}",
                        "body": (
                            f"{sym} current price: {c_price}, previous close: {pc_price}, "
                            f"change: {d.get('d')} ({d.get('dp')}%), high: {d.get('h')}, low: {d.get('l')}."
                        ),
                        "source": "finnhub_api",
                    })
            except Exception:
                continue
        return out

    def search_via_keyed_apis(self, query: str, max_results: int = 5) -> list[dict[str, str]]:
        """Query enabled, authenticated keyed & custom user search APIs cleanly."""
        q = (query or "").strip()
        if not q:
            return []
        out: list[dict[str, str]] = []
        out.extend(self._query_finance_if_relevant(q))

        for api_name in ("brave_search", "tavily", "serper", "exa"):
            spec = self.get_api(api_name)
            if spec is None or not spec.enabled:
                continue
            ok, _ = self._has_credential(spec)
            if not ok:
                continue
            try:
                if api_name == "brave_search":
                    res = self.call("brave_search", "/web/search", params={"q": q, "count": max(1, min(max_results, 10))})
                    out.extend(self._extract_generic_search_items(res.get("data"), "brave_api"))
                elif api_name == "tavily":
                    res = self.call("tavily", "/search", method="POST", json_body={"query": q, "max_results": max(1, min(max_results, 8))})
                    out.extend(self._extract_generic_search_items(res.get("data"), "tavily_api"))
                elif api_name == "serper":
                    res = self.call("serper", "/search", method="POST", json_body={"q": q, "num": max(1, min(max_results, 10))})
                    out.extend(self._extract_generic_search_items(res.get("data"), "serper_api"))
                elif api_name == "exa":
                    res = self.call("exa", "/search", method="POST", json_body={"query": q, "numResults": max(1, min(max_results, 8)), "contents": {"text": True}})
                    out.extend(self._extract_generic_search_items(res.get("data"), "exa_api"))
                if len(out) >= max_results:
                    return out[:max_results]
            except Exception:
                continue

        # Also query any custom user-registered search/research APIs
        builtin_handled = {"brave_search", "tavily", "serper", "exa", "finnhub", "github", "wikipedia", "duckduckgo", "open_meteo", "arxiv"}
        for spec in sorted(self._apis.values(), key=lambda x: x.name):
            if spec.name in builtin_handled or spec.free_builtin or not spec.enabled:
                continue
            if spec.kind not in ("search", "research"):
                continue
            if not self._has_credential(spec)[0]:
                continue
            try:
                res = self.call(spec.name, params={"q": q})
                items = self._extract_generic_search_items(res.get("data"), f"api:{spec.name}")
                if not items:
                    res2 = self.call(spec.name, "/search", params={"q": q})
                    items = self._extract_generic_search_items(res2.get("data"), f"api:{spec.name}")
                out.extend(items)
                if len(out) >= max_results:
                    return out[:max_results]
            except Exception:
                continue

        return out[:max_results]
