"""Keyed search, finance, and built-in free API orchestrator mixin."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request

logger = logging.getLogger(__name__)


class _SearchQueriesMixin:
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
                if loc:
                    loc = re.sub(
                        r"\s+(?:right\s+now|now|today|tonight|tomorrow|currently|live|please|this\s+(?:morning|afternoon|evening|week|weekend))\s*$",
                        "",
                        loc,
                        flags=re.IGNORECASE,
                    ).strip(" ,.\"'")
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
                        if not gresults and " " in loc and "," not in loc:
                            trimmed_loc = loc.rsplit(" ", 1)[0].strip()
                            if len(trimmed_loc) >= 2:
                                geo_fb = self._call_json(
                                    "open_meteo",
                                    "https://geocoding-api.open-meteo.com/v1/search",
                                    params={"name": trimmed_loc, "count": 1, "language": "en", "format": "json"},
                                )
                                gfb_data = geo_fb.get("data") if isinstance(geo_fb.get("data"), dict) else {}
                                gresults = list(gfb_data.get("results") or [])
                                if gresults:
                                    loc = trimmed_loc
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
