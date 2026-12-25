"""Brokered external Web/Data API Manager with SecretVault & SSRF enforcement.

Stores only non-secret endpoint metadata (`web_apis.json`, mode 0600) per
account. Credentials are never stored in plaintext JSON: each API references
either an environment variable (`api_key_env`) or an authenticated
`SecretVault` handle (`vault_entry`). Secrets are injected solely for pinned
`allowed_hosts` and validated against SSRF on initial URL and redirects.
"""

from __future__ import annotations

import gzip
import logging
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

logger = logging.getLogger(__name__)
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
        WebAPISpec(
            name="searxng",
            display_name="SearXNG Local Meta-Search (Optional)",
            base_url=(os.environ.get("BAXX_SEARXNG_URL") or "http://127.0.0.1:8888").strip(),
            allowed_hosts=["127.0.0.1", "localhost"],
            auth_type="none",
            rpm=60,
            rpd=5000,
            enabled=bool(os.environ.get("BAXX_SEARXNG_URL", "").strip()),
            free_builtin=False,
            kind="search",
            description="Local/self-hosted SearXNG JSON meta-search API (set BAXX_SEARXNG_URL or enable custom endpoint).",
        ),
        WebAPISpec(
            name="pypi",
            display_name="PyPI Package Index API",
            base_url="https://pypi.org/pypi",
            allowed_hosts=["pypi.org"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="dev",
            description="Python package versions, metadata, licenses, and release details without API keys.",
        ),
        WebAPISpec(
            name="npm",
            display_name="npm Registry API",
            base_url="https://registry.npmjs.org",
            allowed_hosts=["registry.npmjs.org"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="dev",
            description="JavaScript/Node package versions, descriptions, and repository metadata.",
        ),
        WebAPISpec(
            name="huggingface_hub",
            display_name="Hugging Face Hub Public API",
            base_url="https://huggingface.co/api",
            allowed_hosts=["huggingface.co"],
            auth_type="none",
            rpm=30,
            rpd=1000,
            enabled=True,
            free_builtin=True,
            kind="research",
            description="Open-source AI models, GGUF repos, and datasets metadata without keys.",
        ),
        WebAPISpec(
            name="hacker_news",
            display_name="Hacker News Algolia Search API",
            base_url="https://hn.algolia.com/api/v1",
            allowed_hosts=["hn.algolia.com"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="search",
            description="Tech news, engineering posts, and Hacker News discussions.",
        ),
        WebAPISpec(
            name="stackexchange",
            display_name="Stack Exchange / Stack Overflow API",
            base_url="https://api.stackexchange.com/2.3",
            allowed_hosts=["api.stackexchange.com"],
            auth_type="none",
            rpm=30,
            rpd=300,
            enabled=True,
            free_builtin=True,
            kind="dev",
            description="Search Stack Overflow coding Q&A threads without authentication.",
        ),
        WebAPISpec(
            name="openalex",
            display_name="OpenAlex Scholarly Works API",
            base_url="https://api.openalex.org",
            allowed_hosts=["api.openalex.org"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="research",
            description="Open academic catalog for papers, citations, and DOIs across all fields.",
        ),
        WebAPISpec(
            name="pubmed",
            display_name="PubMed NCBI Biomedical API",
            base_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
            allowed_hosts=["eutils.ncbi.nlm.nih.gov"],
            auth_type="none",
            rpm=15,
            rpd=500,
            enabled=True,
            free_builtin=True,
            kind="research",
            description="Biomedical & clinical research citations via NCBI E-utilities.",
        ),
        WebAPISpec(
            name="frankfurter",
            display_name="ExchangeRate Open / Frankfurter FX API",
            base_url="https://open.er-api.com/v6",
            allowed_hosts=["open.er-api.com", "api.frankfurter.dev"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="finance",
            description="Live foreign exchange rates and currency conversion without API keys.",
        ),
        WebAPISpec(
            name="dictionary",
            display_name="Free Dictionary API",
            base_url="https://api.dictionaryapi.dev/api/v2/entries/en",
            allowed_hosts=["api.dictionaryapi.dev"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="reference",
            description="English word definitions, phonetics, parts of speech, and examples.",
        ),
        WebAPISpec(
            name="rest_countries",
            display_name="REST Countries API",
            base_url="https://restcountries.com/v3.1",
            allowed_hosts=["restcountries.com"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="reference",
            description="Country capitals, populations, regions, currencies, and languages.",
        ),
        WebAPISpec(
            name="open_library",
            display_name="Open Library Books API",
            base_url="https://openlibrary.org",
            allowed_hosts=["openlibrary.org"],
            auth_type="none",
            rpm=60,
            rpd=2000,
            enabled=True,
            free_builtin=True,
            kind="research",
            description="Internet Archive book catalog, authors, publication years, and ISBN lookups.",
        ),
        WebAPISpec(
            name="usgs_earthquakes",
            display_name="USGS Earthquake Hazards API",
            base_url="https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary",
            allowed_hosts=["earthquake.usgs.gov"],
            auth_type="none",
            rpm=30,
            rpd=1000,
            enabled=True,
            free_builtin=True,
            kind="science",
            description="Live global USGS seismic activity and earthquake feeds (GeoJSON).",
        ),
        WebAPISpec(
            name="crates_io",
            display_name="crates.io Rust Registry API",
            base_url="https://crates.io/api/v1",
            allowed_hosts=["crates.io"],
            auth_type="none",
            rpm=30,
            rpd=1000,
            enabled=True,
            free_builtin=True,
            kind="dev",
            description="Rust crate versions, downloads, repository links, and descriptions.",
        ),
        WebAPISpec(
            name="osv_cve",
            display_name="OSV.dev Open-Source Vulnerabilities API",
            base_url="https://api.osv.dev/v1",
            allowed_hosts=["api.osv.dev"],
            auth_type="none",
            rpm=30,
            rpd=1000,
            enabled=True,
            free_builtin=True,
            kind="security",
            description="Open-source security advisories & CVEs for PyPI, npm, crates.io, Go, and GitHub.",
        ),
        WebAPISpec(
            name="crossref",
            display_name="Crossref DOI & Works API",
            base_url="https://api.crossref.org",
            allowed_hosts=["api.crossref.org"],
            auth_type="none",
            rpm=30,
            rpd=1000,
            enabled=True,
            free_builtin=True,
            kind="research",
            description="Scholarly DOIs, journal articles, citations, and publisher metadata.",
        ),
        WebAPISpec(
            name="semantic_scholar",
            display_name="Semantic Scholar Graph API",
            base_url="https://api.semanticscholar.org/graph/v1",
            allowed_hosts=["api.semanticscholar.org"],
            auth_type="none",
            rpm=20,
            rpd=500,
            enabled=False,
            free_builtin=True,
            kind="research",
            description="Academic papers, citation counts, years, and paper graph URLs (opt-in; rate-limited unauthenticated — use openalex/crossref by default or `/api enable semantic_scholar`).",
        ),
        WebAPISpec(
            name="wayback_machine",
            display_name="Wayback Machine Availability API",
            base_url="https://archive.org/wayback",
            allowed_hosts=["archive.org"],
            auth_type="none",
            rpm=30,
            rpd=1000,
            enabled=True,
            free_builtin=True,
            kind="research",
            description="Check archived snapshots of websites or dead URLs on archive.org.",
        ),
        WebAPISpec(
            name="reddit_json",
            display_name="Reddit Public JSON Search",
            base_url="https://www.reddit.com",
            allowed_hosts=["www.reddit.com"],
            auth_type="none",
            rpm=20,
            rpd=500,
            enabled=False,
            free_builtin=True,
            kind="search",
            description="Public Reddit threads via JSON search (opt-in; unauthenticated server requests may return HTTP 403 — enable via `/api enable reddit_json`).",
        ),
        WebAPISpec(
            name="coingecko",
            display_name="CoinGecko Crypto Price API",
            base_url="https://api.coingecko.com/api/v3",
            allowed_hosts=["api.coingecko.com"],
            auth_type="none",
            rpm=20,
            rpd=500,
            enabled=True,
            free_builtin=True,
            kind="finance",
            description="Live cryptocurrency prices (BTC, ETH, SOL, etc.) in USD/INR/EUR.",
        ),
        WebAPISpec(
            name="nominatim_osm",
            display_name="OpenStreetMap Photon Geocoding",
            base_url="https://photon.komoot.io/api",
            allowed_hosts=["photon.komoot.io", "nominatim.openstreetmap.org"],
            auth_type="none",
            rpm=20,
            rpd=500,
            enabled=True,
            free_builtin=True,
            kind="geo",
            description="OpenStreetMap address/place search and lat/lon coordinates (Photon OSM).",
        ),
        WebAPISpec(
            name="spaceflight_news",
            display_name="Spaceflight News API v4",
            base_url="https://api.spaceflightnewsapi.net/v4",
            allowed_hosts=["api.spaceflightnewsapi.net"],
            auth_type="none",
            rpm=30,
            rpd=1000,
            enabled=True,
            free_builtin=True,
            kind="science",
            description="Live aerospace, rocket launch, and space mission news articles.",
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
                res = self._call_json("finnhub", "/quote", params={"symbol": sym})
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
            except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
                continue
        return out

    def search_via_keyed_apis(self, query: str, max_results: int = 5) -> list[dict[str, str]]:
        """Query enabled, authenticated keyed & custom user search APIs cleanly."""
        q = (query or "").strip()
        if not q:
            return []
        out: list[dict[str, str]] = []
        out.extend(self._query_finance_if_relevant(q))

        sx_spec = self.get_api("searxng")
        sx_env_url = os.environ.get("BAXX_SEARXNG_URL", "").strip()
        if sx_spec is not None and (sx_spec.enabled or sx_env_url):
            try:
                sx_base = (sx_env_url or sx_spec.base_url or "http://127.0.0.1:8888").rstrip("/")
                parsed_sx = urlparse(sx_base)
                sx_host = (parsed_sx.hostname or "").lower()
                if parsed_sx.scheme in ("http", "https") and sx_host in ("127.0.0.1", "localhost"):
                    from urllib.request import urlopen as _urlopen
                    sx_url = f"{sx_base}/search?q={quote(q)}&format=json"
                    with _urlopen(Request(sx_url, headers={"User-Agent": "Baxx-SearXNG/4.0"}), timeout=4.0) as resp:
                        sx_data = json.loads(resp.read().decode("utf-8", errors="replace"))
                    for row in (sx_data.get("results") or []):
                        if not isinstance(row, dict):
                            continue
                        u = str(row.get("url") or "").strip()
                        t = str(row.get("title") or "").strip()
                        b = str(row.get("content") or row.get("snippet") or "").strip()
                        if t and u:
                            out.append({"title": t, "href": u, "body": b[:600], "source": "searxng_api"})
                    if len(out) >= max_results:
                        return out[:max_results]
            except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError) as exc:
                logger.debug("Web API fallback skipped: %s", exc)

        for api_name in ("brave_search", "tavily", "serper", "exa"):
            spec = self.get_api(api_name)
            if spec is None or not spec.enabled:
                continue
            ok, _ = self._has_credential(spec)
            if not ok:
                continue
            try:
                if api_name == "brave_search":
                    res = self._call_json("brave_search", "/web/search", params={"q": q, "count": max(1, min(max_results, 10))})
                    out.extend(self._extract_generic_search_items(res.get("data"), "brave_api"))
                elif api_name == "tavily":
                    res = self._call_json("tavily", "/search", method="POST", json_body={"query": q, "max_results": max(1, min(max_results, 8))})
                    out.extend(self._extract_generic_search_items(res.get("data"), "tavily_api"))
                elif api_name == "serper":
                    res = self._call_json("serper", "/search", method="POST", json_body={"q": q, "num": max(1, min(max_results, 10))})
                    out.extend(self._extract_generic_search_items(res.get("data"), "serper_api"))
                elif api_name == "exa":
                    res = self._call_json("exa", "/search", method="POST", json_body={"query": q, "numResults": max(1, min(max_results, 8)), "contents": {"text": True}})
                    out.extend(self._extract_generic_search_items(res.get("data"), "exa_api"))
                if len(out) >= max_results:
                    return out[:max_results]
            except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
                continue

        # Also query any custom user-registered search/research APIs
        builtin_handled = {
            "brave_search", "tavily", "serper", "exa", "searxng", "finnhub",
            "github", "wikipedia", "duckduckgo", "open_meteo", "arxiv",
            "pypi", "npm", "huggingface_hub", "hacker_news", "stackexchange",
            "openalex", "pubmed", "frankfurter", "dictionary", "rest_countries",
            "open_library", "usgs_earthquakes", "crates_io", "osv_cve", "crossref",
            "semantic_scholar", "wayback_machine", "reddit_json", "coingecko",
            "nominatim_osm", "spaceflight_news",
        }
        for spec in sorted(self._apis.values(), key=lambda x: x.name):
            if spec.name in builtin_handled or spec.free_builtin or not spec.enabled:
                continue
            if spec.kind not in ("search", "research"):
                continue
            if not self._has_credential(spec)[0]:
                continue
            try:
                res = self._call_json(spec.name, params={"q": q})
                items = self._extract_generic_search_items(res.get("data"), f"api:{spec.name}")
                if not items:
                    res2 = self._call_json(spec.name, "/search", params={"q": q})
                    items = self._extract_generic_search_items(res2.get("data"), f"api:{spec.name}")
                out.extend(items)
                if len(out) >= max_results:
                    return out[:max_results]
            except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
                continue

        return out[:max_results]

    def query_builtin_free_apis(self, query: str, max_results: int = 5) -> list[dict[str, str]]:
        """Query enabled zero-key built-in APIs (OpenMeteo, ArXiv, GitHub) when prompt targets them."""
        q = (query or "").strip()
        if not q:
            return []
        low = q.lower()
        out: list[dict[str, str]] = []

        # 1. OpenMeteo Weather & Geocoding API
        if re.search(r"\b(?:open[- ]?meteo|weather|temperature|forecast|wind\s+speed|precipitation)\b", low):
            spec = self.get_api("open_meteo")
            if spec is not None and spec.enabled:
                loc = ""
                m_q_loc = re.search(
                    r'\b(?:weather|temperature|forecast|wind\s+speed|precipitation)\b[^.?\n]{0,40}?\b(?:in|for|at|of)\s+["“]([^"”]{2,60})["”]',
                    q,
                    re.IGNORECASE,
                )
                if m_q_loc:
                    loc = m_q_loc.group(1).strip()
                m_loc = None if loc else re.search(
                    r"\b(?:weather|temperature|forecast|wind\s+speed|precipitation)\b[^.?\n]{0,40}?\b(?:in|for|at|of)\s+([A-Za-z][A-Za-z\s,.'-]{1,60}?)(?=\s*(?:[?.!\n]|using|via|with|and\s+(?:convert|tell|multiply|check)|$))",
                    q,
                    re.IGNORECASE,
                )
                if not loc and not m_loc:
                    m_loc = re.search(
                        r"(?:\b(?:in|for|at)\s+)([A-Za-z][A-Za-z\s,.'-]{1,60}?)(?=\s*(?:[?.!\n]|,|using|via|with|and\s+(?:convert|tell|multiply|check)|$))",
                        q,
                        re.IGNORECASE,
                    )
                if m_loc:
                    loc = m_loc.group(1).strip(" ,.\"'")
                    loc = re.sub(r"^(?:the\s+)?(?:current\s+)?(?:weather|temperature|forecast)\s+(?:in|for|at)\s+", "", loc, flags=re.IGNORECASE).strip()
                if not loc:
                    m_q = re.search(r'["“]([^"”]{2,60})["”]', q)
                    if m_q:
                        loc = m_q.group(1).strip()
                if loc:
                    try:
                        geo = self._call_json(
                            "open_meteo",
                            "https://geocoding-api.open-meteo.com/v1/search",
                            params={"name": loc, "count": 1, "language": "en", "format": "json"},
                        )
                        gdata = geo.get("data") if isinstance(geo.get("data"), dict) else {}
                        gresults = list(gdata.get("results") or [])
                        if not gresults and "," in loc:
                            city_only, region_hint = [part.strip() for part in loc.split(",", 1)]
                            geo2 = self._call_json(
                                "open_meteo",
                                "https://geocoding-api.open-meteo.com/v1/search",
                                params={"name": city_only, "count": 5, "language": "en", "format": "json"},
                            )
                            cand_list = list((geo2.get("data") or {}).get("results") or []) if isinstance(geo2.get("data"), dict) else []
                            reg_low = region_hint.lower()
                            if reg_low:
                                gresults = [
                                    pl for pl in cand_list
                                    if reg_low in " ".join(
                                        str(pl.get(k) or "").lower()
                                        for k in ("country", "country_code", "admin1", "admin2")
                                    )
                                ]
                            else:
                                gresults = cand_list[:1]
                        if not gresults:
                            return [{
                                "title": f"Location '{loc}' not found",
                                "href": "https://open-meteo.com/",
                                "body": f"Location '{loc}' not found in OpenMeteo geocoding. Do not guess weather data.",
                                "source": "api_error",
                                "direct_error": f"Location '{loc}' not found.",
                            }]
                        place = gresults[0]
                        lat, lon = place.get("latitude"), place.get("longitude")
                        pname = ", ".join(str(x) for x in (place.get("name"), place.get("admin1"), place.get("country")) if x)
                        fc = self._call_json(
                            "open_meteo",
                            "/forecast",
                            params={
                                "latitude": lat,
                                "longitude": lon,
                                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,wind_speed_10m",
                                "timezone": "auto",
                            },
                        )
                        fdata = fc.get("data") if isinstance(fc.get("data"), dict) else {}
                        cur = fdata.get("current") or {}
                        units = fdata.get("current_units") or {}
                        temp_c = cur.get("temperature_2m")
                        temp_str = f"{temp_c}{units.get('temperature_2m', '°C')}"
                        if temp_c is not None and re.search(r"\b(?:fahrenheit|°f|deg\s*f|c\s*(?:to|->)\s*f)\b", low):
                            try:
                                from tools.calculator import calculate, format_result
                                temp_f = format_result(calculate(f"({float(temp_c)} * 9 / 5) + 32"))
                                temp_str = f"{temp_str} ({temp_f}°F)"
                            except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError) as exc:
                                logger.debug("Web API fallback skipped: %s", exc)
                        local_time_raw = cur.get("time")
                        local_time_human = str(local_time_raw or "")
                        try:
                            from datetime import datetime as _dt
                            from zoneinfo import ZoneInfo as _ZI
                            from tools.date_time import format_timezone_clocks
                            if local_time_raw:
                                parsed_lt = _dt.fromisoformat(str(local_time_raw))
                                local_time_human = f"{parsed_lt.strftime('%A, %d %B %Y, %I:%M %p')} ({local_time_raw})"
                            elif fdata.get("timezone"):
                                parsed_lt = _dt.now(_ZI(str(fdata.get("timezone"))))
                                local_time_human = parsed_lt.strftime("%A, %d %B %Y, %I:%M %p %Z")
                            extra_clocks = format_timezone_clocks(q)
                            if len(extra_clocks) > 1:
                                local_time_human += " | Verified Local Clocks (report exact date, weekday, and clock time for each): " + "; ".join(extra_clocks)
                        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError) as exc:
                            logger.debug("Web API fallback skipped: %s", exc)
                        out.append({
                            "title": f"Live Weather for {pname} (Open-Meteo)",
                            "href": f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,wind_speed_10m,precipitation&timezone=auto",
                            "body": (
                                f"Location: {pname} (lat={lat}, lon={lon}, timezone={fdata.get('timezone')}, local_time={local_time_human}). "
                                f"Current temperature: {temp_str}, "
                                f"Wind speed: {cur.get('wind_speed_10m')} {units.get('wind_speed_10m', 'km/h')}, "
                                f"Precipitation: {cur.get('precipitation')} {units.get('precipitation', 'mm')}, "
                                f"Humidity: {cur.get('relative_humidity_2m')}%."
                            ),
                            "source": "open_meteo_api",
                        })
                    except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError) as exc:
                        logger.debug("Web API fallback skipped: %s", exc)

        # 2. ArXiv Research Papers API
        if re.search(r"\b(?:arxiv|preprints?)\b", low) or re.search(r"\bfind\s+(?:\d+\s+)?(?:recent\s+)?papers\b", low):
            spec = self.get_api("arxiv")
            if spec is not None and spec.enabled:
                import xml.etree.ElementTree as ET
                m_exact = re.search(r'["“]([^"”]{4,140})["”]', q)
                search_q = m_exact.group(1).strip() if m_exact else re.sub(
                    r"^(?:(?:use\s+)?arxiv\s+to\s+)?(?:(?:find|search|look\s*up|get|fetch)\s+)?(?:\d+\s+)?(?:recent|latest|exact|real)?\s*(?:arxiv\s+)?(?:papers?|preprints?)\s*(?:titled|about|on|for)?\s*",
                    "",
                    q,
                    flags=re.IGNORECASE,
                ).strip()
                search_q = re.split(
                    r"\s*(?:[.!?]\s+|\s+and\s+(?:summarize|list|give|show|provide)\b|\s+if\s+you\s+cannot\b)",
                    search_q,
                    maxsplit=1,
                    flags=re.IGNORECASE,
                )[0].strip()
                if not m_exact and search_q:
                    kw_parts = [
                        tok for tok in re.findall(r"[A-Za-z0-9_-]+", search_q)
                        if tok.lower() not in {"in", "on", "of", "for", "with", "and", "or", "the", "a", "an", "to", "via", "using"}
                    ]
                    if kw_parts:
                        search_q = " AND ".join(f"all:{tok}" for tok in kw_parts[:6])
                else:
                    search_q = f"all:{search_q}" if search_q else ""
                if search_q:
                    try:
                        res = self._call_json(
                            "arxiv",
                            "",
                            params={
                                "search_query": search_q,
                                "start": 0,
                                "max_results": max(3, min(max_results, 8)),
                                "sortBy": "submittedDate" if (not m_exact and re.search(r"\b(?:newest|latest)\b", low)) else "relevance",
                                "sortOrder": "descending",
                            },
                        )
                        xml_txt = str(res.get("data") or "")
                        root_xml = ET.fromstring(xml_txt)
                        ns = {"a": "http://www.w3.org/2005/Atom"}
                        entries = root_xml.findall("a:entry", ns)
                        arxiv_hits: list[dict[str, str]] = []
                        for ent in entries[:max_results]:
                            title = " ".join((ent.findtext("a:title", default="", namespaces=ns) or "").split())
                            eid = (ent.findtext("a:id", default="", namespaces=ns) or "").strip()
                            pub = (ent.findtext("a:published", default="", namespaces=ns) or "")[:10]
                            summ = " ".join((ent.findtext("a:summary", default="", namespaces=ns) or "").split())[:420]
                            authors = [
                                " ".join((a.findtext("a:name", default="", namespaces=ns) or "").split())
                                for a in ent.findall("a:author", ns)
                            ]
                            auth_str = ", ".join(a for a in authors[:5] if a) or "Unknown"
                            pdf_url = eid.replace("/abs/", "/pdf/") if "/abs/" in eid else eid
                            arxiv_id = eid.rstrip("/").rsplit("/", 1)[-1]
                            if title and eid:
                                arxiv_hits.append({
                                    "title": f"{title} (arXiv:{arxiv_id}, {pub})",
                                    "href": eid,
                                    "body": (
                                        f"arXiv ID: {arxiv_id}. Authors: {auth_str}. Published: {pub}. "
                                        f"PDF URL: {pdf_url}. Abstract URL: {eid}. Abstract: {summ}"
                                    ),
                                    "source": "arxiv_api",
                                })
                        if m_exact:
                            target_low = m_exact.group(1).strip().lower()
                            exact_matches = [h for h in arxiv_hits if target_low in h["title"].lower()]
                            if not exact_matches:
                                return [{
                                    "title": f"arXiv paper '{m_exact.group(1)}' not found",
                                    "href": "https://arxiv.org/",
                                    "body": f"Exact arXiv paper titled '{m_exact.group(1)}' was not found via export.arxiv.org API.",
                                    "source": "api_error",
                                    "direct_error": f"arXiv paper '{m_exact.group(1)}' was not found.",
                                }]
                            arxiv_hits = exact_matches
                        out.extend(arxiv_hits[:max_results])
                    except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError) as exc:
                        logger.debug("Web API fallback skipped: %s", exc)

        # 3. GitHub Public REST API (direct owner/repo OR repo + open issues/PRs search)
        q_gh = re.sub(r"(?:site:\S+|https?://\S+)", " ", q, flags=re.IGNORECASE)
        _ignore_owners = {
            "tcp", "http", "https", "km", "c", "o", "and", "or", "with",
            "africa", "america", "antarctica", "arctic", "asia",
            "atlantic", "australia", "europe", "indian", "pacific", "etc",
        }
        repo_pairs: list[str] = []
        for m_repo in re.finditer(r"\b([A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)/([A-Za-z0-9._-]{1,80})\b", q_gh):
            o, r = m_repo.group(1), m_repo.group(2)
            if o.lower() in _ignore_owners or (o.isdigit() or r.isdigit()):
                continue
            if "-" in (o + r) or "_" in (o + r) or len(r) >= 4:
                pair = f"{o}/{r}"
                if pair not in repo_pairs:
                    repo_pairs.append(pair)
                if len(repo_pairs) >= 2:
                    break

        if re.search(r"\bgithub\b", low) or repo_pairs:
            spec = self.get_api("github")
            if spec is not None and spec.enabled:
                wants_repo_meta = bool(
                    re.search(
                        r"\b(?:github|repo(?:sitory)?|issues?|pull|prs?|language|stars|forks?|license|release|sdk|purpose)\b",
                        low,
                    )
                )
                if repo_pairs and wants_repo_meta:
                    repo_errors: list[dict[str, str]] = []
                    wants_issues = bool(re.search(r"\b(?:issues?|pull|prs?|bug|open)\b", low))
                    for repo_pair in repo_pairs:
                        try:
                            repo_res = self._call_json("github", f"/repos/{repo_pair}")
                            rdata = repo_res.get("data") if isinstance(repo_res.get("data"), dict) else {}
                            desc = str(rdata.get("description") or "").strip()
                            stars = rdata.get("stargazers_count", 0)
                            forks = rdata.get("forks_count", 0)
                            lang = str(rdata.get("language") or "").strip() or "Not specified (multi-language/docs)"
                            branch = str(rdata.get("default_branch") or "").strip()
                            lic_obj = rdata.get("license")
                            lic = str(lic_obj.get("spdx_id") or "").strip() if isinstance(lic_obj, dict) else ""

                            issue_lines: list[str] = []
                            if wants_issues or len(repo_pairs) == 1:
                                try:
                                    issues_res = self._call_json("github", f"/repos/{repo_pair}/issues", params={"state": "open", "per_page": 5})
                                    idata = issues_res.get("data") if isinstance(issues_res.get("data"), list) else []
                                    issue_lines = [
                                        f"#{it.get('number')} ({'PR' if it.get('pull_request') else 'Issue'}): {it.get('title')} ({it.get('html_url')})"
                                        for it in idata[:5] if isinstance(it, dict)
                                    ]
                                except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
                                    issue_lines = []

                            meta_bits = [
                                f"Repository: {repo_pair}",
                                f"Primary language: {lang}",
                                f"Stars: {stars}",
                                f"Forks: {forks}",
                            ]
                            if branch:
                                meta_bits.append(f"Default branch: {branch}")
                            if lic and lic != "NOASSERTION":
                                meta_bits.append(f"License: {lic}")
                            if desc:
                                meta_bits.append(f"Description: {desc}")
                            body_text = ". ".join(meta_bits) + "."
                            if issue_lines:
                                body_text += " Recent open issues/PRs: " + "; ".join(issue_lines)
                            elif wants_issues:
                                body_text += " No open issues/PRs found."

                            out.append({
                                "title": f"{repo_pair} on GitHub (Language: {lang}, Stars: {stars})",
                                "href": str(rdata.get("html_url") or f"https://github.com/{repo_pair}"),
                                "body": body_text,
                                "source": "github_api",
                            })
                        except Exception as exc:
                            if "HTTP 404" in str(exc):
                                repo_errors.append({
                                    "title": f"GitHub repository '{repo_pair}' not found (404)",
                                    "href": f"https://github.com/{repo_pair}",
                                    "body": f"GitHub API returned 404: repository '{repo_pair}' does not exist.",
                                    "source": "api_error",
                                    "direct_error": f"Repository '{repo_pair}' not found on GitHub (404).",
                                })
                    if not out and repo_errors:
                        return repo_errors
                elif "github" in low and not repo_pairs:
                    gh_q = re.sub(r"\b(?:look\s*up|check|search|find|on|github|repository|repo|popular|and|summarize|its|most|recent|open|issues|pull|requests|prs)\b", " ", q, flags=re.IGNORECASE)
                    gh_q = re.sub(r"\s+", " ", gh_q).strip() or "AI agent"
                    try:
                        sres = self._call_json("github", "/search/repositories", params={"q": gh_q, "sort": "stars", "order": "desc", "per_page": 3})
                        items = list((sres.get("data") or {}).get("items") or []) if isinstance(sres.get("data"), dict) else []
                        for idx, repo in enumerate(items[:3]):
                            full = str(repo.get("full_name") or "").strip()
                            hurl = str(repo.get("html_url") or "").strip()
                            stars = repo.get("stargazers_count", 0)
                            lang = str(repo.get("language") or "").strip() or "Not specified"
                            desc = str(repo.get("description") or "").strip()
                            extra = ""
                            if idx == 0 and full and re.search(r"\b(?:issue|issues|pull\s*request|prs?)\b", low):
                                try:
                                    iss = self._call_json("github", f"/repos/{full}/issues", params={"state": "open", "per_page": 5})
                                    ilines = [
                                        f"#{it.get('number')} ({'PR' if it.get('pull_request') else 'Issue'}): {it.get('title')}"
                                        for it in (iss.get("data") or [])[:5] if isinstance(it, dict)
                                    ]
                                    if ilines:
                                        extra = " Open issues/PRs: " + "; ".join(ilines)
                                except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError) as exc:
                                    logger.debug("Web API fallback skipped: %s", exc)
                            if full and hurl:
                                out.append({
                                    "title": f"{full} (GitHub, {lang}, {stars}★)",
                                    "href": hurl,
                                    "body": f"Primary language: {lang}. {desc}.{extra}".strip(),
                                    "source": "github_api",
                                })
                    except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError) as exc:
                        logger.debug("Web API fallback skipped: %s", exc)

        # 4+. Additional zero-key built-in APIs (dev, scholarly, currency, reference, science)
        if not out:
            for helper in (
                self._query_pypi_if_relevant,
                self._query_npm_if_relevant,
                self._query_huggingface_if_relevant,
                self._query_hacker_news_if_relevant,
                self._query_stackexchange_if_relevant,
                self._query_openalex_if_relevant,
                self._query_pubmed_if_relevant,
                self._query_frankfurter_if_relevant,
                self._query_dictionary_if_relevant,
                self._query_rest_countries_if_relevant,
                self._query_open_library_if_relevant,
                self._query_usgs_earthquakes_if_relevant,
                self._query_crates_io_if_relevant,
                self._query_osv_cve_if_relevant,
                self._query_crossref_if_relevant,
                self._query_semantic_scholar_if_relevant,
                self._query_wayback_if_relevant,
                self._query_reddit_if_relevant,
                self._query_coingecko_if_relevant,
                self._query_nominatim_if_relevant,
                self._query_spaceflight_news_if_relevant,
            ):
                hits = helper(q, max_results)
                if hits:
                    out.extend(hits)
                    if len(out) >= max_results:
                        break

        return out[:max_results]

    def _is_builtin_enabled(self, name: str) -> bool:
        spec = self.get_api(name)
        return spec is not None and bool(spec.enabled)

    def _query_pypi_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:pypi|pip\s+package|python\s+package)\b", low):
            return []
        if not self._is_builtin_enabled("pypi"):
            return []
        m = re.search(r"\b(?:(?:pypi|python|pip)\s+package|pypi|package)\s+(?:for\s+|of\s+|named\s+)?([A-Za-z0-9_.-]{2,60})\b", q, re.I)
        if not m:
            m = re.search(r"\b([A-Za-z0-9_.-]{2,60})\s+(?:on\s+)?pypi\b", q, re.I)
        if not m:
            return []
        pkg = m.group(1).strip(" .,:;'\"")
        if pkg.lower() in {"package", "version", "latest", "on", "for", "python", "pip"}:
            return []
        try:
            res = self._call_json("pypi", f"/{quote(pkg)}/json")
            info = (res.get("data") or {}).get("info") or {}
            ver = info.get("version") or "?"
            summ = str(info.get("summary") or "").strip()[:300]
            lic = str(info.get("license") or "").strip()[:60] or "unspecified"
            req_py = str(info.get("requires_python") or "").strip() or "any"
            return [{
                "title": f"PyPI: {info.get('name') or pkg} v{ver}",
                "href": f"https://pypi.org/project/{quote(pkg)}/",
                "body": f"{summ}. License: {lic}. Requires Python: {req_py}.",
                "source": "pypi_api",
            }]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_npm_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:npm|node\s+package|javascript\s+package)\b", low):
            return []
        if not self._is_builtin_enabled("npm"):
            return []
        m = re.search(r"\b(?:(?:npm|node|javascript)\s+package|npm|package)\s+(?:for\s+|of\s+|named\s+)?(@?[A-Za-z0-9_./-]{2,80})\b", q, re.I)
        if not m:
            m = re.search(r"\b(@?[A-Za-z0-9_./-]{2,80})\s+(?:on\s+)?npm\b", q, re.I)
        if not m:
            return []
        pkg = m.group(1).strip(" .,:;'\"")
        if pkg.lower() in {"package", "version", "latest", "on", "for", "node", "npm"}:
            return []
        try:
            res = self._call_json("npm", f"/{quote(pkg, safe='@/')}/latest")
            d = res.get("data") if isinstance(res.get("data"), dict) else {}
            if not d.get("version"):
                return []
            return [{
                "title": f"npm: {d.get('name') or pkg} v{d.get('version')}",
                "href": f"https://www.npmjs.com/package/{quote(pkg, safe='@/')}",
                "body": f"{str(d.get('description') or '')[:300]}. License: {d.get('license') or 'unspecified'}.",
                "source": "npm_api",
            }]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_huggingface_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:hugging\s*face|hf\s+models?|gguf\s+models?)\b", low):
            return []
        if not self._is_builtin_enabled("huggingface_hub"):
            return []
        cleaned = re.sub(r"\b(?:search|find|on|hugging\s*face|hf|models?|hub|top|popular)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip() or "qwen"
        try:
            res = self._call_json("huggingface_hub", "/models", params={"search": cleaned, "sort": "downloads", "direction": -1, "limit": min(max_results, 5)})
            rows = res.get("data") if isinstance(res.get("data"), list) else []
            out: list[dict[str, str]] = []
            for row in rows[:max_results]:
                mid = str(row.get("id") or "").strip()
                if not mid:
                    continue
                dl = row.get("downloads", 0)
                likes = row.get("likes", 0)
                tag = str(row.get("pipeline_tag") or "").strip()
                out.append({
                    "title": f"{mid} (Hugging Face)",
                    "href": f"https://huggingface.co/{mid}",
                    "body": f"Downloads: {dl}, Likes: {likes}" + (f", Task: {tag}" if tag else "") + ".",
                    "source": "huggingface_hub_api",
                })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_hacker_news_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:hacker\s*news|hackernews|hn\s+(?:posts?|threads?|discussions?))\b", low):
            return []
        if not self._is_builtin_enabled("hacker_news"):
            return []
        cleaned = re.sub(r"\b(?:search|find|on|hacker\s*news|hackernews|hn|posts?|discussions?|latest|about)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip() or "AI"
        try:
            res = self._call_json("hacker_news", "/search", params={"query": cleaned, "hitsPerPage": min(max_results, 5), "tags": "story"})
            hits = (res.get("data") or {}).get("hits") or []
            out: list[dict[str, str]] = []
            for h in hits[:max_results]:
                title = str(h.get("title") or "").strip()
                oid = str(h.get("objectID") or "").strip()
                url = str(h.get("url") or (f"https://news.ycombinator.com/item?id={oid}" if oid else "")).strip()
                if title and url:
                    out.append({
                        "title": f"{title} (HN: {h.get('points', 0)} pts)",
                        "href": url,
                        "body": f"Author: {h.get('author') or '?'}, Points: {h.get('points', 0)}, Comments: {h.get('num_comments', 0)}.",
                        "source": "hacker_news_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_stackexchange_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:stack\s*overflow|stackoverflow|stack\s*exchange|stackexchange)\b", low):
            return []
        if not self._is_builtin_enabled("stackexchange"):
            return []
        cleaned = re.sub(r"\b(?:search|find|on|stack\s*overflow|stackoverflow|stack\s*exchange|stackexchange|questions?|answers?)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip() or "python"
        try:
            res = self._call_json("stackexchange", "/search/advanced", params={"order": "desc", "sort": "relevance", "site": "stackoverflow", "q": cleaned, "pagesize": min(max_results, 5)})
            items = (res.get("data") or {}).get("items") or []
            out: list[dict[str, str]] = []
            for it in items[:max_results]:
                title = str(it.get("title") or "").strip()
                link = str(it.get("link") or "").strip()
                if title and link:
                    out.append({
                        "title": f"{title} (Stack Overflow)",
                        "href": link,
                        "body": f"Score: {it.get('score', 0)}, Answers: {it.get('answer_count', 0)}, Answered: {bool(it.get('is_answered'))}.",
                        "source": "stackexchange_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_openalex_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:openalex|scholarly\s+works?|academic\s+papers?|citation\s+count)\b", low):
            return []
        if not self._is_builtin_enabled("openalex"):
            return []
        cleaned = re.sub(r"\b(?:search|find|on|openalex|scholarly\s+works?|academic\s+papers?|citation\s+count|for|about)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip() or q
        try:
            res = self._call_json("openalex", "/works", params={"search": cleaned, "per_page": min(max_results, 5)})
            works = (res.get("data") or {}).get("results") or []
            out: list[dict[str, str]] = []
            for w in works[:max_results]:
                title = str(w.get("title") or "").strip()
                link = str(w.get("doi") or w.get("id") or "").strip()
                if title and link:
                    out.append({
                        "title": f"{title} ({w.get('publication_year') or 'n.d.'})",
                        "href": link,
                        "body": f"Cited by: {w.get('cited_by_count', 0)}. Type: {w.get('type') or 'article'}. URL: {link}",
                        "source": "openalex_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_pubmed_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:pubmed|ncbi|biomedical\s+(?:paper|study|research)|clinical\s+(?:study|trial))\b", low):
            return []
        if not self._is_builtin_enabled("pubmed"):
            return []
        cleaned = re.sub(r"\b(?:search|find|on|pubmed|ncbi|biomedical|clinical|papers?|stud(?:y|ies)|research|about|for)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip() or q
        try:
            sr = self._call_json("pubmed", "/esearch.fcgi", params={"db": "pubmed", "term": cleaned, "retmax": min(max_results, 5), "retmode": "json", "sort": "pub+date"})
            id_list = ((sr.get("data") or {}).get("esearchresult") or {}).get("idlist") or []
            if not id_list:
                return []
            sm = self._call_json("pubmed", "/esummary.fcgi", params={"db": "pubmed", "id": ",".join(str(x) for x in id_list), "retmode": "json"})
            res_map = (sm.get("data") or {}).get("result") or {}
            out: list[dict[str, str]] = []
            for pmid in id_list[:max_results]:
                rec = res_map.get(str(pmid))
                if not isinstance(rec, dict):
                    continue
                title = str(rec.get("title") or "").strip()
                if title:
                    out.append({
                        "title": f"{title} (PubMed {pmid})",
                        "href": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                        "body": f"Source: {rec.get('source') or '-'}, Published: {rec.get('pubdate') or '-'}.",
                        "source": "pubmed_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_frankfurter_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:currency|exchange\s+rate|fx\s+rate|convert)\b", low) and not re.search(r"\b[A-Z]{3}\s+(?:to|in|->)\s+[A-Z]{3}\b", q):
            return []
        if not self._is_builtin_enabled("frankfurter"):
            return []
        m_pair = re.search(r"(?:(\d+(?:\.\d+)?)\s*)?\b([A-Za-z]{3})\s+(?:to|in|into|->)\s+([A-Za-z]{3})\b", q, re.I)
        if not m_pair:
            return []
        amt_str, base_c, quote_c = m_pair.group(1), m_pair.group(2).upper(), m_pair.group(3).upper()
        if base_c in {"THE", "AND", "FOR", "HOW"} or quote_c in {"THE", "AND", "FOR", "HOW"}:
            return []
        try:
            spec = self.get_api("frankfurter")
            is_er_api = bool(spec and "open.er-api.com" in (spec.base_url or ""))
            ep = f"/latest/{base_c}" if is_er_api else f"/rate/{base_c}/{quote_c}"
            res = self._call_json("frankfurter", ep)
            d = res.get("data") if isinstance(res.get("data"), dict) else {}
            rate = d.get("rate")
            if rate is None and isinstance(d.get("rates"), dict):
                rate = d["rates"].get(quote_c)
            if rate is None:
                return []
            conv_note = ""
            if amt_str:
                from tools.calculator import calculate, format_result
                val = format_result(calculate(f"{float(amt_str)} * {float(rate)}"))
                conv_note = f" | {amt_str} {base_c} = {val} {quote_c}"
            ref_url = (
                f"https://open.er-api.com/v6/latest/{base_c}"
                if is_er_api
                else f"https://api.frankfurter.dev/v2/rate/{base_c}/{quote_c}"
            )
            date_label = d.get("date") or d.get("time_last_update_utc") or "latest"
            return [{
                "title": f"FX Rate: 1 {base_c} = {rate} {quote_c} (FX API)",
                "href": ref_url,
                "body": f"Date: {date_label}. Rate: 1 {base_c} = {rate} {quote_c}{conv_note}.",
                "source": "frankfurter_api",
            }]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_dictionary_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        if not self._is_builtin_enabled("dictionary"):
            return []
        m = re.match(r"^\s*(?:define|definition\s+of|dictionary(?:\s+for)?|meaning\s+of\s+(?:the\s+)?word)\s+([A-Za-z-]{2,32})\s*[?.!]*$", q, re.I)
        if not m:
            return []
        word = m.group(1).lower()
        try:
            res = self._call_json("dictionary", f"/{quote(word)}")
            rows = res.get("data") if isinstance(res.get("data"), list) else []
            if not rows or not isinstance(rows[0], dict):
                return []
            entry = rows[0]
            defs: list[str] = []
            for mn in (entry.get("meanings") or [])[:3]:
                pos = mn.get("partOfSpeech") or ""
                for df in (mn.get("definitions") or [])[:2]:
                    if df.get("definition"):
                        defs.append(f"({pos}) {df['definition']}")
            if not defs:
                return []
            return [{
                "title": f"Definition of '{entry.get('word') or word}'",
                "href": f"https://api.dictionaryapi.dev/api/v2/entries/en/{quote(word)}",
                "body": f"Phonetic: {entry.get('phonetic') or '-'}. " + " | ".join(defs[:4]),
                "source": "dictionary_api",
            }]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_rest_countries_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        if not self._is_builtin_enabled("rest_countries"):
            return []
        m = re.search(r"\b(?:capital|population|currency|currencies|languages?|country\s+info)\s+(?:of|for)\s+([A-Za-z][A-Za-z\s-]{1,40})\b", q, re.I)
        if not m:
            return []
        country = m.group(1).strip(" .?!\"'")
        try:
            res = self._call_json("rest_countries", f"/name/{quote(country)}", params={"fields": "name,capital,population,region,currencies,languages"})
            rows = res.get("data") if isinstance(res.get("data"), list) else []
            if not rows or not isinstance(rows[0], dict):
                return []
            c = rows[0]
            cname = (c.get("name") or {}).get("common") or country
            caps = ", ".join(c.get("capital") or []) or "-"
            currs = ", ".join(f"{k} ({v.get('name', k)})" for k, v in (c.get("currencies") or {}).items() if isinstance(v, dict)) or "-"
            langs = ", ".join((c.get("languages") or {}).values()) or "-"
            return [{
                "title": f"Country Info: {cname} (REST Countries)",
                "href": f"https://restcountries.com/v3.1/name/{quote(country)}",
                "body": f"Capital: {caps}. Region: {c.get('region') or '-'}. Population: {c.get('population', '-')}. Currencies: {currs}. Languages: {langs}.",
                "source": "rest_countries_api",
            }]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_open_library_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:open\s*library|isbn|who\s+wrote|book\s+(?:titled|called|about|by))\b", low):
            return []
        if not self._is_builtin_enabled("open_library"):
            return []
        cleaned = re.sub(r"\b(?:open\s*library|search|find|who\s+wrote|book|titled|called|about|isbn)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            return []
        try:
            res = self._call_json("open_library", "/search.json", params={"q": cleaned, "limit": min(max_results, 5)})
            docs = (res.get("data") or {}).get("docs") or []
            out: list[dict[str, str]] = []
            for d in docs[:max_results]:
                title = str(d.get("title") or "").strip()
                key = str(d.get("key") or "").strip()
                if title and key:
                    auths = ", ".join((d.get("author_name") or [])[:3]) or "Unknown"
                    out.append({
                        "title": f"{title} ({d.get('first_publish_year') or 'n.d.'})",
                        "href": f"https://openlibrary.org{key}",
                        "body": f"Author(s): {auths}. Editions: {d.get('edition_count', '-')}.",
                        "source": "open_library_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_usgs_earthquakes_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:earthquakes?|seismic|tremors?|usgs)\b", low):
            return []
        if not self._is_builtin_enabled("usgs_earthquakes"):
            return []
        feed = "/all_hour.geojson" if re.search(r"\b(?:last\s+hour|past\s+hour|recent)\b", low) else "/significant_week.geojson"
        try:
            res = self._call_json("usgs_earthquakes", feed)
            feats = (res.get("data") or {}).get("features") or []
            out: list[dict[str, str]] = []
            for f in feats[:max_results]:
                props = f.get("properties") or {}
                title = str(props.get("title") or "").strip()
                url = str(props.get("url") or "https://earthquake.usgs.gov/").strip()
                if title:
                    out.append({
                        "title": f"{title} (USGS)",
                        "href": url,
                        "body": f"Magnitude: {props.get('mag')}, Place: {props.get('place')}, Tsunami alert: {bool(props.get('tsunami'))}.",
                        "source": "usgs_earthquakes_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_crates_io_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:crates\.io|rust\s+crate|crate\s+[A-Za-z0-9_-]{2,})\b", low):
            return []
        if not self._is_builtin_enabled("crates_io"):
            return []
        cleaned = re.sub(r"\b(?:search|check|find|latest|version|on|of|for|crates\.io|rust|crate)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            return []
        try:
            res = self._call_json("crates_io", "/crates", params={"q": cleaned, "per_page": min(max_results, 4)})
            rows = (res.get("data") or {}).get("crates") or []
            out: list[dict[str, str]] = []
            for c in rows[:max_results]:
                cid = str(c.get("id") or "").strip()
                if cid:
                    out.append({
                        "title": f"crates.io: {cid} v{c.get('max_version') or '?'}",
                        "href": f"https://crates.io/crates/{cid}",
                        "body": f"{str(c.get('description') or '')[:280]}. Downloads: {c.get('downloads', 0)}.",
                        "source": "crates_io_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_osv_cve_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        m_cve = re.search(r"\b((?:CVE|GHSA)-[A-Za-z0-9-]+)\b", q, re.I)
        if not m_cve and not re.search(r"\b(?:osv|vulnerabilit(?:y|ies)|security\s+advisories?)\b", low):
            return []
        if not self._is_builtin_enabled("osv_cve"):
            return []
        try:
            if m_cve:
                vid = m_cve.group(1).upper()
                res = self._call_json("osv_cve", f"/vulns/{vid}")
                d = res.get("data") if isinstance(res.get("data"), dict) else {}
                if not d.get("id"):
                    return []
                return [{
                    "title": f"{d['id']}: {str(d.get('summary') or 'Security Advisory')[:100]}",
                    "href": f"https://osv.dev/vulnerability/{d['id']}",
                    "body": str(d.get("details") or d.get("summary") or "")[:400],
                    "source": "osv_cve_api",
                }]
            m_pkg = re.search(r"\b(?:vulnerabilit(?:y|ies)|osv)\s+(?:in|for|of)\s+(?:(?:pypi|npm|rust|go)\s+)?([A-Za-z0-9_.-]{2,60})\b", q, re.I)
            if not m_pkg:
                return []
            pkg = m_pkg.group(1).strip()
            eco = "npm" if "npm" in low else ("crates.io" if "rust" in low or "crate" in low else "PyPI")
            res = self._call_json("osv_cve", "/query", method="POST", json_body={"package": {"name": pkg, "ecosystem": eco}})
            vulns = (res.get("data") or {}).get("vulns") or []
            return [{
                "title": f"{v.get('id')} ({eco}: {pkg})",
                "href": f"https://osv.dev/vulnerability/{v.get('id')}",
                "body": str(v.get("summary") or v.get("details") or "")[:360],
                "source": "osv_cve_api",
            } for v in vulns[:max_results] if isinstance(v, dict) and v.get("id")]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_crossref_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:crossref|doi\s+for|find\s+doi)\b", low):
            return []
        if not self._is_builtin_enabled("crossref"):
            return []
        cleaned = re.sub(r"\b(?:search|find|lookup|on|crossref|doi|for|about)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            return []
        try:
            res = self._call_json("crossref", "/works", params={"query": cleaned, "rows": min(max_results, 4)})
            items = ((res.get("data") or {}).get("message") or {}).get("items") or []
            out: list[dict[str, str]] = []
            for it in items[:max_results]:
                titles = it.get("title") or []
                title = str(titles[0] if titles else "").strip()
                doi = str(it.get("DOI") or "").strip()
                url = str(it.get("URL") or (f"https://doi.org/{doi}" if doi else "")).strip()
                if title and url:
                    out.append({
                        "title": f"{title} (Crossref DOI)",
                        "href": url,
                        "body": f"DOI: {doi}. Type: {it.get('type') or '-'}. Publisher: {it.get('publisher') or '-'}.",
                        "source": "crossref_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_semantic_scholar_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:semantic\s+scholar|semanticscholar)\b", low):
            return []
        if not self._is_builtin_enabled("semantic_scholar"):
            return []
        cleaned = re.sub(r"\b(?:search|find|on|semantic\s+scholar|semanticscholar|papers?|about|for)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip() or q
        try:
            res = self._call_json("semantic_scholar", "/paper/search", params={"query": cleaned, "limit": min(max_results, 4), "fields": "title,year,citationCount,url"})
            rows = (res.get("data") or {}).get("data") or []
            return [{
                "title": f"{p.get('title')} ({p.get('year') or 'n.d.'}, {p.get('citationCount', 0)} cites)",
                "href": str(p.get("url") or "https://www.semanticscholar.org/"),
                "body": f"Year: {p.get('year') or 'n.d.'}, Citations: {p.get('citationCount', 0)}.",
                "source": "semantic_scholar_api",
            } for p in rows[:max_results] if isinstance(p, dict) and p.get("title")]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_wayback_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        m_u = re.search(r"https?://[^\s<>'\"\)\]\},]+", q, re.I)
        if not m_u or not re.search(r"\b(?:wayback|archive\.org|archived\s+(?:snapshot|copy|version))\b", low):
            return []
        if not self._is_builtin_enabled("wayback_machine"):
            return []
        target = m_u.group(0).rstrip(".,;:!?")
        try:
            res = self._call_json("wayback_machine", "/available", params={"url": target})
            snap = (((res.get("data") or {}).get("archived_snapshots") or {}).get("closest")) or {}
            if not snap.get("available"):
                return [{
                    "title": f"Wayback Machine: no snapshot for {target}",
                    "href": f"https://web.archive.org/web/*/{target}",
                    "body": f"Wayback Machine has no archived snapshot for {target}.",
                    "source": "wayback_machine_api",
                }]
            return [{
                "title": f"Wayback Snapshot ({snap.get('timestamp')}) for {target}",
                "href": str(snap.get("url") or f"https://web.archive.org/web/*/{target}"),
                "body": f"Available: True, Timestamp: {snap.get('timestamp')}, Status: {snap.get('status')}.",
                "source": "wayback_machine_api",
            }]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_reddit_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:reddit|subreddit|r/[A-Za-z0-9_]{2,})\b", low):
            return []
        if not self._is_builtin_enabled("reddit_json"):
            return []
        cleaned = re.sub(r"\b(?:search|find|on|reddit|discussions?|threads?|posts?|about)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip() or "local llm"
        try:
            res = self._call_json("reddit_json", "/search.json", params={"q": cleaned, "limit": min(max_results, 5), "sort": "relevance"})
            children = (((res.get("data") or {}).get("data") or {}).get("children")) or []
            out: list[dict[str, str]] = []
            for ch in children[:max_results]:
                d = (ch or {}).get("data") or {}
                title = str(d.get("title") or "").strip()
                perm = str(d.get("permalink") or "").strip()
                if title and perm:
                    out.append({
                        "title": f"{title} ({d.get('subreddit_name_prefixed') or 'reddit'})",
                        "href": f"https://www.reddit.com{perm}",
                        "body": f"Score: {d.get('score', 0)}, Comments: {d.get('num_comments', 0)}. {str(d.get('selftext') or '')[:220]}".strip(),
                        "source": "reddit_json_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_coingecko_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        coin_map = {
            "bitcoin": "bitcoin", "btc": "bitcoin", "ethereum": "ethereum", "eth": "ethereum",
            "solana": "solana", "sol": "solana", "dogecoin": "dogecoin", "doge": "dogecoin",
            "cardano": "cardano", "ada": "cardano", "ripple": "ripple", "xrp": "ripple",
        }
        matched = sorted({cid for k, cid in coin_map.items() if re.search(rf"\b{k}\b", low)})
        if not matched or not re.search(r"\b(?:price|cost|worth|rate|value|usd|inr|eur|crypto|bitcoin|ethereum|solana|btc|eth)\b", low):
            return []
        if not self._is_builtin_enabled("coingecko"):
            return []
        try:
            ids = ",".join(matched[:4])
            res = self._call_json("coingecko", "/simple/price", params={"ids": ids, "vs_currencies": "usd,inr,eur"})
            d = res.get("data") if isinstance(res.get("data"), dict) else {}
            out: list[dict[str, str]] = []
            for cid in matched[:4]:
                prices = d.get(cid)
                if isinstance(prices, dict) and prices:
                    p_str = ", ".join(f"{k.upper()}: {v}" for k, v in prices.items())
                    out.append({
                        "title": f"{cid.capitalize()} Live Crypto Price (CoinGecko)",
                        "href": f"https://www.coingecko.com/en/coins/{cid}",
                        "body": f"Current {cid} spot prices -> {p_str}.",
                        "source": "coingecko_api",
                    })
            return out
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_nominatim_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:coordinates?|lat\s*lon|latitude|longitude|geocode|openstreetmap|nominatim)\b", low):
            return []
        if not self._is_builtin_enabled("nominatim_osm"):
            return []
        cleaned = re.sub(r"\b(?:coordinates?|lat\s*lon|latitude|longitude|geocode|openstreetmap|nominatim|find|what\s+are|the|of|for)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            return []
        try:
            spec = self.get_api("nominatim_osm")
            use_photon = bool(spec and "photon.komoot.io" in (spec.base_url or ""))
            if use_photon:
                res = self._call_json("nominatim_osm", "/", params={"q": cleaned, "limit": min(max_results, 3)})
                feats = (res.get("data") or {}).get("features") if isinstance(res.get("data"), dict) else None
                if isinstance(feats, list):
                    out_geo: list[dict[str, str]] = []
                    for f in feats[:max_results]:
                        if not isinstance(f, dict):
                            continue
                        coords = ((f.get("geometry") or {}).get("coordinates")) or []
                        props = f.get("properties") or {}
                        if len(coords) < 2:
                            continue
                        lon, lat = coords[0], coords[1]
                        label = ", ".join(
                            str(props[k]) for k in ("name", "city", "state", "country") if props.get(k)
                        ) or cleaned
                        out_geo.append({
                            "title": f"{label} (OSM)",
                            "href": f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}",
                            "body": f"Latitude: {lat}, Longitude: {lon}, Type: {props.get('osm_value') or props.get('type') or '-'}.",
                            "source": "nominatim_osm_api",
                        })
                    return out_geo
            res = self._call_json("nominatim_osm", "/search", params={"q": cleaned, "format": "json", "limit": min(max_results, 3)})
            rows = res.get("data") if isinstance(res.get("data"), list) else []
            return [{
                "title": f"{r.get('display_name')} (OSM)",
                "href": f"https://www.openstreetmap.org/?mlat={r.get('lat')}&mlon={r.get('lon')}",
                "body": f"Latitude: {r.get('lat')}, Longitude: {r.get('lon')}, Type: {r.get('type') or '-'}.",
                "source": "nominatim_osm_api",
            } for r in rows[:max_results] if isinstance(r, dict) and r.get("lat")]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

    def _query_spaceflight_news_if_relevant(self, q: str, max_results: int = 5) -> list[dict[str, str]]:
        low = q.lower()
        if not re.search(r"\b(?:spaceflight|rocket\s+launch(?:es)?|spacex\s+news|nasa\s+launch|isro\s+launch)\b", low):
            return []
        if not self._is_builtin_enabled("spaceflight_news"):
            return []
        cleaned = re.sub(r"\b(?:latest|recent|spaceflight|news|about|on|articles?)\b", " ", q, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        try:
            params: dict[str, Any] = {"limit": min(max_results, 4)}
            if cleaned:
                params["search"] = cleaned
            res = self._call_json("spaceflight_news", "/articles/", params=params)
            rows = (res.get("data") or {}).get("results") or []
            return [{
                "title": f"{a.get('title')} ({a.get('news_site') or 'Spaceflight'})",
                "href": str(a.get("url") or "https://www.spaceflightnewsapi.net/"),
                "body": f"Published: {str(a.get('published_at') or '')[:10]}. {str(a.get('summary') or '')[:260]}",
                "source": "spaceflight_news_api",
            } for a in rows[:max_results] if isinstance(a, dict) and a.get("title")]
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, json.JSONDecodeError):
            return []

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
