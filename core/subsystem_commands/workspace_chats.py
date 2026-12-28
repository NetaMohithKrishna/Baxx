"""/persona and /chats subsystem command handlers."""

from __future__ import annotations

import re
from typing import Any

from core.output import emit


def _cmd_persona(baxx, rest):
    pm = getattr(baxx, "persona", None)
    if pm is None:
        from core.persona import PersonaManager
        pm = PersonaManager()
        baxx.persona = pm

    tokens = rest.strip().split(None, 1)
    action = tokens[0].lower() if tokens else "show"
    arg = tokens[1].strip() if len(tokens) > 1 else ""

    emit()
    if action in ("show", "status", ""):
        s = pm.state
        emit(f"  User Name:       {s.user_name or '(unknown)'}")
        emit(f"  Location:        {s.location or '(unset)'}")
        emit(f"  Tone:            {s.tone}")
        emit(f"  Expressiveness:  {s.expressiveness}")
        emit(f"  Current Mood:    {s.mood}")
        emit(f"  Emojis/ASCII:    emojis={'on' if s.use_emojis else 'off'}, ascii_art={'on' if s.use_ascii_art else 'off'}")
        if s.learned_preferences:
            emit(f"  Preferences ({len(s.learned_preferences)}):")
            for pref in s.learned_preferences[-5:]:
                emit(f"    - {pref}")
    elif action == "tone":
        if not arg:
            from core.persona import VALID_TONES
            emit(f"Usage: /persona tone <{'|'.join(VALID_TONES)}>")
        else:
            try:
                s = pm.set_tone(arg)
                emit(f"  Updated tone to: {s.tone}")
            except ValueError as exc:
                emit(f"  {exc}")
    elif action in ("express", "expressiveness"):
        if not arg:
            from core.persona import VALID_EXPRESSIVENESS
            emit(f"Usage: /persona express <{'|'.join(VALID_EXPRESSIVENESS)}>")
        else:
            try:
                s = pm.set_expressiveness(arg)
                emit(f"  Updated expressiveness to: {s.expressiveness} (emojis={'on' if s.use_emojis else 'off'}, ascii_art={'on' if s.use_ascii_art else 'off'})")
            except ValueError as exc:
                emit(f"  {exc}")
    elif action == "name":
        try:
            s = pm.set_user_name(arg)
            emit(f"  Updated user name to: {s.user_name or '(cleared)'}")
        except ValueError as exc:
            emit(f"  {exc}")
    elif action in ("city", "location"):
        try:
            s = pm.set_location(arg)
            emit(f"  Updated location to: {s.location or '(cleared)'}")
        except ValueError as exc:
            emit(f"  {exc}")
    elif action in ("emoji", "emojis"):
        low_arg = arg.lower()
        if low_arg in ("on", "true", "yes", "enable"):
            s = pm.set_use_emojis(True)
            emit("  Updated emojis: on (rare/natural only, never repeated every reply)")
        elif low_arg in ("off", "false", "no", "disable"):
            s = pm.set_use_emojis(False)
            emit("  Updated emojis: off (plain text only)")
        else:
            emit("Usage: /persona emojis <on|off>")
    elif action == "reset":
        pm.reset()
        emit("  Reset persona state to defaults.")
    else:
        emit("Usage: /persona [show|tone <val>|express <high|medium|low>|emojis <on|off>|name <val>|city <val>|reset]")
    emit()


def _cmd_chats(baxx, rest):
    """CLI handler for /chats [list|new|use|finish|save|delete]."""
    from core.chats import ChatStore

    cs = getattr(baxx, "chat_store", None)
    if cs is None:
        paths = getattr(baxx, "account_paths", None)
        cs = ChatStore(chats_dir=paths.chats_dir if paths else None)
        baxx.chat_store = cs

    text = (rest or "").strip()
    parts = text.split(maxsplit=1) if text else []
    action = parts[0].lower() if parts else "list"
    arg = parts[1].strip() if len(parts) > 1 else ""

    emit()
    if action in ("list", "ls", ""):
        view = cs.list_view()
        active_id = view["active_id"]
        recent = view["recent"]
        archived = view["archived"]
        emit(f"  Recent Chats (showing up to {len(recent)} / 5 latest):")
        for c in recent:
            mark = "*" if c["id"] == active_id else " "
            saved = " [saved]" if c.get("saved") else ""
            emit(f"  {mark} {c['id']}  {c.get('title', 'New Chat')} ({c.get('message_count', 0)} msgs){saved}")
        if archived:
            emit(f"  Archived (gzip compressed to save space): {len(archived)} older chat(s)")
            for c in archived[:10]:
                saved = " [saved]" if c.get("saved") else ""
                emit(f"    - {c['id']}  {c.get('title', 'Chat')} ({c.get('message_count', 0)} msgs, .json.gz){saved}")
    elif action in ("new", "create", "start"):
        from core.chats import PendingFeedbackError
        try:
            new_chat, prev_summary = cs.start_new_chat(require_feedback=True)
        except PendingFeedbackError as exc:
            summ = exc.summary or {}
            emit(f"  Cannot jump to a new chat yet: '{summ.get('title', summ.get('id', 'current chat'))}' is not closed.")
            emit(f"  Summary: {summ.get('summary', '')}")
            emit(f"  Please submit feedback first: `/chats save {summ.get('id', '')}` | `/chats remember {summ.get('id', '')}` | `/chats delete {summ.get('id', '')}`.")
            emit()
            return
        if hasattr(baxx, "sync_conversation_from_chat"):
            baxx.sync_conversation_from_chat([])
        if prev_summary:
            emit(f"  Previous chat ended: {prev_summary['id']} — {prev_summary.get('title')}")
            emit(f"  Summary: {prev_summary.get('summary')}")
        emit(f"  Active chat: {new_chat['id']} ({new_chat.get('title', 'New Chat')})")
    elif action in ("use", "switch", "open"):
        if not arg:
            emit("  Usage: /chats use <chat_id>")
        else:
            try:
                chat = cs.switch_chat(arg)
                if hasattr(baxx, "sync_conversation_from_chat"):
                    baxx.sync_conversation_from_chat(chat.get("messages") or [])
                note = " [uncompressed from .json.gz]" if chat.get("was_compressed") else ""
                emit(f"  Switched to chat {chat['id']}: {chat.get('title')} ({len(chat.get('messages') or [])} msgs){note}")
            except KeyError as exc:
                emit(f"  {exc}")
    elif action in ("finish", "end", "summary", "summarize"):
        target = arg or cs.get_active_chat()["id"]
        try:
            summ = cs.summarize_chat(target)
            emit(f"  Chat Summary ({summ['id']} — {summ.get('title')}):")
            emit(f"  {summ.get('summary')}")
            emit(f"  Choose: `/chats save {summ['id']}` to save, or `/chats delete {summ['id']}` to delete.")
        except KeyError as exc:
            emit(f"  {exc}")
    elif action in ("save", "keep"):
        target = arg or cs.get_active_chat()["id"]
        try:
            saved = cs.save_chat(target)
            emit(f"  Saved chat {saved['id']}: {saved.get('title')}")
        except KeyError as exc:
            emit(f"  {exc}")
    elif action in ("rename", "title"):
        rparts = arg.split(maxsplit=1) if arg else []
        if len(rparts) < 2:
            emit("  Usage: /chats rename <chat_id> <new title>")
        else:
            try:
                updated = cs.rename_chat(rparts[0], rparts[1])
                emit(f"  Renamed chat {updated['id']} -> {updated.get('title')}")
            except (KeyError, ValueError) as exc:
                emit(f"  {exc}")
    elif action in ("search", "find", "grep"):
        hits = cs.search_chats(arg)
        if not hits:
            emit(f"  No chats matching {arg!r}.")
        else:
            emit(f"  Matching Chats ({len(hits)}):")
            for c in hits:
                comp = " [.json.gz]" if c.get("compressed") else ""
                emit(f"  • {c['id']}  {c.get('title')}{comp} — {c.get('snippet')}")
    elif action in ("remember", "promote", "takeaway"):
        rparts = arg.split(maxsplit=1) if arg else []
        if rparts and rparts[0].startswith("chat_"):
            cid = rparts[0]
            custom_note = rparts[1] if len(rparts) > 1 else ""
        else:
            cid = cs.get_active_chat()["id"]
            custom_note = arg
        try:
            takeaway = (custom_note or "").strip() or cs.suggest_takeaway(cid)
            stored = False
            mem = getattr(baxx, "memory", None)
            if mem is not None and hasattr(mem, "remember"):
                stored = bool(mem.remember(takeaway, category="chat_takeaway"))
            cs.save_chat(cid)
            emit(f"  Chat {cid} saved." + (" Stored takeaway in long-term memory." if stored else " Takeaway already in memory or skipped."))
            emit(f"  Takeaway: {takeaway}")
        except (KeyError, PermissionError) as exc:
            emit(f"  {exc}")
    elif action in ("delete", "del", "rm", "remove"):
        target = arg or cs.get_active_chat()["id"]
        ok = cs.delete_chat(target)
        if ok:
            active = cs.get_active_chat()
            if hasattr(baxx, "sync_conversation_from_chat"):
                baxx.sync_conversation_from_chat(active.get("messages") or [])
            emit(f"  Deleted chat {target}. Active chat is now {active['id']}.")
        else:
            emit(f"  Chat {target!r} not found.")
    else:
        emit("  Usage: /chats [list | new | use <id> | finish [id] | save [id] | rename <id> <title> | search <q> | remember [id] | delete [id]]")
    emit()
