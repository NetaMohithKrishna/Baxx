"""POST route handlers for notes, RAG, and research endpoints."""

from __future__ import annotations

import base64
from http import HTTPStatus
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def handle_knowledge_rag_post(
    handler: Any,
    app: Any,
    path: str,
    data: dict[str, Any],
) -> bool:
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
        from core.turn_handler.followup_query import resolve_followup_query
        query = resolve_followup_query(query, app.baxx)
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
