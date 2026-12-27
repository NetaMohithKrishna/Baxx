"""Zero-key developer, package, paper, and CVE API query helpers."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote


class _DevQueriesMixin:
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
