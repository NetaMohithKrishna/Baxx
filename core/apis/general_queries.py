"""Zero-key currency, dictionary, reference, geo, and news API query helpers."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote


class _GeneralQueriesMixin:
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
