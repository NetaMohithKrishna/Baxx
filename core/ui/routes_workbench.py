"""Extracted HTTP handlers for adaptive, training, browser, traces, and feedback UI endpoints."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import os
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qs, urlparse


def handle_workbench_get(handler: Any, app: Any, path: str) -> bool:
    """Handle workbench GET routes; returns True if the request was handled."""
    if path == "/api/web-apis":
        handler._send_json({"ok": True, "apis": app.web_api_manager.list_apis()})
        return True

    if path == "/api/web-apis/directory":
        qs = parse_qs(urlparse(getattr(handler, "path", "") or "").query)
        q = str((qs.get("q") or [""])[0] or "")
        cat = str((qs.get("category") or [""])[0] or "")
        handler._send_json({
            "ok": True,
            "items": app.web_api_manager.search_directory(query=q, category=cat),
            "categories": app.web_api_manager.get_directory_categories(),
        })
        return True

    if path == "/api/vision/status":
        from core.media.vision import vision_status

        handler._send_json({"ok": True, **vision_status()})
        return True

    if path == "/api/resource-mode":
        from core.compute.resource_mode import RESOURCE_MODES, get_resource_profile, resolve_resource_mode

        rt = getattr(app.baxx, "runtime", None)
        has_gpu = False
        if rt is not None and getattr(rt, "compute", None) is not None:
            snap = rt.compute.refresh()
            has_gpu = any(
                getattr(d, "available", False) and getattr(d.accelerator, "value", "cpu") != "cpu"
                for d in getattr(snap, "devices", ())
            )
        mode = resolve_resource_mode()
        handler._send_json({
            "ok": True,
            "mode": mode,
            "modes": list(RESOURCE_MODES),
            "has_gpu": has_gpu,
            "profile": get_resource_profile(mode, has_gpu=has_gpu),
        })
        return True

    if path == "/api/browser/status":
        if app.secret_vault.is_unlocked():
            app.browser_manager.sync_ui_cookies_to_vault()
        handler._send_json({"ok": True, "status": app.browser_manager.status()})
        return True

    if path == "/api/adaptive":
        handler._send_json({"ok": True, **app.adaptive.status()})
        return True

    if path == "/api/training":
        from core.training import EvalRegressionGate, LoraPipelineManager, TrainingDatasetCurator, detect_training_readiness

        adp_dir = app.adaptive.adaptive_dir
        cur = TrainingDatasetCurator(adp_dir)
        ev = EvalRegressionGate(adp_dir)
        lm = LoraPipelineManager(account_root=app.account_paths.root, adaptive_dir=adp_dir)
        handler._send_json({
            "ok": True,
            "readiness": detect_training_readiness(),
            "manifest": cur.load_manifest(),
            "latest_eval": ev.latest(),
            "adapters": lm.list_adapters(),
            "active_adapter": lm.get_active_adapter(),
        })
        return True

    return False


def handle_workbench_post(handler: Any, app: Any, path: str, data: dict[str, Any]) -> bool:
    """Handle workbench POST routes; returns True if the request was handled."""
    if path == "/api/browser/sync":
        up = app.browser_manager.sync_ui_cookies_to_vault()
        dn = app.browser_manager.restore_vault_cookies_to_ui()
        from core.trace_store import emit_trace_step
        emit_trace_step("browser", "core/browser.py:BrowserProfileManager.sync_ui_cookies_to_vault", "Synced AI browser cookies with SecretVault")
        app.notify_change()
        handler._send_json({
            "ok": True,
            "sync": up,
            "restore": dn,
            "status": app.browser_manager.status(),
        })
        return True

    if path == "/api/browser/open":
        target_url = str(data.get("url") or "")
        res = app.browser_manager.open_url_in_ai_profile(target_url)
        from core.trace_store import emit_trace_step
        emit_trace_step("browser", "core/browser.py:BrowserProfileManager.open_url_in_ai_profile", f"Opened {target_url or 'AI profile'} in Baxx Browser Profile", details={"ok": res.get("ok")})
        app.notify_change()
        handler._send_json(res)
        return True

    if path == "/api/browser/captcha-open":
        target_url = str(data.get("url") or "").strip()
        if not target_url:
            handler._send_json({"error": "url is required."}, 400)
            return True
        res = app.browser_manager.open_captcha_in_ai_profile(target_url)
        from core.trace_store import emit_trace_step
        emit_trace_step("browser", "core/browser.py:BrowserProfileManager.open_captcha_in_ai_profile", f"Opened {target_url} in visible {res.get('engine', 'browser')} for manual human verification", details={"ok": res.get("ok"), "engine": res.get("engine")})
        app.notify_change()
        handler._send_json(res)
        return True

    if path == "/api/browser/captcha-complete":
        res = app.browser_manager.complete_captcha_session()
        from core.trace_store import emit_trace_step
        emit_trace_step("browser", "core/browser.py:BrowserProfileManager.complete_captcha_session", f"Captured verification session cookies ({res.get('captured_cookies', 0)} cookie(s))", details=res)
        app.notify_change()
        handler._send_json(res)
        return True

    if path == "/api/browser/watch-mode":
        mode = str(data.get("mode") or "auto").strip().lower()
        try:
            res = app.browser_manager.set_watch_mode(mode)
        except ValueError as exc:
            handler._send_json({"error": str(exc)}, 400)
            return True
        from core.trace_store import emit_trace_step
        emit_trace_step("browser", "core/browser.py:BrowserProfileManager.set_watch_mode", f"Set interactive browser watch_mode={mode}", details=res)
        app.notify_change()
        handler._send_json({"ok": True, **res, "status": app.browser_manager.status()})
        return True

    if path == "/api/browser/clear":
        cleared = app.browser_manager.clear_session()
        from core.trace_store import emit_trace_step
        emit_trace_step("browser", "core/browser.py:BrowserProfileManager.clear_session", "Cleared Baxx AI browser profile session & cookies")
        app.notify_change()
        handler._send_json({"ok": True, "cleared": cleared, "status": app.browser_manager.status()})
        return True

    if path == "/api/traces/clear":
        removed = app.trace_store.clear_documents()
        app.notify_change()
        handler._send_json({"ok": True, "removed": removed})
        return True

    if path == "/api/web-apis/directory/install":
        name = str(data.get("name") or "").strip()
        if not name:
            handler._send_json({"error": "name is required."}, 400)
            return True
        try:
            api = app.web_api_manager.install_from_directory(name)
        except KeyError as exc:
            handler._send_json({"error": str(exc)}, 404)
            return True
        from core.trace_store import emit_trace_step
        emit_trace_step("web_api", "core/apis.py:WebAPIManager.install_from_directory", f"Enabled free API preset '{api['name']}'", details={"name": api["name"], "base_url": api.get("base_url")})
        app.notify_change()
        handler._send_json({"ok": True, "api": api, "apis": app.web_api_manager.list_apis()})
        return True

    if path == "/api/web-apis/directory/sync":
        try:
            sync_res = app.web_api_manager.sync_public_apis()
        except Exception as exc:
            handler._send_json({"error": str(exc)}, 502)
            return True
        from core.trace_store import emit_trace_step
        emit_trace_step("web_api", "core/api_directory.py:sync_public_apis_cache", f"Synced {sync_res.get('synced_count', 0)} public-apis entries", details=sync_res)
        handler._send_json(sync_res)
        return True

    if path == "/api/search/recovery":
        from core.turn_handler import drop_blocked_task
        act = str(data.get("action") or "dismiss").strip().lower()
        with app._chat_lock:
            if act == "drop":
                dropped, msg = drop_blocked_task(
                    app.baxx,
                    user_trigger=str(data.get("note") or "drop (popup)"),
                )
                if dropped:
                    try:
                        app.chats.append_turn("(popup: Drop paused task)", msg, meta_text="Task dropped")
                    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                        logger.debug("Fallback skipped in core/ui/routes_workbench.py: %s", exc)
                app.notify_change()
                handler._send_json({"ok": True, "dropped": dropped, "reply": msg, "chats_view": app.chats.list_view()})
                return True
            if act == "dismiss":
                app.baxx._pending_blocked_task = None
                app.baxx._pending_api_recovery_popup = None
                app.notify_change()
                handler._send_json({"ok": True, "dropped": False})
                return True
            handler._send_json({"error": f"Unsupported action: {act}"}, HTTPStatus.BAD_REQUEST)
            return True

    if path == "/api/chat/feedback":
        res = app.adaptive.feedback.record_feedback(
            rating=str(data.get("rating") or ""),
            prompt=str(data.get("prompt") or ""),
            output=str(data.get("output") or ""),
            corrected_output=str(data.get("corrected_output") or ""),
            note=str(data.get("note") or ""),
            route=str(data.get("route") or ""),
            chat_id=str(data.get("chat_id") or ""),
            persona=app.persona,
        )
        app.notify_change()
        handler._send_json(res)
        return True

    if path == "/api/adaptive/curiosity":
        act = str(data.get("action") or "toggle").strip().lower()
        if act == "clear":
            st = app.adaptive.curiosity.clear()
            app.notify_change()
            handler._send_json({"ok": True, "curiosity": st})
            return True
        if act == "answer":
            try:
                res = app.adaptive.curiosity.submit_dialog_answer(
                    str(data.get("answer") or ""),
                    topic=str(data.get("topic") or ""),
                    persona=app.persona,
                    memory=getattr(app.baxx, "memory", None),
                )
            except PermissionError as exc:
                handler._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
                return True
            app.notify_change()
            handler._send_json(res)
            return True
        if act == "dismiss":
            st = app.adaptive.curiosity.dismiss_dialog(
                topic=str(data.get("topic") or ""),
                mute=bool(data.get("mute", False)),
            )
            app.notify_change()
            handler._send_json({"ok": True, "curiosity": st})
            return True
        if act == "mute":
            st = app.adaptive.curiosity.mute_topic(str(data.get("topic") or ""))
            app.notify_change()
            handler._send_json({"ok": True, "curiosity": st})
            return True
        if act == "unmute":
            st = app.adaptive.curiosity.unmute_topic(str(data.get("topic") or ""))
            app.notify_change()
            handler._send_json({"ok": True, "curiosity": st})
            return True
        st = app.adaptive.curiosity.set_enabled(bool(data.get("enabled", True)))
        app.notify_change()
        handler._send_json({"ok": True, "curiosity": st})
        return True

    if path == "/api/adaptive/skills":
        act = str(data.get("action") or "save").strip().lower()
        if act == "delete":
            deleted = app.adaptive.skills.delete_skill(str(data.get("name") or data.get("slug") or ""))
            app.notify_change()
            handler._send_json({"ok": True, "deleted": deleted, "skills": app.adaptive.skills.list_skills()})
            return True
        sk = app.adaptive.skills.save_skill(
            str(data.get("name") or ""),
            triggers=str(data.get("triggers") or ""),
            instructions=str(data.get("instructions") or ""),
            description=str(data.get("description") or ""),
        )
        app.notify_change()
        handler._send_json({"ok": True, "skill": sk, "skills": app.adaptive.skills.list_skills()})
        return True

    if path == "/api/training/collect":
        from core.agents.lessons import DEFAULT_LESSONS_PATH
        from core.training import TrainingDatasetCurator

        cur = TrainingDatasetCurator(app.adaptive.adaptive_dir)
        man = cur.collect_and_export(
            skills=app.adaptive.skills.list_skills(),
            lessons_path=os.environ.get("BAXX_CODING_LESSONS_FILE") or DEFAULT_LESSONS_PATH,
            chats_dir=app.account_paths.chats_dir,
        )
        app.notify_change()
        handler._send_json({"ok": True, "manifest": man})
        return True

    if path == "/api/training/eval":
        from core.training import EvalRegressionGate

        ev = EvalRegressionGate(app.adaptive.adaptive_dir)
        rep = ev.run(
            candidate_label=str(data.get("candidate") or "ui"),
            baxx=app.baxx,
            check_live_llm=bool(data.get("check_live_llm", False)),
        )
        app.notify_change()
        handler._send_json({"ok": True, "eval": rep})
        return True

    if path == "/api/training/run":
        from core.agents.lessons import DEFAULT_LESSONS_PATH
        from core.training import LoraPipelineManager, TrainingDatasetCurator

        cur = TrainingDatasetCurator(app.adaptive.adaptive_dir)
        man = cur.collect_and_export(
            skills=app.adaptive.skills.list_skills(),
            lessons_path=os.environ.get("BAXX_CODING_LESSONS_FILE") or DEFAULT_LESSONS_PATH,
            chats_dir=app.account_paths.chats_dir,
        )
        lm = LoraPipelineManager(account_root=app.account_paths.root, adaptive_dir=app.adaptive.adaptive_dir)
        res = lm.run_local_1_5b_qlora(
            man.get("train_file") or cur.train_path,
            base_model=str(data.get("base_model") or "Qwen/Qwen2.5-1.5B-Instruct").strip(),
            force=bool(data.get("force", False)),
            runtime=getattr(app.baxx, "runtime", None),
            baxx=app.baxx,
        )
        app.notify_change()
        handler._send_json({
            **res,
            "manifest": man,
            "adapters": lm.list_adapters(),
            "active_adapter": lm.get_active_adapter(),
        })
        return True

    if path == "/api/resource-mode":
        from core.compute.resource_mode import get_resource_profile, save_resource_mode

        want_mode = str(data.get("mode") or "").strip().lower()
        rt = getattr(app.baxx, "runtime", None)
        restarted = False
        if rt is not None and hasattr(rt, "apply_resource_mode"):
            res = rt.apply_resource_mode(want_mode, restart=bool(data.get("restart", True)))
            prof = res["profile"]
            restarted = bool(res.get("restarted"))
        else:
            saved = save_resource_mode(want_mode)
            prof = get_resource_profile(saved)
        app.notify_change()
        handler._send_json({"ok": True, "mode": prof["mode"], "profile": prof, "restarted": restarted})
        return True

    if path == "/api/training/adapter":
        from core.training import LoraPipelineManager

        lm = LoraPipelineManager(account_root=app.account_paths.root, adaptive_dir=app.adaptive.adaptive_dir)
        act = str(data.get("action") or "").strip().lower()
        if act == "rollback":
            res = lm.rollback_or_clear(runtime=getattr(app.baxx, "runtime", None))
        elif act == "activate":
            res = lm.activate_adapter(
                str(data.get("adapter") or ""),
                runtime=getattr(app.baxx, "runtime", None),
                baxx=app.baxx,
            )
        else:
            raise ValueError("action must be 'activate' or 'rollback'")
        app.notify_change()
        handler._send_json({**res, "adapters": lm.list_adapters(), "active_adapter": lm.get_active_adapter()})
        return True

    return False
