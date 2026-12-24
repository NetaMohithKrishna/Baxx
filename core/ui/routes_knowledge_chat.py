"""Extracted Account, Chat, Attachment, Report, Persona, Notes, RAG, and Research UI routes."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import base64
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse


def handle_knowledge_chat_get(handler: Any, app: Any, path: str) -> bool:
    """Handle GET requests for accounts, notes, RAG, persona, chats, attachments, and reports."""
    if path == "/api/accounts":
        am = app.accounts
        active = am.get_active()
        handler._send_json({
            "active_id": active.id,
            "active": app._serialize_account(active),
            "accounts": [app._serialize_account(a) for a in am.list_accounts()],
        })
        return True

    if path == "/api/notes":
        from tools.obsidian import ObsidianVault

        qs = parse_qs(urlparse(handler.path).query)
        name = (qs.get("name") or [""])[0].strip()
        q = (qs.get("q") or [""])[0].strip()
        folder = (qs.get("folder") or [""])[0].strip()
        allowed, reason = handler._check_ui_gate("obsidian", "obsidian_list", "ui")
        vault = ObsidianVault(vault_path=app.account_paths.vault_dir)
        if not allowed:
            handler._send_json({
                "enabled": False,
                "reason": reason,
                "notes": [],
                "vault_root": str(vault.root),
            })
            return True
        if name:
            norm_req = name.replace("\\", "/").lstrip("/").lower()
            if norm_req.startswith("credentials/") or norm_req in ("credentials", "index.md"):
                if norm_req != "index.md":
                    handler._send_json(
                        {"error": "Credential index is protected; manage secrets in the Vault tab."},
                        HTTPStatus.FORBIDDEN,
                    )
                    return True
            handler._send_json({"enabled": True, "name": name, "content": vault.read_note(name)})
        elif q:
            handler._send_json({"enabled": True, "query": q, "matches": vault.search_notes(q)})
        else:
            handler._send_json({
                "enabled": True,
                "notes": vault.list_notes(folder),
                "vault_root": str(vault.root),
            })
        return True

    if path == "/api/rag":
        from tools.rag import LocalRAG

        qs = parse_qs(urlparse(handler.path).query)
        scope = (qs.get("scope") or ["chat"])[0].strip().lower()
        req_chat_id = (qs.get("chat_id") or [""])[0].strip()
        active_chat_id = ""
        try:
            active_chat_id = str(app.chats.get_active_chat().get("id") or "")
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            active_chat_id = ""
        effective_chat_id = None if scope == "all" else (req_chat_id or active_chat_id)

        allowed, reason = handler._check_ui_gate("rag", "rag_query", "ui")
        rag = LocalRAG(db_path=app.account_paths.rag_db)
        active = app.accounts.get_active()
        if not allowed:
            handler._send_json({
                "enabled": False,
                "reason": reason,
                "status": rag.status(chat_id=effective_chat_id),
                "active_account_id": active.id,
                "active_chat_id": req_chat_id or active_chat_id,
                "scope": scope,
                "documents": [],
            })
            return True
        handler._send_json({
            "enabled": True,
            "status": rag.status(chat_id=effective_chat_id),
            "active_account_id": active.id,
            "active_chat_id": req_chat_id or active_chat_id,
            "scope": scope,
            "documents": rag.list_documents(chat_id=effective_chat_id),
        })
        return True

    if path == "/api/persona":
        from core.persona import VALID_EXPRESSIVENESS, VALID_TONES

        handler._send_json({
            "ok": True,
            "persona": app.persona.state.to_dict(),
            "valid_tones": list(VALID_TONES),
            "valid_expressiveness": list(VALID_EXPRESSIVENESS),
        })
        return True

    if path == "/api/chats/search":
        qs = parse_qs(urlparse(handler.path).query)
        q = (qs.get("q") or [""])[0]
        handler._send_json({"ok": True, "query": q, "results": app.chats.search_chats(q)})
        return True

    if path == "/api/chats":
        qs = parse_qs(urlparse(handler.path).query)
        cid = (qs.get("id") or [""])[0].strip()
        raw_limit = (qs.get("msg_limit") or [""])[0].strip()
        msg_limit: int | None = None
        if raw_limit:
            try:
                parsed_lim = int(raw_limit)
                if parsed_lim > 0:
                    msg_limit = parsed_lim
            except ValueError:
                pass
        cs = app.chats
        if cid:
            try:
                chat = cs.get_chat(cid)
            except KeyError as exc:
                handler._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                return True
            if msg_limit is not None:
                all_msgs = chat.get("messages") or []
                if len(all_msgs) > msg_limit:
                    chat["total_messages"] = len(all_msgs)
                    chat["truncated_messages"] = len(all_msgs) - msg_limit
                    chat["messages"] = all_msgs[-msg_limit:]
            handler._send_json({"ok": True, "chat": chat})
            return True
        view = cs.list_view()
        if msg_limit is not None and isinstance(view.get("active_chat"), dict):
            ac = view["active_chat"]
            all_msgs = ac.get("messages") or []
            if len(all_msgs) > msg_limit:
                ac["total_messages"] = len(all_msgs)
                ac["truncated_messages"] = len(all_msgs) - msg_limit
                ac["messages"] = all_msgs[-msg_limit:]
        handler._send_json({"ok": True, **view})
        return True

    if path == "/api/attachments":
        handler._send_json({
            "ok": True,
            "attachments": app.attachments.list_attachments(),
        })
        return True

    if path.startswith("/api/attachments/"):
        fname = unquote(path[len("/api/attachments/"):])
        fpath = app.attachments.get_path(fname)
        if fpath is None:
            handler._send_json({"error": "Attachment not found in active account."}, HTTPStatus.NOT_FOUND)
            return True
        raw_bytes = fpath.read_bytes()
        ext = fpath.suffix.lower()
        ctype = (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if ext == ".xlsx"
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(raw_bytes)))
        handler.send_header("Content-Disposition", f'attachment; filename="{fpath.name}"')
        handler._send_security_headers()
        handler.end_headers()
        handler.wfile.write(raw_bytes)
        return True

    if path == "/api/reports":
        qs = parse_qs(urlparse(handler.path).query)
        rid = (qs.get("id") or [""])[0].strip()
        summary_only = (qs.get("summary") or [""])[0].strip() in ("1", "true", "yes")
        rm = app.reports
        if rid:
            item = rm.get_report(rid)
            if item is None:
                handler._send_json({"error": f"Report {rid!r} not found."}, HTTPStatus.NOT_FOUND)
                return True
            handler._send_json({"ok": True, "report": item, "path": str(rm.path)})
            return True
        handler._send_json({
            "ok": True,
            "path": str(rm.path),
            "reports": rm.list_summaries(limit=50) if summary_only else rm.list_reports(limit=50),
        })
        return True

    return False


def handle_knowledge_chat_post(handler: Any, app: Any, path: str, data: dict[str, Any]) -> bool:
    """Handle POST requests for accounts, chats, attachments, reports, persona, notes, RAG, and research."""
    if path == "/api/accounts":
        am = app.accounts
        name = str(data.get("name") or "").strip()
        desc = str(data.get("description") or "").strip()
        activate = bool(data.get("activate", True))
        acct = am.create_account(name=name, description=desc, activate=activate)
        if activate:
            acct = app.switch_account(acct.id)
        else:
            app.notify_change()
        handler._send_json({
            "ok": True,
            "active_id": am.get_active().id,
            "account": app._serialize_account(acct),
        })
        return True

    if path == "/api/accounts/activate":
        aid = str(data.get("id") or "").strip()
        try:
            acct = app.switch_account(aid)
        except KeyError as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            return True
        handler._send_json({"ok": True, "active_id": acct.id, "account": app._serialize_account(acct)})
        return True

    if path == "/api/accounts/rename":
        aid = str(data.get("id") or "").strip()
        new_name = str(data.get("name") or "").strip()
        try:
            acct = app.accounts.rename_account(aid, new_name)
        except (KeyError, ValueError) as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return True
        app.notify_change()
        handler._send_json({"ok": True, "account": app._serialize_account(acct)})
        return True

    if path == "/api/accounts/delete":
        aid = str(data.get("id") or "").strip()
        try:
            deleted = app.accounts.delete_account(aid, purge_data=bool(data.get("purge_data", True)))
        except ValueError as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return True
        active = app.switch_account(app.accounts.get_active().id)
        handler._send_json({"ok": True, "deleted": deleted, "active_id": active.id})
        return True

    if path == "/api/chats/new":
        from core.chats import PendingFeedbackError

        cs = app.chats
        try:
            new_chat, prev_summary = cs.start_new_chat(require_feedback=True)
        except PendingFeedbackError as exc:
            handler._send_json(
                {
                    "error": str(exc),
                    "needs_feedback": True,
                    "summary": exc.summary,
                    "view": cs.list_view(),
                },
                HTTPStatus.CONFLICT,
            )
            return True
        if hasattr(app.baxx, "sync_conversation_from_chat"):
            app.baxx.sync_conversation_from_chat([])
        app.notify_change()
        handler._send_json({
            "ok": True,
            "active_chat": new_chat,
            "previous_summary": prev_summary,
            "view": cs.list_view(),
        })
        return True

    if path == "/api/chats/switch":
        cid = str(data.get("id") or "").strip()
        cs = app.chats
        try:
            chat = cs.switch_chat(cid)
        except KeyError as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            return True
        if hasattr(app.baxx, "sync_conversation_from_chat"):
            app.baxx.sync_conversation_from_chat(chat.get("messages") or [])
        app.notify_change()
        handler._send_json({
            "ok": True,
            "was_compressed": bool(chat.get("was_compressed")),
            "chat": chat,
            "view": cs.list_view(),
        })
        return True

    if path == "/api/chats/finish":
        cid = str(data.get("id") or "").strip() or None
        cs = app.chats
        try:
            summary = cs.summarize_chat(cid)
            chat_obj = cs.get_chat(summary["id"])
            app.adaptive.continuity.distill_chat(
                chat_obj["id"],
                chat_obj.get("messages") or [],
                chat_title=str(chat_obj.get("title") or "Chat"),
                persona=app.persona,
            )
        except KeyError as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            return True
        app.notify_change()
        handler._send_json({"ok": True, "summary": summary, "view": cs.list_view()})
        return True

    if path == "/api/chats/save":
        cs = app.chats
        cid = str(data.get("id") or "").strip() or cs.get_active_chat()["id"]
        feedback = str(data.get("feedback") or "").strip()
        try:
            saved = cs.save_chat(cid, feedback=feedback)
            app.adaptive.continuity.distill_chat(
                saved["id"],
                saved.get("messages") or [],
                chat_title=str(saved.get("title") or "Chat"),
                persona=app.persona,
            )
        except KeyError as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            return True
        app.notify_change()
        handler._send_json({
            "ok": True,
            "chat": saved,
            "ask_session_choice": True,
            "view": cs.list_view(),
        })
        return True

    if path == "/api/chats/rename":
        cs = app.chats
        cid = str(data.get("id") or "").strip() or cs.get_active_chat()["id"]
        title = str(data.get("title") or "").strip()
        try:
            updated = cs.rename_chat(cid, title)
        except (KeyError, ValueError) as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return True
        app.notify_change()
        handler._send_json({"ok": True, "chat": updated, "view": cs.list_view()})
        return True

    if path == "/api/chats/remember":
        cs = app.chats
        cid = str(data.get("id") or "").strip() or cs.get_active_chat()["id"]
        feedback = str(data.get("feedback") or "").strip()
        try:
            takeaway = str(data.get("takeaway") or "").strip() or cs.suggest_takeaway(cid)
            saved = cs.save_chat(cid, feedback=feedback)
        except KeyError as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            return True
        stored = False
        mem = getattr(app.baxx, "memory", None)
        if mem is not None and hasattr(mem, "remember"):
            try:
                stored = bool(mem.remember(takeaway, category="chat_takeaway"))
            except PermissionError as exc:
                handler._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return True
        app.notify_change()
        handler._send_json({
            "ok": True,
            "stored": stored,
            "takeaway": takeaway,
            "chat": saved,
            "ask_session_choice": True,
            "view": cs.list_view(),
        })
        return True

    if path == "/api/chats/delete":
        cs = app.chats
        cid = str(data.get("id") or "").strip() or cs.get_active_chat()["id"]
        deleted = cs.delete_chat(cid)
        if not deleted:
            handler._send_json({"error": f"Chat {cid!r} not found."}, HTTPStatus.NOT_FOUND)
            return True
        try:
            from tools.rag import LocalRAG
            LocalRAG(db_path=app.account_paths.rag_db).delete_chat_documents(cid)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/ui/routes_knowledge_chat.py: %s", exc)
        active = cs.get_active_chat()
        if hasattr(app.baxx, "sync_conversation_from_chat"):
            app.baxx.sync_conversation_from_chat(active.get("messages") or [])
        app.notify_change()
        handler._send_json({"ok": True, "deleted": True, "active_chat": active, "view": cs.list_view()})
        return True

    if path == "/api/attachments/export":
        title = str(data.get("title") or "data").strip()
        headers = [str(h) for h in (data.get("headers") or [])]
        rows = list(data.get("rows") or [])
        fmt = str(data.get("format") or "xlsx").strip().lower()
        if not headers:
            handler._send_json({"error": "Table headers are required."}, HTTPStatus.BAD_REQUEST)
            return True
        try:
            att = app.attachments.create_table_attachment(title, headers, rows, fmt=fmt)
        except ValueError as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return True
        handler._send_json({"ok": True, "attachment": att})
        return True

    if path == "/api/reports":
        from core.reports import build_debug_snapshot

        reason = str(data.get("reason") or "incorrect_output").strip()
        note = str(data.get("note") or "").strip()
        prompt_ov = data.get("prompt")
        output_ov = data.get("output")
        err_ov = data.get("error")
        if hasattr(app.baxx, "report_last"):
            saved = app.baxx.report_last(
                reason=reason,
                note=note,
                prompt_override=str(prompt_ov) if prompt_ov is not None else None,
                output_override=str(output_ov) if output_ov is not None else None,
                error_override=str(err_ov) if err_ov is not None else None,
            )
        else:
            trace = getattr(app.baxx, "_last_turn_trace", None) or getattr(app.baxx, "_current_trace", None)
            entry = build_debug_snapshot(
                app.baxx,
                reason=reason,
                note=note,
                trace=trace,
                prompt_override=str(prompt_ov) if prompt_ov is not None else None,
                output_override=str(output_ov) if output_ov is not None else None,
                error_override=str(err_ov) if err_ov is not None else None,
            )
            saved = app.reports.save_report(entry)
        app.notify_change()
        handler._send_json({"ok": True, "report": saved, "path": str(app.reports.path)})
        return True

    if path == "/api/reports/clear":
        cleared = app.reports.clear_reports()
        app.notify_change()
        handler._send_json({"ok": True, "cleared": cleared})
        return True

    if path == "/api/persona":
        pm = app.persona
        try:
            if bool(data.get("reset", False)):
                pm.reset()
            if "tone" in data and data["tone"] is not None:
                pm.set_tone(str(data["tone"]))
            if "expressiveness" in data and data["expressiveness"] is not None:
                pm.set_expressiveness(str(data["expressiveness"]))
            if "user_name" in data and data["user_name"] is not None:
                pm.set_user_name(str(data["user_name"]))
            if "location" in data and data["location"] is not None:
                pm.set_location(str(data["location"]))
            changed_flags = False
            if "use_emojis" in data and data["use_emojis"] is not None:
                pm.state.use_emojis = bool(data["use_emojis"])
                changed_flags = True
            if "use_ascii_art" in data and data["use_ascii_art"] is not None:
                pm.state.use_ascii_art = bool(data["use_ascii_art"])
                changed_flags = True
            if changed_flags:
                pm._save()
        except ValueError as exc:
            handler._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return True
        app.notify_change()
        handler._send_json({"ok": True, "persona": pm.state.to_dict()})
        return True

    if path == "/api/notes":
        from tools.obsidian import ObsidianVault

        name = str(data.get("name") or "").strip()
        content = str(data.get("content") or "")
        if not name:
            handler._send_json({"error": "Note name is required."}, HTTPStatus.BAD_REQUEST)
            return True
        if name.replace("\\", "/").lstrip("/").lower().startswith("credentials/"):
            handler._send_json({"error": "Use the Vault panel to manage credential entries."}, HTTPStatus.FORBIDDEN)
            return True
        allowed, reason = handler._check_ui_gate("obsidian", "obsidian_write", name)
        if not allowed:
            handler._send_json(
                {"error": f"Obsidian tool is not enabled for this account ({reason})."},
                HTTPStatus.FORBIDDEN,
            )
            return True
        vault = ObsidianVault(vault_path=app.account_paths.vault_dir)
        msg = vault.write_note(name, content, append=bool(data.get("append", False)))
        handler._send_json({"ok": True, "message": msg, "name": name, "notes": vault.list_notes()})
        return True

    if path == "/api/notes/delete":
        from tools.obsidian import ObsidianVault

        name = str(data.get("name") or "").strip()
        if not name:
            handler._send_json({"error": "Note name is required."}, HTTPStatus.BAD_REQUEST)
            return True
        allowed, reason = handler._check_ui_gate("obsidian", "obsidian_write", name)
        if not allowed:
            handler._send_json(
                {"error": f"Obsidian tool is not enabled for this account ({reason})."},
                HTTPStatus.FORBIDDEN,
            )
            return True
        vault = ObsidianVault(vault_path=app.account_paths.vault_dir)
        res = vault.delete_note(name)
        if not res.get("deleted"):
            handler._send_json({"error": res.get("error") or "Note not found."}, HTTPStatus.NOT_FOUND)
            return True
        handler._send_json({"ok": True, **res, "notes": vault.list_notes()})
        return True

    if path == "/api/rag/index":
        from tools.rag import LocalRAG

        allowed, reason = handler._check_ui_gate("rag", "rag_index", "ui")
        if not allowed:
            handler._send_json({"error": f"RAG tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
            return True
        rag = LocalRAG(db_path=app.account_paths.rag_db)
        scope = str(data.get("scope") or "chat").strip().lower()
        raw_chat_id = str(data.get("chat_id") or "").strip()
        if not raw_chat_id and scope != "all":
            try:
                raw_chat_id = str(app.chats.get_active_chat().get("id") or "")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                raw_chat_id = ""
        list_chat_id = None if scope == "all" else raw_chat_id
        directory = str(data.get("directory") or "").strip()
        if directory:
            res = rag.index_directory(directory, chat_id=raw_chat_id if scope != "all" else None)
            handler._send_json({
                "ok": True,
                **res,
                "active_chat_id": raw_chat_id,
                "documents": rag.list_documents(chat_id=list_chat_id),
                "status": rag.status(chat_id=list_chat_id),
            })
            return True
        title = str(data.get("title") or "").strip()
        text = str(data.get("text") or "")
        if not title or not text.strip():
            handler._send_json({"error": "Provide both document title and text (or directory)."}, HTTPStatus.BAD_REQUEST)
            return True
        safe_name = Path(title.replace("\\", "/")).name
        chunks = rag.index_text(text=text, source=safe_name, title=title, chat_id=raw_chat_id)
        app.notify_change()
        handler._send_json({
            "ok": True,
            "source": safe_name,
            "storage_source": f"chat:{raw_chat_id}::{safe_name}" if raw_chat_id else safe_name,
            "display_source": safe_name,
            "chat_id": raw_chat_id,
            "chunks": chunks,
            "documents": rag.list_documents(chat_id=list_chat_id),
            "status": rag.status(chat_id=list_chat_id),
        })
        return True

    if path == "/api/rag/upload":
        from core.media.vision import (
            IMAGE_EXTENSIONS,
            describe_image_with_vision,
            render_pdf_pages_to_png,
            save_chat_image,
            vision_status,
        )
        from tools.rag import LocalRAG, extract_text_from_upload

        allowed, reason = handler._check_ui_gate("rag", "rag_index", "ui-upload")
        if not allowed:
            handler._send_json({"error": f"RAG tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
            return True
        filename = str(data.get("filename") or "").strip()
        b64_payload = str(data.get("content_b64") or "").strip()
        if not filename or not b64_payload:
            handler._send_json({"error": "Provide both filename and file content."}, HTTPStatus.BAD_REQUEST)
            return True
        try:
            raw_bytes = base64.b64decode(b64_payload, validate=True)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            handler._send_json({"error": "Invalid base64 file payload."}, HTTPStatus.BAD_REQUEST)
            return True
        if len(raw_bytes) > 10 * 1024 * 1024:
            handler._send_json({"error": "Uploaded file exceeds 10 MB limit."}, HTTPStatus.BAD_REQUEST)
            return True

        scope = str(data.get("scope") or "chat").strip().lower()
        raw_chat_id = str(data.get("chat_id") or "").strip()
        if not raw_chat_id and scope != "all":
            try:
                raw_chat_id = str(app.chats.get_active_chat().get("id") or "")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                raw_chat_id = ""
        list_chat_id = None if scope == "all" else raw_chat_id
        safe_name = Path(filename.replace("\\", "/")).name or "upload.txt"
        ext = Path(safe_name).suffix.lower()
        want_vision = bool(data.get("use_vision", True))
        vision_used = False
        ocr_used = False

        if ext in IMAGE_EXTENSIONS:
            saved_img = save_chat_image(
                raw_bytes,
                safe_name,
                app.account_paths.attachments_dir,
                chat_id=raw_chat_id,
            )
            parts: list[str] = []
            ocr_txt = extract_text_from_upload(safe_name, raw_bytes)
            if ocr_txt.strip():
                ocr_used = True
                parts.append(f"## OCR Text ({safe_name})\n{ocr_txt.strip()}")
            if want_vision and vision_status().get("vision_available"):
                vres = describe_image_with_vision(
                    saved_img,
                    runtime=getattr(app.baxx, "runtime", None),
                )
                if vres.get("ok") and vres.get("text"):
                    vision_used = True
                    parts.append(f"## Visual Analysis ({safe_name})\n{vres['text']}")
            extracted = "\n\n".join(parts)
            if not extracted.strip():
                handler._send_json(
                    {
                        "error": (
                            "Image saved, but neither OCR (tesseract) nor a local Vision model + mmproj "
                            "produced text. Ensure Qwen2.5-VL GGUF + mmproj are in models/ or install tesseract-ocr."
                        ),
                        "saved_image": str(saved_img),
                        "vision": vision_status(),
                    },
                    HTTPStatus.BAD_REQUEST,
                )
                return True
        else:
            extracted = extract_text_from_upload(safe_name, raw_bytes)
            if ext == ".pdf" and len(extracted.strip()) < 40 and want_vision and vision_status().get("vision_available"):
                tmp_dir, page_imgs = render_pdf_pages_to_png(raw_bytes, max_pages=4, dpi=140)
                if tmp_dir is not None:
                    try:
                        v_pages: list[str] = []
                        for p_idx, p_img in enumerate(page_imgs, start=1):
                            vres = describe_image_with_vision(
                                p_img,
                                prompt=(
                                    "Transcribe all visible text, tables, numbers, and summarize diagrams on this PDF page "
                                    "accurately. Do not guess illegible text."
                                ),
                                runtime=getattr(app.baxx, "runtime", None),
                            )
                            if vres.get("ok") and vres.get("text"):
                                vision_used = True
                                v_pages.append(f"## Page {p_idx} (Vision)\n{vres['text']}")
                        if v_pages:
                            extracted = "\n\n".join(v_pages)
                    finally:
                        tmp_dir.cleanup()
            if not extracted.strip():
                handler._send_json({"error": "No readable text found in uploaded file."}, HTTPStatus.BAD_REQUEST)
                return True

        rag = LocalRAG(db_path=app.account_paths.rag_db)
        chunks = rag.index_text(text=extracted, source=safe_name, title=safe_name, chat_id=raw_chat_id)
        app.notify_change()
        handler._send_json({
            "ok": True,
            "source": safe_name,
            "storage_source": f"chat:{raw_chat_id}::{safe_name}" if raw_chat_id else safe_name,
            "display_source": safe_name,
            "chat_id": raw_chat_id,
            "chunks": chunks,
            "ocr_used": ocr_used,
            "vision_used": vision_used,
            "documents": rag.list_documents(chat_id=list_chat_id),
            "status": rag.status(chat_id=list_chat_id),
        })
        return True

    if path == "/api/rag/delete":
        from tools.rag import LocalRAG

        allowed, reason = handler._check_ui_gate("rag", "rag_index", "ui-delete")
        if not allowed:
            handler._send_json({"error": f"RAG tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
            return True
        source = str(data.get("source") or "").strip()
        if not source:
            handler._send_json({"error": "Document source/title is required."}, HTTPStatus.BAD_REQUEST)
            return True
        scope = str(data.get("scope") or "chat").strip().lower()
        raw_chat_id = str(data.get("chat_id") or "").strip()
        if not raw_chat_id and scope != "all" and not source.startswith("chat:"):
            try:
                raw_chat_id = str(app.chats.get_active_chat().get("id") or "")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                raw_chat_id = ""
        del_chat_id = None if (scope == "all" and source.startswith("chat:")) else (raw_chat_id if raw_chat_id else None)
        list_chat_id = None if scope == "all" else (raw_chat_id or None)
        rag = LocalRAG(db_path=app.account_paths.rag_db)
        deleted = rag.delete_document(source, chat_id=del_chat_id)
        app.notify_change()
        handler._send_json({
            "ok": True,
            "deleted": deleted,
            "status": rag.status(chat_id=list_chat_id),
            "documents": rag.list_documents(chat_id=list_chat_id),
        })
        return True

    if path == "/api/rag/query":
        from tools.rag import LocalRAG

        allowed, reason = handler._check_ui_gate("rag", "rag_query", "ui")
        if not allowed:
            handler._send_json({"error": f"RAG tool is not enabled for this account ({reason})."}, HTTPStatus.FORBIDDEN)
            return True
        rag = LocalRAG(db_path=app.account_paths.rag_db)
        query = str(data.get("query") or "").strip()
        if not query:
            handler._send_json({"error": "Query cannot be empty."}, HTTPStatus.BAD_REQUEST)
            return True
        scope = str(data.get("scope") or "chat").strip().lower()
        raw_chat_id = str(data.get("chat_id") or "").strip()
        if not raw_chat_id and scope != "all":
            try:
                raw_chat_id = str(app.chats.get_active_chat().get("id") or "")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                raw_chat_id = ""
        query_chat_id = None if scope == "all" else raw_chat_id
        top_k = max(1, min(10, int(data.get("top_k") or 4)))
        results = rag.query(query, top_k=top_k, chat_id=query_chat_id)
        handler._send_json({
            "ok": True,
            "query": query,
            "scope": scope,
            "chat_id": raw_chat_id,
            "results": results,
        })
        return True

    if path == "/api/research":
        query = str(data.get("query") or "").strip()
        deep = bool(data.get("deep", False))
        if not query:
            handler._send_json({"error": "Research query cannot be empty."}, HTTPStatus.BAD_REQUEST)
            return True
        if app.gate and getattr(app.gate, "mode", "enforce") == "enforce":
            reg_rec = app.im.registry.get("research") if app.im else None
            explicit_pol = app.pol.tools.get("research") if app.pol else None
            if reg_rec is not None:
                from core.integration.tool_gate import authorize_tool_access

                allowed, reason = authorize_tool_access(app.gate, "research", detail=query[:80])
                if not allowed:
                    handler._send_json(
                        {"error": f"Research blocked by permissions: {reason}"},
                        HTTPStatus.FORBIDDEN,
                    )
                    return True
            elif explicit_pol == "deny":
                handler._send_json(
                    {"error": "Research blocked by permissions: policy:deny"},
                    HTTPStatus.FORBIDDEN,
                )
                return True
        rt = getattr(app.baxx, "runtime", None)
        if rt is not None and not rt.is_healthy():
            if getattr(rt, "server_path", None) and getattr(rt, "model_path", None) and Path(rt.model_path).is_file():
                rt.start()
        r = (
            app.baxx._get_deep_research_manager().research(query)
            if deep
            else app.baxx._get_research_manager().research(query)
        )
        raw_ans = getattr(r, "answer", r)
        answer_text = str(getattr(raw_ans, "answer") or "") if hasattr(raw_ans, "answer") else str(raw_ans or "")
        raw_items = (
            getattr(r, "sources", None)
            or getattr(r, "evidence", None)
            or getattr(raw_ans, "evidence", None)
            or ()
        )
        sources = []
        seen_urls: set[str] = set()
        for s in raw_items:
            u = str(getattr(s, "url", "") or "")
            if u and u in seen_urls:
                continue
            if u:
                seen_urls.add(u)
            snip = getattr(s, "snippet", None) or getattr(s, "text", None) or getattr(s, "content", None) or ""
            sources.append({
                "title": str(getattr(s, "title", "") or u),
                "url": u,
                "snippet": str(snip)[:240],
            })
        handler._send_json({
            "ok": True,
            "query": query,
            "answer": answer_text,
            "sources": sources,
        })
        return True

    return False
