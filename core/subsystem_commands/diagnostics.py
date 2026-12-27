"""Reports, curiosity, skills, adaptive learning, eval, training, traces, and feedback commands."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from core.output import emit

logger = logging.getLogger(__name__)

def _cmd_report(baxx, rest: str):
    """Store or inspect full debugging reports (/report [note|list|show <id|latest>|clear])."""
    from core.reports import ReportManager, VALID_REPORT_REASONS, build_debug_snapshot

    rm = getattr(baxx, "report_manager", None)
    if rm is None:
        paths = getattr(baxx, "account_paths", None)
        rm = ReportManager(path=paths.reports_file if paths else None)
        baxx.report_manager = rm

    text = (rest or "").strip()
    parts = text.split(maxsplit=1) if text else []
    action = parts[0].lower() if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""

    emit()
    if action in ("list", "ls"):
        items = rm.list_reports(limit=20)
        if not items:
            emit(f"  No debug reports stored in {rm.path}.")
        else:
            emit(f"  Stored Debug Reports ({len(items)}) in {rm.path}:")
            for item in items:
                p_snip = str(item.get("prompt") or "")[:48].replace("\n", " ")
                ce = item.get("coding_execution") or {}
                ce_note = f" failed={len(ce.get('failed_items') or [])}" if ce else ""
                emit(
                    f"  • {item.get('report_id')} [{item.get('reason')}] "
                    f"route={item.get('route') or 'unknown'}{ce_note} prompt={p_snip!r}"
                )
    elif action in ("show", "inspect", "view"):
        target = arg or "latest"
        items = rm.list_reports(limit=50)
        entry = (items[0] if items else None) if target == "latest" else rm.get_report(target)
        if entry is None:
            emit(f"  Report {target!r} not found.")
        else:
            import json as _json
            emit(_json.dumps(entry, indent=2, ensure_ascii=False))
    elif action == "clear":
        ok = rm.clear_reports()
        emit("  Cleared debug reports for active account." if ok else "  No report file to clear.")
    else:
        reason = "incorrect_output"
        note = text
        if action in VALID_REPORT_REASONS:
            reason = action
            note = arg
        if hasattr(baxx, "report_last"):
            saved = baxx.report_last(reason=reason, note=note)
        else:
            trace = getattr(baxx, "_last_turn_trace", None) or getattr(baxx, "_current_trace", None)
            entry = build_debug_snapshot(baxx, reason=reason, note=note, trace=trace)
            saved = rm.save_report(entry)
        tel = saved.get("telemetry") or {}
        emit(f"  Saved Debug Report : {saved.get('report_id')}")
        emit(f"  Account / Route    : {(saved.get('account') or {}).get('id', 'account_1')} / {saved.get('route') or 'unknown'}")
        emit(f"  Tools / MCP Active : {len([t for t in saved.get('tools', []) if t.get('active')])} active tools, {len([m for m in saved.get('mcp_servers', []) if m.get('enabled')])} enabled MCP servers")
        emit(f"  Telemetry          : {tel.get('total_tokens', 0)} tokens, {tel.get('total_time_ms', 0)} ms")
        emit(f"  Stored at          : {rm.path}")
    emit()


def _cmd_curiosity(baxx, rest: str):
    """Toggle or inspect Baxx's gated curiosity engine (/curiosity [on|off|status|clear|mute <topic>|unmute <topic>])."""
    adp = getattr(baxx, "adaptive", None)
    if adp is None:
        emit("  Adaptive subsystem is not initialized.")
        return
    toks = rest.strip().split()
    act = toks[0].lower() if toks else "status"
    arg = toks[1].strip() if len(toks) > 1 else ""
    emit()
    if act == "on":
        st = adp.curiosity.set_enabled(True)
        emit(f"  Curiosity enabled (cooldown={st['cooldown_turns']} turns, max_queue={st.get('max_queue', 5)}, ttl={st.get('ttl_turns', 20)} turns, queued={len(st['queued'])}).")
    elif act == "off":
        adp.curiosity.set_enabled(False)
        emit("  Curiosity disabled.")
    elif act == "clear":
        adp.curiosity.clear()
        emit("  Cleared queued curiosity questions.")
    elif act == "mute" and arg:
        st = adp.curiosity.mute_topic(arg)
        emit(f"  Muted curiosity topic '{arg}'. Muted total: {len(st.get('muted_topics') or [])}.")
    elif act == "unmute" and arg:
        adp.curiosity.unmute_topic(arg)
        emit(f"  Unmuted curiosity topic '{arg}'.")
    else:
        st = adp.curiosity.status()
        emit(
            f"  Enabled: {st['enabled']} | Cooldown: {st['turns_since_last']}/{st['cooldown_turns']}"
            f" | Queue: {len(st['queued'])}/{st.get('max_queue', 5)} (TTL {st.get('ttl_turns', 20)} turns)"
            f" | Answered: {st['answered_count']}"
        )
        muted = st.get("muted_topics") or []
        if muted:
            emit(f"  Muted topics: {', '.join(muted)}")
        for q in st["queued"][:5]:
            why = f"  ({q['reason']})" if q.get("reason") else ""
            emit(f"   - [{q['topic']}] {q['question']}{why}")
        stats = st.get("topic_stats") or {}
        if stats:
            summary = ", ".join(
                f"{k}(ask={v.get('asked', 0)},ans={v.get('answered', 0)},skip={v.get('skipped', 0)},dis={v.get('dismissed', 0)})"
                for k, v in sorted(stats.items())[:8]
            )
            emit(f"  Topic stats: {summary}")
    emit()


def _cmd_skill(baxx, rest: str):
    """Manage learned SKILL.md workflows (/skill [list|save <name> | <triggers> | <instructions>|delete <name>])."""
    adp = getattr(baxx, "adaptive", None)
    if adp is None:
        emit("  Adaptive subsystem is not initialized.")
        return
    raw = (rest or "").strip()
    parts = raw.split(maxsplit=1)
    act = parts[0].lower() if parts else "list"
    arg = parts[1].strip() if len(parts) > 1 else ""
    emit()
    if act == "save":
        segs = [s.strip() for s in arg.split("|", 2)]
        if len(segs) < 3:
            emit("  Usage: /skill save <name> | <trigger1, trigger2> | <instructions>")
        else:
            sk = adp.skills.save_skill(segs[0], triggers=segs[1], instructions=segs[2])
            emit(f"  Saved SKILL.md '{sk['name']}' (triggers: {', '.join(sk['triggers'])})")
    elif act == "delete":
        ok = adp.skills.delete_skill(arg)
        emit(f"  Deleted skill '{arg}': {ok}")
    else:
        skills = adp.skills.list_skills()
        if not skills:
            emit("  No learned SKILL.md workflows saved yet.")
        for sk in skills:
            emit(f"  - {sk['name']} ({', '.join(sk['triggers'])}): {sk['instructions'][:90]}")
    emit()


def _cmd_adaptive(baxx, rest: str):
    """Inspect continuity context, skills, curiosity queue, and curated feedback dataset."""
    adp = getattr(baxx, "adaptive", None)
    if adp is None:
        emit("  Adaptive subsystem is not initialized.")
        return
    st = adp.status()
    ds = st["dataset"]
    emit()
    emit("  [Adaptive Continuity & Learning]")
    emit("  Context brief:", st["continuity"]["brief"] or "(empty)")
    emit("  Learned skills:", len(st["skills"]))
    emit("  Curiosity queued/answered:", f"{len(st['curiosity']['queued'])} / {st['curiosity']['answered_count']}")
    emit("  Feedback counts:", ds["feedback_counts"], "| Training pairs:", ds["training_pairs"])
    emit()


def _cmd_eval(baxx, rest: str):
    """Run offline eval regression gate (/eval [--live])."""
    eg = getattr(baxx, "eval_gate", None)
    if eg is None:
        emit("  EvalRegressionGate is not initialized.")
        return
    check_live = "--live" in (rest or "").lower()
    res = eg.run(candidate_label="cli", baxx=baxx, check_live_llm=check_live)
    emit()
    status_lbl = "PASSED" if res["passed"] else "FAILED"
    emit(f"  [Eval Gate: {status_lbl}] {res['passed_count']}/{res['total_count']} (score={res['score']})")
    for f_item in res.get("failed") or []:
        emit(f"   - FAIL {f_item['name']}: {f_item['detail']}")
    emit()


def _cmd_train(baxx, rest: str):
    """Manage dataset curation, local 1.5B QLoRA, and GGUF LoRA adapters (/train [status|collect|run|adapters|activate <file>|rollback])."""
    from core.training import detect_training_readiness

    curator = getattr(baxx, "curator", None)
    lora_mgr = getattr(baxx, "lora_manager", None)
    adp = getattr(baxx, "adaptive", None)
    if curator is None or lora_mgr is None:
        emit("  Training subsystem is not initialized.")
        return
    toks = (rest or "").strip().split()
    act = toks[0].lower() if toks else "status"
    arg = " ".join(toks[1:]).strip() if len(toks) > 1 else ""
    emit()
    if act in ("collect", "prepare", "export"):
        from core.agents.lessons import DEFAULT_LESSONS_PATH
        lessons_p = getattr(getattr(baxx, "account_paths", None), "root", None)
        man = curator.collect_and_export(
            skills=adp.skills.list_skills() if adp else None,
            lessons_path=os.environ.get("BAXX_CODING_LESSONS_FILE") or DEFAULT_LESSONS_PATH,
            chats_dir=getattr(getattr(baxx, "chat_store", None), "chats_dir", None),
        )
        emit(f"  Curated {man['total_examples']} unique example(s): train={man['train_count']}, val={man['val_count']}")
        emit(f"  7B Colab script: {man['colab_7b_script']}")
        if man.get("total_examples", 0) == 0:
            emit("  Warning: 0 training examples exported (give 👍/Teach feedback or record lessons first).")
    elif act == "run":
        man = curator.load_manifest()
        res = lora_mgr.run_local_1_5b_qlora(
            man.get("train_file") or curator.train_path,
            force="--force" in (rest or "").lower(),
            runtime=getattr(baxx, "runtime", None),
            baxx=baxx,
        )
        emit(" ", res)
    elif act == "adapters":
        items = lora_mgr.list_adapters()
        if not items:
            emit(f"  No .gguf LoRA adapters in {lora_mgr.adapters_dir}")
        for it in items:
            mark = " [ACTIVE]" if it["active"] else ""
            emit(f"  - {it['name']} ({it['size_mb']} MB){mark}")
    elif act == "activate":
        if not arg:
            emit("  Usage: /train activate <adapter.gguf>")
        else:
            res = lora_mgr.activate_adapter(arg, runtime=getattr(baxx, "runtime", None), baxx=baxx)
            emit(" ", res)
    elif act == "rollback":
        res = lora_mgr.rollback_or_clear(runtime=getattr(baxx, "runtime", None))
        emit("  Active adapter now:", res.get("active_adapter") or "(none)")
    else:
        rd = detect_training_readiness()
        man = curator.load_manifest()
        emit("  Readiness:", rd)
        emit("  Dataset manifest:", man)
        emit("  Active adapter:", lora_mgr.get_active_adapter() or "(none)")
        if man.get("total_examples", 0) == 0 and adp is not None:
            try:
                fstats = adp.feedback.stats()
                pending_pairs = int(fstats.get("training_pairs") or 0)
                if pending_pairs > 0:
                    emit(f"  Note: {pending_pairs} training pair(s) ready in {fstats.get('dataset_file')}; run `/train prepare` to export train.jsonl / val.jsonl.")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/subsystem_commands.py: %s", exc)
    emit()


def _cmd_traces(baxx, rest: str):
    """Inspect live and persisted execution traces (/traces [list [q]|show <id|latest>|last|clear])."""
    ts = getattr(baxx, "trace_store", None)
    if ts is None:
        from core.trace_store import TraceDocumentStore
        acct_paths = getattr(baxx, "account_paths", None)
        traces_dir = (acct_paths.root / "traces") if acct_paths is not None else None
        ts = TraceDocumentStore(traces_dir=traces_dir)
        baxx.trace_store = ts

    parts = (rest or "").strip().split(maxsplit=1)
    act = parts[0].lower() if parts else "list"
    arg = parts[1].strip() if len(parts) > 1 else ""
    if act in ("last", "latest"):
        act, arg = "show", "latest"

    emit()
    if act == "clear":
        removed = ts.clear_documents()
        emit(f"  Cleared {removed} trace file(s).")
    elif act == "show":
        target = arg or "latest"
        if target in ("latest", "last"):
            rows = ts.list_documents(limit=1)
            if not rows:
                emit("  No saved traces yet.")
                emit()
                return
            target = str(rows[0]["trace_id"])
        try:
            doc = ts.get_document(target)
        except (KeyError, ValueError) as exc:
            emit(f"  Trace error: {exc}")
            emit()
            return
        tr = doc["trace"]
        emit(f"  Trace   : {doc['trace_id']} ({tr.get('timestamp_local') or tr.get('timestamp_utc')})")
        emit(f"  Route   : {tr.get('route')} | Intent: {tr.get('intent')} | Duration: {tr.get('duration_ms')} ms")
        emit(f"  Files   : {doc['md_file']}")
        tcalls = tr.get("tool_calls") or []
        emit(f"  Tools   : {len(tcalls)} call(s)")
        for tc in tcalls[:12]:
            emit(f"    - [{tc.get('stage')}] {tc.get('tool')}: status={tc.get('status')} ({tc.get('action')})")
        emit("  Steps   :")
        for st in (tr.get("steps") or [])[:25]:
            emit(f"    {st.get('seq'):>2}. [{st.get('stage')}] {st.get('action')} ({st.get('elapsed_ms')} ms)")
    else:
        q = arg if act == "list" else (rest or "").strip()
        rows = ts.list_documents(limit=15, q=q)
        if not rows:
            emit("  No matching saved traces found.")
        else:
            emit(f"  Saved Traces (showing {len(rows)}):")
            for r in rows:
                t_ms = r.get("duration_ms") or 0
                t_calls = r.get("tool_calls_count") or 0
                emit(
                    f"  - {r.get('trace_id')} [{r.get('route') or '-'}] "
                    f"{t_ms}ms tools={t_calls} | {(r.get('prompt_preview') or '')[:60]}"
                )
    emit()


def _cmd_feedback(baxx, rest: str):
    """Rate or teach the last reply from CLI (/feedback [up|down|teach <note_or_reply>])."""
    adp = getattr(baxx, "adaptive", None)
    if adp is None or getattr(adp, "feedback", None) is None:
        emit("  Adaptive feedback store is not initialized.")
        return

    raw = (rest or "").strip()
    parts = raw.split(maxsplit=1)
    act = parts[0].lower() if parts else "status"
    arg = parts[1].strip() if len(parts) > 1 else ""

    emit()
    if act in ("status", "stats"):
        st = adp.feedback.stats()
        emit("  Feedback counts:", st.get("feedback_counts"))
        emit("  Training pairs :", st.get("training_pairs"))
        emit()
        return

    rating_map = {"up": "up", "good": "up", "+": "up", "down": "down", "bad": "down", "-": "down", "teach": "correct", "correct": "correct"}
    rating = rating_map.get(act)
    if not rating:
        emit("  Usage: /feedback [status|up [note]|down [note]|teach <corrected reply>]")
        emit()
        return

    tr = getattr(baxx, "_last_turn_trace", None) if isinstance(getattr(baxx, "_last_turn_trace", None), dict) else {}
    last_prompt = str(tr.get("user_prompt") or "").strip()
    last_output = str(tr.get("output") or "").strip()
    last_route = str(tr.get("route") or "").strip()
    if (not last_prompt or not last_output) and getattr(baxx, "conversation", None) is not None:
        msgs = list(baxx.conversation.get_messages() or [])
        for m in reversed(msgs):
            r = m.get("role") if isinstance(m, dict) else getattr(m, "role", "")
            c = m.get("content", "") if isinstance(m, dict) else getattr(m, "content", "")
            if r == "assistant" and not last_output:
                last_output = str(c or "").strip()
            elif r == "user" and not last_prompt:
                last_prompt = str(c or "").strip()
            if last_prompt and last_output:
                break

    if not last_prompt or not last_output:
        emit("  No completed exchange yet to rate.")
        emit()
        return

    if rating == "correct" and not arg:
        emit("  Usage: /feedback teach <corrected reply text>")
        emit()
        return

    res = adp.feedback.record_feedback(
        rating=rating,
        prompt=last_prompt,
        output=last_output,
        corrected_output=arg if rating == "correct" else "",
        note=arg if rating != "correct" else "CLI teach correction",
        route=last_route,
        persona=getattr(baxx, "persona", None),
    )
    emit(f"  Recorded '{rating}' feedback (saved_training_pair={res.get('saved_training_pair')}). Stats: {res.get('stats')}")
    emit()
