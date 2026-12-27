"""DOM snapshot, CAPTCHA detection, rendered fetch, vault login, and surf extraction."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.integration.security import validate_public_url

from .models import _CAPTCHA_MARKERS, CaptchaChallengeError

logger = logging.getLogger(__name__)


class _ExtractionMixin:
    @staticmethod
    def _compute_dom_hash(snap: dict[str, Any]) -> str:
        url = str(snap.get("url") or "")
        title = str(snap.get("title") or "")
        refs = snap.get("refs") or []
        ref_sig = "|".join(
            f"{r.get('ref')}:{r.get('tag')}:{r.get('label')}:{r.get('href')}"
            for r in refs[:20]
            if isinstance(r, dict)
        )
        txt = str(snap.get("text") or "")[:800]
        raw = f"{url}\n{title}\n{ref_sig}\n{txt}"
        return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]

    @staticmethod
    def _extract_dom_snapshot(page: Any, max_elements: int = 45) -> dict[str, Any]:
        snap = page.evaluate(
            """(limit) => {
              const title = document.title || "";
              const url = window.location.href || "";
              const mainEl = document.querySelector("main, article") || document.body;
              const bodyHtml = (mainEl ? mainEl.innerHTML : "") || "";
              const bodyText = (document.body ? document.body.innerText : "") || "";
              const hEl = document.querySelector("h1, h2");
              const heading = hEl ? (hEl.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 120) : "";
              const selectors = "a[href], button, input, select, textarea, [role='button'], [role='link'], [role='tab'], [role='textbox'], [role='searchbox']";
              const nodes = Array.from(document.querySelectorAll(selectors));
              const sensitiveRe = /\\b(pass(word|wd)?|pin|otp|token|secret|api[_-]?key|cvv|card|ssn)\\b/i;
              const refs = [];
              let idx = 0;
              for (const el of nodes) {
                if (refs.length >= limit) break;
                const r = el.getBoundingClientRect();
                if (r.width === 0 && r.height === 0) continue;
                idx += 1;
                const refId = "e" + idx;
                try { el.setAttribute("data-baxx-ref", refId); } catch (e) {}
                const tag = el.tagName.toLowerCase();
                const role = el.getAttribute("role") || "";
                const type = el.getAttribute("type") || "";
                const aria = el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.getAttribute("title") || "";
                const fieldMeta = ((el.name || "") + " " + (el.id || "") + " " + aria).toLowerCase();
                const isSecret = type.toLowerCase() === "password" || sensitiveRe.test(fieldMeta);
                const rawVal = typeof el.value === "string" ? el.value : "";
                const valPreview = isSecret ? (rawVal ? "[REDACTED]" : "") : rawVal.replace(/\\s+/g, " ").trim().slice(0, 40);
                const rawLabel = isSecret ? (el.innerText || aria || "") : (el.innerText || aria || valPreview || "");
                const label = rawLabel.replace(/\\s+/g, " ").trim().slice(0, 70);
                const href = tag === "a" ? (el.getAttribute("href") || "").slice(0, 120) : "";
                const disabled = Boolean(el.disabled || el.getAttribute("aria-disabled") === "true");
                const checked = typeof el.checked === "boolean" ? el.checked : null;
                refs.push({
                  ref: refId,
                  tag,
                  role,
                  type,
                  label,
                  href,
                  disabled,
                  checked,
                  value_preview: valPreview,
                });
              }
              return { title, url, heading, text: bodyText.slice(0, 4500), html: bodyHtml.slice(0, 60000), refs };
            }""",
            max_elements,
        )
        if not isinstance(snap, dict):
            snap = {"title": "", "url": "", "text": "", "refs": []}
        raw_html = str(snap.pop("html", "") or "")
        plain_txt = str(snap.get("text") or "")
        if raw_html:
            try:
                from core.research.fetcher import html_to_markdown
                md = html_to_markdown(raw_html)
                if md and len(md) >= min(40, len(plain_txt)):
                    snap["markdown"] = md[:5000]
                    snap["text"] = md[:5000]
            except (ImportError, OSError, ValueError, RuntimeError) as exc:
                logger.debug("HTML->Markdown upgrade skipped: %s", exc)
        snap["dom_hash"] = _ExtractionMixin._compute_dom_hash(snap)
        return snap

    @staticmethod
    def _has_captcha_gate(title: str, text: str) -> bool:
        hay = (title + " " + text[:1500]).lower()
        return any(m in hay for m in _CAPTCHA_MARKERS)

    def surf_and_extract_result(
        self,
        url: str,
        *,
        query: str = "",
        max_pages: int = 3,
        timeout_ms: int = 18000,
        use_storage_state: bool = False,
    ):
        """Typed ToolResult wrapper around `surf_and_extract()` with retryable & gate classification."""
        from core.result import ToolResult

        try:
            data = self.surf_and_extract(
                url,
                query=query,
                max_pages=max_pages,
                timeout_ms=timeout_ms,
                use_storage_state=use_storage_state,
            )
            return ToolResult.success(data, gate_decision="allow")
        except PermissionError as exc:
            return ToolResult.failure("POLICY_DENIED", str(exc), retryable=False, gate_decision="deny")
        except ValueError as exc:
            return ToolResult.failure("INVALID_ARGS", str(exc), retryable=False)
        except TimeoutError as exc:
            return ToolResult.failure("TIMEOUT", str(exc), retryable=True)
        except (RuntimeError, OSError) as exc:
            return ToolResult.failure("BROWSER_ERROR", str(exc), retryable=True)

    def fetch_rendered(
        self,
        url: str,
        *,
        allow_local_ports: set[int] | None = None,
        timeout_ms: int = 20000,
    ) -> dict[str, Any]:
        """Render a JS page inside the isolated Baxx browser profile and extract text + refs."""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not (host in ("127.0.0.1", "localhost") and allow_local_ports and port in allow_local_ports):
            url = validate_public_url(url)

        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.fetch_rendered",
                f"Playwright {engine} opening {url}",
                why="Rendering JS page in isolated warm browser profile (--disable-gpu)",
                details={"url": url, "engine": engine, "headless": True},
            )
            state_before = self._load_effective_storage_state()

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw: dict[str, Any] = {}
                if state_before:
                    ctx_kw["storage_state"] = state_before
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context, allow_local_ports=allow_local_ports)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=4000)
                    snap = self._extract_dom_snapshot(page)
                    captcha = self._has_captcha_gate(snap.get("title", ""), snap.get("text", ""))
                    emit_trace_step(
                        "browser",
                        "core/browser.py:BrowserProfileManager._extract_dom_snapshot",
                        ("CAPTCHA detected — stopping" if captcha else f"Extracted DOM ({len(snap.get('text', ''))} chars, {len(snap.get('refs', []))} refs)"),
                        why=("Human verification gate present; pausing instead of bypassing" if captcha else "Captured rendered DOM text and interactive link refs"),
                        details={"url": snap.get("url", url), "title": snap.get("title", ""), "captcha_blocked": captcha, "refs": len(snap.get("refs", [])), "engine": _eng},
                    )
                    if not captcha:
                        with suppress(Exception):
                            self._save_effective_storage_state(context.storage_state())
                    return {
                        "ok": not captcha,
                        "captcha_blocked": captcha,
                        "engine": _eng,
                        "title": snap.get("title", ""),
                        "url": snap.get("url", url),
                        "text": snap.get("text", ""),
                        "refs": snap.get("refs", []),
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_headless_browser(_task)

    def login_with_vault(self, vault_entry_name: str, target_url: str | None = None) -> dict[str, Any]:
        """Brokered deterministic login using SecretVault credentials strictly on pinned origin."""
        if self.secret_vault is None or not self.secret_vault.is_unlocked():
            raise PermissionError("SecretVault is locked; unlock it via `/vault unlock` before brokered login.")

        sec = self.secret_vault.get_secret_internal(vault_entry_name)
        if sec.get("kind") != "login":
            raise ValueError(f"Vault entry {vault_entry_name!r} is kind={sec.get('kind')!r}, expected 'login'.")

        url = validate_public_url(target_url or sec.get("url") or "")
        target_host = (urlparse(url).hostname or "").lower()
        pinned = sec.get("pinned_hosts") or []
        if not pinned or not any(target_host == h or target_host.endswith("." + h) for h in pinned):
            raise PermissionError(
                f"Blocked credential fill: {target_host!r} is not in vault entry's pinned hosts {pinned}."
            )

        fields = sec.get("secret_fields") or {}
        username = str(sec.get("username") or fields.get("username") or "").strip()
        password = str(fields.get("password") or "")
        if not username or not password:
            raise ValueError(f"Vault entry {vault_entry_name!r} is missing username or password.")

        with self._lock:
            self._require_ready_browser()
            state_before = self._load_effective_storage_state()

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw = {"storage_state": state_before} if state_before else {}
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=25000)
                    snap_pre = self._extract_dom_snapshot(page)
                    if self._has_captcha_gate(snap_pre.get("title", ""), snap_pre.get("text", "")):
                        return {"ok": False, "captcha_blocked": True, "engine": _eng, "url": page.url, "message": "Human verification/CAPTCHA required."}

                    user_loc = page.locator("input[type='email'], input[type='text'], input[name*='user' i], input[name*='login' i]").first
                    pwd_loc = page.locator("input[type='password']").first
                    user_loc.fill(username, timeout=5000)
                    pwd_loc.fill(password, timeout=5000)
                    pwd_loc.press("Enter")
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=6000)
                    snap_post = self._extract_dom_snapshot(page)
                    captcha_post = self._has_captcha_gate(snap_post.get("title", ""), snap_post.get("text", ""))
                    if not captcha_post:
                        self._save_effective_storage_state(context.storage_state())
                    return {
                        "ok": not captcha_post,
                        "captcha_blocked": captcha_post,
                        "engine": _eng,
                        "url": snap_post.get("url", page.url),
                        "title": snap_post.get("title", ""),
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_headless_browser(_task)

    def search_via_browser(
        self,
        query: str,
        *,
        max_results: int = 5,
        timeout_ms: int = 18000,
    ) -> dict[str, Any]:
        """Search the web using headless Playwright Chromium in Baxx's isolated profile."""
        from urllib.parse import parse_qs, quote_plus, unquote

        q = (query or "").strip()
        if not q:
            return {"ok": True, "captcha_blocked": False, "results": []}

        search_url = validate_public_url(f"https://html.duckduckgo.com/html/?q={quote_plus(q)}")
        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
            use_headless = not (getattr(self, "_watch_mode", "auto") == "visible" and has_display)
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.search_via_browser",
                f"Browser searching via {engine} ({'headless' if use_headless else 'visible'}): {q}",
                why=(
                    "Navigating isolated warm headless browser to search engine page"
                    if use_headless
                    else "Navigating visible AI browser window (watch_mode=visible) to search engine page"
                ),
                details={"query": q, "url": search_url, "engine": engine, "headless": use_headless},
            )
            state_before = self._load_effective_storage_state()

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw: dict[str, Any] = {}
                if state_before:
                    ctx_kw["storage_state"] = state_before
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context)
                    page = context.new_page()
                    page.goto(search_url, wait_until="domcontentloaded", timeout=timeout_ms)
                    snap = self._extract_dom_snapshot(page, max_elements=60)
                    title = str(snap.get("title") or "")
                    text = str(snap.get("text") or "")
                    if self._has_captcha_gate(title, text):
                        return {
                            "ok": False,
                            "captcha_blocked": True,
                            "engine": _eng,
                            "url": str(snap.get("url") or search_url),
                            "title": title,
                            "results": [],
                        }

                    raw_items = page.evaluate(
                        """(limit) => {
                          const out = [];
                          const links = document.querySelectorAll("a.result__a, a.result-link, .web-result a[href]");
                          for (const a of links) {
                            if (out.length >= limit) break;
                            const href = a.getAttribute("href") || "";
                            const t = (a.innerText || "").replace(/\\s+/g, " ").trim();
                            if (!t || !href) continue;
                            const card = a.closest(".result, .web-result, tr") || a.parentElement;
                            const snipEl = card ? card.querySelector(".result__snippet, .result-snippet") : null;
                            const body = snipEl ? (snipEl.innerText || "").replace(/\\s+/g, " ").trim() : "";
                            out.push({ title: t, href, body });
                          }
                          return out;
                        }""",
                        max(5, int(max_results) * 2),
                    )
                    results: list[dict[str, str]] = []
                    seen: set[str] = set()
                    for item in (raw_items or []):
                        href = str(item.get("href") or "").strip()
                        if href.startswith("//"):
                            href = "https:" + href
                        elif href.startswith("/"):
                            href = "https://html.duckduckgo.com" + href
                        parsed = urlparse(href)
                        if "duckduckgo.com" in (parsed.hostname or "").lower() and parsed.path.startswith("/l/"):
                            uddg = (parse_qs(parsed.query).get("uddg") or [""])[0]
                            if uddg:
                                href = unquote(uddg)
                        try:
                            safe = validate_public_url(href)
                        except (PermissionError, ValueError):
                            continue
                        key = safe.lower().rstrip("/")
                        if key in seen:
                            continue
                        seen.add(key)
                        results.append({
                            "title": str(item.get("title") or safe)[:200],
                            "href": safe,
                            "body": str(item.get("body") or "")[:400],
                            "source": "browser_search",
                        })
                        if len(results) >= max_results:
                            break
                    with suppress(Exception):
                        self._save_effective_storage_state(context.storage_state())
                    emit_trace_step(
                        "browser",
                        "core/browser.py:BrowserProfileManager.search_via_browser",
                        f"Extracted {len(results)} search link(s)",
                        why="Parsed & SSRF-validated search result anchors in browser DOM",
                        details={"query": q, "urls": [r["href"] for r in results], "engine": _eng},
                    )
                    return {"ok": True, "captcha_blocked": False, "engine": _eng, "url": str(snap.get("url") or search_url), "results": results}
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_browser(_task, headless=use_headless)

    def surf_and_extract(
        self,
        url: str,
        *,
        query: str = "",
        max_pages: int = 3,
        timeout_ms: int = 18000,
        use_storage_state: bool = False,
    ) -> dict[str, Any]:
        """Visit a URL in headless Chromium, extract content, follow top relevant links, and pause on CAPTCHA.

        Defaults to an ephemeral, cookie-free browser context (`use_storage_state=False`)
        so third-party sites never receive stored session cookies unless explicitly opted in.
        """
        from urllib.parse import urljoin

        start_url = validate_public_url(url)
        if self.tool_gate is not None and callable(getattr(self.tool_gate, "authorize_policy", None)):
            allowed, reason = self.tool_gate.authorize_policy(
                "browser",
                detail=f"surf_and_extract {start_url}",
            )
            if not allowed and getattr(self.tool_gate, "mode", "enforce") == "enforce":
                raise PermissionError(f"Browser surf blocked by ToolGate: {reason}")
        q_terms = {t for t in re.findall(r"[A-Za-z0-9_]{3,}", (query or "").lower())}
        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.surf_and_extract",
                f"Starting multi-page {engine} browser surf at {start_url}",
                why="Visiting target URL and scoring relevant links in isolated ephemeral browser context" if not use_storage_state else "Visiting target URL with explicit session storage_state",
                details={"start_url": start_url, "query": query, "max_pages": max_pages, "engine": engine, "use_storage_state": bool(use_storage_state)},
            )
            state_before = self._load_effective_storage_state() if use_storage_state else None

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw = {"storage_state": state_before} if state_before else {}
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context)
                    page = context.new_page()

                    pages_out: list[dict[str, Any]] = []
                    visited: set[str] = set()
                    queue: list[str] = [start_url]
                    partial_captcha_url = ""

                    while queue and len(pages_out) < max(1, min(int(max_pages), 5)):
                        cur = queue.pop(0)
                        norm_cur = cur.lower().rstrip("/")
                        if norm_cur in visited:
                            continue
                        visited.add(norm_cur)
                        try:
                            safe_cur = validate_public_url(cur)
                        except (PermissionError, ValueError):
                            continue
                        page.goto(safe_cur, wait_until="domcontentloaded", timeout=timeout_ms)
                        with suppress(Exception):
                            page.wait_for_load_state("networkidle", timeout=3500)
                        snap = self._extract_dom_snapshot(page, max_elements=50)
                        title = str(snap.get("title") or "")
                        text = str(snap.get("text") or "")
                        final_u = str(snap.get("url") or safe_cur)
                        if self._has_captcha_gate(title, text):
                            emit_trace_step(
                                "browser",
                                "core/browser.py:BrowserProfileManager.surf_and_extract",
                                f"CAPTCHA gate encountered at {final_u}",
                                why="Stopping automated surfing to ask user to verify human check",
                                details={"url": final_u, "title": title, "engine": _eng},
                            )
                            if not pages_out:
                                return {
                                    "ok": False,
                                    "captcha_blocked": True,
                                    "engine": _eng,
                                    "url": final_u,
                                    "title": title,
                                    "pages": [],
                                }
                            partial_captcha_url = final_u
                            break
                        emit_trace_step(
                            "browser",
                            "core/browser.py:BrowserProfileManager.surf_and_extract",
                            f"Surfed page {len(pages_out) + 1}: {final_u}",
                            why="Extracted rendered DOM text & clickable refs",
                            details={"url": final_u, "title": title, "chars": len(text), "refs": len(snap.get("refs") or []), "engine": _eng},
                        )
                        pages_out.append({
                            "url": final_u,
                            "title": title,
                            "text": text,
                            "refs": snap.get("refs") or [],
                        })

                        if len(pages_out) >= max_pages:
                            break
                        scored_links: list[tuple[int, str]] = []
                        cur_host = (urlparse(final_u).hostname or "").lower()
                        for ref in (snap.get("refs") or []):
                            if ref.get("tag") != "a":
                                continue
                            raw_href = str(ref.get("href") or "").strip()
                            if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:")):
                                continue
                            cand_u = urljoin(final_u, raw_href)
                            try:
                                safe_cand = validate_public_url(cand_u)
                            except (PermissionError, ValueError):
                                continue
                            if safe_cand.lower().rstrip("/") in visited or safe_cand in queue:
                                continue
                            lbl = str(ref.get("label") or "").lower()
                            score = sum(2 for tok in q_terms if tok in lbl or tok in safe_cand.lower())
                            if (urlparse(safe_cand).hostname or "").lower() == cur_host:
                                score += 1
                            scored_links.append((score, safe_cand))
                        scored_links.sort(key=lambda pair: pair[0], reverse=True)
                        for _, link_u in scored_links[:2]:
                            queue.append(link_u)

                    with suppress(Exception):
                        self._save_effective_storage_state(context.storage_state())
                    return {
                        "ok": bool(pages_out),
                        "captcha_blocked": False,
                        "partial_captcha_url": partial_captcha_url,
                        "engine": _eng,
                        "url": pages_out[0]["url"] if pages_out else start_url,
                        "title": pages_out[0]["title"] if pages_out else "",
                        "pages": pages_out,
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_headless_browser(_task)
