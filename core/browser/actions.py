"""Interactive Playwright action execution and Comet-Lite DOM-ref loop."""

from __future__ import annotations

import logging
import os
import re
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.integration.security import validate_public_url

from .models import _SENSITIVE_ACTION_RE, BrowserApprovalNeededError, CaptchaChallengeError

logger = logging.getLogger(__name__)


class _ActionsMixin:
    def _run_with_browser(self, fn: Any, *, headless: bool = True) -> Any:
        """Run fn(browser, engine) in warm headless pool or in a dedicated visible browser session."""
        if headless:
            return self._run_with_headless_browser(fn)
        from playwright.sync_api import sync_playwright
        engine = self._get_automated_engine()
        with sync_playwright() as p:
            try:
                browser = self._launch_engine_browser(p, engine, headless=False)
                active_engine = engine
            except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
                logger.debug("Playwright engine %s launch failed: %s", engine, exc)
                if engine == "firefox":
                    active_engine = "chromium"
                    self._fallback_engine = "chromium"
                    browser = self._launch_engine_browser(p, "chromium", headless=False)
                else:
                    raise
            try:
                return fn(browser, active_engine)
            finally:
                with suppress(Exception):
                    browser.close()

    @staticmethod
    def _resolve_target_locator(page: Any, step: dict[str, Any]) -> tuple[Any, str]:
        ref = str(step.get("ref") or "").strip()
        sel = str(step.get("selector") or "").strip()
        lbl = str(step.get("label") or step.get("name") or "").strip()
        txt = str(step.get("text") or "").strip()
        if ref:
            return page.locator(f'[data-baxx-ref="{ref}"]').first, ref
        if sel:
            return page.locator(sel).first, sel
        if lbl:
            return page.get_by_label(lbl, exact=False).first, lbl
        if txt:
            return page.get_by_text(txt, exact=False).first, txt
        return None, ""

    def _execute_action_steps(
        self,
        page: Any,
        steps: list[dict[str, Any]],
        *,
        allow_local_ports: set[int] | None = None,
        allow_submit: bool = False,
        timeout_ms: int = 18000,
        ref_map: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        executed: list[dict[str, Any]] = []
        rmap = ref_map or {}
        for step in steps:
            if not isinstance(step, dict):
                continue
            act = str(step.get("action") or "").strip().lower()
            ref = str(step.get("ref") or "").strip()
            sel = str(step.get("selector") or "").strip()
            txt = str(step.get("text") or step.get("label") or step.get("name") or "").strip()
            ref_info = rmap.get(ref) or {}
            meta_hay = " ".join([
                act,
                sel,
                txt,
                str(ref_info.get("type") or ""),
                str(ref_info.get("label") or ""),
                str(ref_info.get("href") or ""),
                str(ref_info.get("role") or ""),
            ])

            if act == "goto":
                target_u = str(step.get("url") or "").strip()
                tp = urlparse(target_u)
                th = (tp.hostname or "").lower()
                tport = tp.port or (443 if tp.scheme == "https" else 80)
                if not (th in ("127.0.0.1", "localhost") and allow_local_ports and tport in allow_local_ports):
                    target_u = validate_public_url(target_u)
                page.goto(target_u, wait_until="domcontentloaded", timeout=timeout_ms)
                with suppress(Exception):
                    page.wait_for_load_state("networkidle", timeout=2500)
                executed.append({"action": "goto", "url": target_u})
            elif act == "fill":
                loc, target_desc = self._resolve_target_locator(page, step)
                val = str(step.get("value") or "")
                if loc is not None:
                    try:
                        loc.fill(val)
                        executed.append({"action": "fill", "target": target_desc})
                    except Exception as exc:
                        if "not an <input>" in str(exc) or "not editable" in str(exc).lower():
                            executed.append({"action": "fill_skipped", "target": target_desc, "reason": "non_editable_element"})
                        else:
                            raise
            elif act == "select":
                loc, target_desc = self._resolve_target_locator(page, step)
                val = str(step.get("value") or "")
                if loc is not None:
                    loc.select_option(val)
                    executed.append({"action": "select", "target": target_desc})
            elif act == "check":
                loc, target_desc = self._resolve_target_locator(page, step)
                if loc is not None:
                    loc.check()
                    executed.append({"action": "check", "target": target_desc})
            elif act == "press_enter":
                loc, target_desc = self._resolve_target_locator(page, step)
                if loc is not None:
                    loc.press("Enter")
                elif hasattr(page, "keyboard"):
                    page.keyboard.press("Enter")
                with suppress(Exception):
                    page.wait_for_load_state("networkidle", timeout=2500)
                executed.append({"action": "press_enter", "target": target_desc or "Enter"})
            elif act == "scroll":
                direction = str(step.get("direction") or "down").strip().lower()
                delta = -650 if direction == "up" else 650
                with suppress(Exception):
                    page.evaluate(f"() => window.scrollBy(0, {delta})")
                executed.append({"action": "scroll", "direction": direction})
            elif act in ("click", "submit"):
                is_submit_target = (
                    act == "submit"
                    or str(ref_info.get("type") or "").lower() == "submit"
                    or bool(_SENSITIVE_ACTION_RE.search(meta_hay))
                )
                if is_submit_target and not allow_submit:
                    cur_u = ""
                    with suppress(Exception):
                        cur_u = str(page.url or "")
                    target_desc = txt or sel or str(ref_info.get("label") or "") or ref or act
                    raise BrowserApprovalNeededError(
                        f"Form submission / sensitive action ({target_desc}) blocked unless confirmed via ToolGate.",
                        url=cur_u,
                        action_summary=f"{act}:{target_desc}",
                    )
                loc, target_desc = self._resolve_target_locator(page, step)
                if loc is not None:
                    loc.click(timeout=timeout_ms)
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=3000)
                    executed.append({"action": act, "target": target_desc})
        return executed

    def run_actions(
        self,
        url: str,
        actions: list[dict[str, Any]],
        *,
        allow_local_ports: set[int] | None = None,
        allow_submit: bool = False,
        timeout_ms: int = 18000,
    ) -> dict[str, Any]:
        """Execute bounded, SSRF-checked Playwright steps (click/fill/select/check; submit gated)."""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not (host in ("127.0.0.1", "localhost") and allow_local_ports and port in allow_local_ports):
            url = validate_public_url(url)

        steps = list(actions or [])[:8]
        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.run_actions",
                f"Interactive {engine} browser session at {url} ({len(steps)} action(s))",
                why="Executing explicit multi-step browser actions in isolated warm profile",
                details={"url": url, "actions_count": len(steps), "allow_submit": allow_submit, "engine": engine},
            )
            state_before = self._load_effective_storage_state()

            def _task(browser: Any, _eng: str) -> dict[str, Any]:
                ctx_kw = {"storage_state": state_before} if state_before else {}
                context = browser.new_context(**ctx_kw)
                try:
                    self._attach_ssrf_guard(context, allow_local_ports=allow_local_ports)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=3500)

                    pre_snap = self._extract_dom_snapshot(page, max_elements=50)
                    ref_map = {
                        str(r.get("ref")): r
                        for r in (pre_snap.get("refs") or [])
                        if isinstance(r, dict) and r.get("ref")
                    }
                    executed = self._execute_action_steps(
                        page,
                        steps,
                        allow_local_ports=allow_local_ports,
                        allow_submit=allow_submit,
                        timeout_ms=timeout_ms,
                        ref_map=ref_map,
                    )

                    snap = self._extract_dom_snapshot(page, max_elements=50)
                    captcha = self._has_captcha_gate(snap.get("title", ""), snap.get("text", ""))
                    if not captcha:
                        with suppress(Exception):
                            self._save_effective_storage_state(context.storage_state())
                    return {
                        "ok": not captcha,
                        "captcha_blocked": captcha,
                        "engine": _eng,
                        "url": snap.get("url", url),
                        "title": snap.get("title", ""),
                        "text": snap.get("text", ""),
                        "markdown": snap.get("markdown", snap.get("text", "")),
                        "refs": snap.get("refs") or [],
                        "steps_executed": executed,
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_headless_browser(_task)

    def run_interactive_session(
        self,
        url: str,
        step_planner_cb: Any,
        *,
        max_steps: int = 5,
        allow_local_ports: set[int] | None = None,
        allow_submit: bool = False,
        headless: bool | None = None,
        timeout_ms: int = 18000,
    ) -> dict[str, Any]:
        """Run a stateful single-session Comet-Lite observe -> batch-act loop inside Playwright."""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not (host in ("127.0.0.1", "localhost") and allow_local_ports and port in allow_local_ports):
            url = validate_public_url(url)

        capped_steps = max(1, min(int(max_steps or 5), 6))
        use_headless, vis_reason = self.should_use_headless_browser(explicit_headless=headless)

        with self._lock:
            self._require_ready_browser()
            if self._is_profile_locked():
                raise RuntimeError("Close the active Baxx browser setup window before running automated browsing.")
            from core.trace_store import emit_trace_step

            engine = self._get_automated_engine()
            emit_trace_step(
                "browser",
                "core/browser.py:BrowserProfileManager.run_interactive_session",
                f"Starting Comet-Lite {engine} session at {url} (headless={use_headless}, reason={vis_reason})",
                why="Running stateful interactive DOM-ref loop locally in isolated browser profile",
                details={"url": url, "max_steps": capped_steps, "headless": use_headless, "visibility_reason": vis_reason, "engine": engine},
            )
            state_before = self._load_effective_storage_state()
            authenticated_session = bool(state_before and (state_before.get("cookies") or []))

            def _task(browser: Any, active_engine: str) -> dict[str, Any]:
                ctx_kw = {"storage_state": state_before} if state_before else {}
                context = browser.new_context(**ctx_kw)
                pages_collected: list[dict[str, Any]] = []
                seen_page_keys: set[str] = set()
                steps_log: list[dict[str, Any]] = []
                prev_hash = ""
                stall_count = 0
                stopped_reason = "completed"
                approval_detail = ""
                approval_url = ""
                captcha_url = ""
                captcha_title = ""

                try:
                    self._attach_ssrf_guard(context, allow_local_ports=allow_local_ports)
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                    with suppress(Exception):
                        page.wait_for_load_state("networkidle", timeout=3500)

                    for step_idx in range(1, capped_steps + 1):
                        t_step = time.perf_counter()
                        snap = self._extract_dom_snapshot(page, max_elements=45)
                        cur_u = str(snap.get("url") or url)
                        title = str(snap.get("title") or "")
                        text = str(snap.get("text") or "")
                        dom_hash = str(snap.get("dom_hash") or "")

                        if self._has_captcha_gate(title, text):
                            captcha_url = cur_u
                            captcha_title = title
                            stopped_reason = "captcha_blocked"
                            emit_trace_step(
                                "browser",
                                "core/browser.py:BrowserProfileManager.run_interactive_session",
                                f"Step {step_idx}/{capped_steps}: CAPTCHA gate at {cur_u}",
                                why="Pausing Comet-Lite loop for manual human verification",
                                details={"step": step_idx, "url": cur_u, "title": title, "engine": active_engine},
                            )
                            break

                        page_key = f"{cur_u}|{dom_hash}"
                        if page_key not in seen_page_keys and text.strip():
                            seen_page_keys.add(page_key)
                            pages_collected.append({
                                "url": cur_u,
                                "title": title,
                                "text": str(snap.get("markdown") or text),
                                "refs": snap.get("refs") or [],
                            })

                        if steps_log and prev_hash and dom_hash == prev_hash:
                            stall_count += 1
                            if stall_count >= 2:
                                stopped_reason = "stall_detected"
                                emit_trace_step(
                                    "browser",
                                    "core/browser.py:BrowserProfileManager.run_interactive_session",
                                    f"Step {step_idx}/{capped_steps}: DOM unchanged for 2 attempts at {cur_u}; stopping cleanly",
                                    why="Loop/stall guard prevented redundant clicks",
                                    details={"step": step_idx, "url": cur_u, "stall_count": stall_count},
                                )
                                break
                        elif prev_hash and dom_hash != prev_hash:
                            stall_count = 0
                        prev_hash = dom_hash

                        plan = step_planner_cb(step_idx, snap, steps_log) or {}
                        actions = list(plan.get("actions") or [])[:3]
                        done = bool(plan.get("done")) or not actions
                        reason = str(plan.get("reason") or "")
                        ref_map = {
                            str(r.get("ref")): r
                            for r in (snap.get("refs") or [])
                            if isinstance(r, dict) and r.get("ref")
                        }

                        if done:
                            stopped_reason = str(plan.get("reason") or "goal_satisfied")
                            emit_trace_step(
                                "browser",
                                "core/browser.py:BrowserProfileManager.run_interactive_session",
                                f"Step {step_idx}/{capped_steps}: Finished browsing at {cur_u}",
                                why=reason or "Planner indicated extracted content satisfies the goal",
                                details={
                                    "step": step_idx,
                                    "url": cur_u,
                                    "refs_count": len(ref_map),
                                    "duration_ms": round((time.perf_counter() - t_step) * 1000.0, 1),
                                },
                            )
                            break

                        try:
                            executed = self._execute_action_steps(
                                page,
                                actions,
                                allow_local_ports=allow_local_ports,
                                allow_submit=allow_submit,
                                timeout_ms=timeout_ms,
                                ref_map=ref_map,
                            )
                        except BrowserApprovalNeededError as exc:
                            stopped_reason = "approval_needed"
                            approval_detail = exc.action_summary
                            approval_url = exc.url or cur_u
                            emit_trace_step(
                                "browser",
                                "core/browser.py:BrowserProfileManager.run_interactive_session",
                                f"Step {step_idx}/{capped_steps}: Paused on confirmation gate ({approval_detail})",
                                why="Submit/login/purchase actions require explicit user approval",
                                details={"step": step_idx, "url": approval_url, "action": approval_detail},
                            )
                            break

                        step_rec = {
                            "step": step_idx,
                            "url": cur_u,
                            "actions": executed,
                            "reason": reason,
                            "stall_count": stall_count,
                            "duration_ms": round((time.perf_counter() - t_step) * 1000.0, 1),
                        }
                        steps_log.append(step_rec)
                        emit_trace_step(
                            "browser",
                            "core/browser.py:BrowserProfileManager.run_interactive_session",
                            f"Step {step_idx}/{capped_steps}: Executed {len(executed)} action(s) at {cur_u}",
                            why=reason or "Advancing interactive Comet-Lite browser session",
                            details={**step_rec, "refs_count": len(ref_map), "headless": use_headless},
                        )

                        if step_idx == capped_steps:
                            # Capture post-action final page snapshot before finishing
                            final_snap = self._extract_dom_snapshot(page, max_elements=45)
                            fin_u = str(final_snap.get("url") or cur_u)
                            fin_t = str(final_snap.get("title") or "")
                            fin_txt = str(final_snap.get("text") or "")
                            fin_hash = str(final_snap.get("dom_hash") or "")
                            if self._has_captcha_gate(fin_t, fin_txt):
                                captcha_url = fin_u
                                captcha_title = fin_t
                                stopped_reason = "captcha_blocked"
                            else:
                                fin_key = f"{fin_u}|{fin_hash}"
                                if fin_key not in seen_page_keys and fin_txt.strip():
                                    pages_collected.append({
                                        "url": fin_u,
                                        "title": fin_t,
                                        "text": str(final_snap.get("markdown") or fin_txt),
                                        "refs": final_snap.get("refs") or [],
                                    })
                                stopped_reason = "max_steps_reached"

                    if not captcha_url:
                        with suppress(Exception):
                            self._save_effective_storage_state(context.storage_state())

                    last_pg = pages_collected[-1] if pages_collected else {"url": url, "title": "", "text": ""}
                    return {
                        "ok": (not captcha_url) and (stopped_reason != "approval_needed") and bool(pages_collected),
                        "captcha_blocked": bool(captcha_url),
                        "captcha_url": captcha_url,
                        "captcha_title": captcha_title,
                        "approval_needed": stopped_reason == "approval_needed",
                        "approval_detail": approval_detail,
                        "approval_url": approval_url,
                        "engine": active_engine,
                        "headless": use_headless,
                        "visibility_reason": vis_reason,
                        "authenticated_session": authenticated_session,
                        "url": last_pg.get("url", url),
                        "title": last_pg.get("title", ""),
                        "pages": pages_collected,
                        "steps_log": steps_log,
                        "stopped_reason": stopped_reason,
                    }
                finally:
                    with suppress(Exception):
                        context.close()

            return self._run_with_browser(_task, headless=use_headless)
