"""Keyed/generic web API search and finance query mixin."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, quote_plus, urlparse
from urllib.request import Request

logger = logging.getLogger(__name__)


class _SearchKeyedMixin:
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

