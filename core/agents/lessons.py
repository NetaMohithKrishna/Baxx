"""Coding lessons store — closes the self-correction loop from past coding reports.

Distills actionable, concise coding lessons from stashed `coding_execution` failure
reports (in `ReportManager`) and successful error recoveries, stores them per-account
with 0600 permissions, and retrieves only the top matching lessons to inject BEFORE
task planning (`TaskDecomposer`) and code generation (`AgentExecutor`).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.config import BASE_DIR
from core.integration.security import redact_secrets

DEFAULT_LESSONS_PATH = BASE_DIR / "data" / "coding_lessons.jsonl"

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "code", "create", "do",
    "error", "fail", "failed", "file", "files", "fix", "for", "from", "function",
    "implement", "in", "into", "is", "it", "make", "of", "on", "or", "pass",
    "python", "run", "script", "test", "tests", "that", "the", "this", "to",
    "update", "use", "with", "write",
}

_MAX_STORED_LESSONS = 200
_NAME_ERR_RE = re.compile(r"NameError:\s*name\s+['\"]([^'\"]+)['\"]\s+is\s+not\s+defined")
_MOD_ERR_RE = re.compile(r"(?:ModuleNotFoundError|ImportError):\s*No module named\s+['\"]([^'\"]+)['\"]")
_FILE_TOKEN_RE = re.compile(r"[A-Za-z0-9_./-]+\.(?:py|js|ts|html|css|sh)\b")


def _extract_keywords(text: str) -> list[str]:
    words = re.findall(r"[A-Za-z0-9_]{3,}", (text or "").lower())
    out: list[str] = []
    seen: set[str] = set()
    for w in words:
        if w in _STOPWORDS or w.isdigit() or w in seen:
            continue
        seen.add(w)
        out.append(w)
        if len(out) >= 16:
            break
    return out


def _distill_rule(error_text: str, description: str, files: list[str]) -> tuple[str, str]:
    """Return `(error_type, concise_rule)` from a coding failure traceback/message."""
    err = redact_secrets(error_text or "")
    target_label = ", ".join(files[:3]) if files else "target file"

    m_mod = _MOD_ERR_RE.search(err)
    if m_mod:
        mod = m_mod.group(1)
        return (
            "ImportError",
            f"Do not import missing module '{mod}' for {target_label}; use stdlib or matching local filenames.",
        )

    m_name = _NAME_ERR_RE.search(err)
    if m_name:
        sym = m_name.group(1)
        return (
            "NameError",
            f"Define or import '{sym}' explicitly in {target_label} before referencing it.",
        )

    low = err.lower()
    if "syntaxerror" in low or "indentationerror" in low or "py_compile" in low:
        return (
            "SyntaxError",
            f"Verify valid Python syntax, balanced brackets, and indentation in {target_label}.",
        )
    if "typeerror" in low and ("argument" in low or "positional" in low or "keyword" in low):
        return (
            "TypeError",
            f"Match exact function/class parameter signatures between implementation and tests for {target_label}.",
        )
    if "timed out" in low or "timeoutexpired" in low or "eof when reading a line" in low:
        return (
            "TimeoutOrInput",
            f"Guard interactive input/while-True loops under `if __name__ == '__main__':` in {target_label}.",
        )
    if "assertionerror" in low or "assert " in low:
        lines = [ln.strip() for ln in err.splitlines() if "assert" in ln.lower() or "expected" in ln.lower()]
        hint = lines[-1][:110] if lines else "return values and edge cases"
        return (
            "AssertionError",
            f"Verify contract & edge cases in {target_label} (prior test failure: {hint}).",
        )

    # Generic fallback using last concise non-empty error line
    tail = ""
    for ln in reversed(err.splitlines()):
        s = ln.strip()
        if s and not s.startswith(("File ", "Traceback", "=", "-")):
            tail = s[:120]
            break
    desc_snip = (description or "").strip()[:70]
    if tail:
        return ("CodingFailure", f"Avoid '{tail}' when implementing {target_label} ({desc_snip}).")
    return ("CodingFailure", f"Double-check implementation & test contract for {target_label} ({desc_snip}).")


def extract_lessons_from_report(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract concise lessons from a `coding_execution` debug report entry."""
    if not isinstance(report, dict):
        return []
    ce = report.get("coding_execution")
    if not isinstance(ce, dict):
        return []
    failed = ce.get("failed_items") or []
    if not isinstance(failed, list) or not failed:
        return []

    rid = str(report.get("report_id") or "")
    ts = str(report.get("timestamp_utc") or datetime.now(timezone.utc).isoformat())
    source_prompt = str(report.get("prompt") or "")
    lessons: list[dict[str, Any]] = []

    for fi in failed:
        if not isinstance(fi, dict):
            continue
        desc = str(fi.get("description") or "").strip()
        kind = str(fi.get("kind") or "code").strip().lower()
        files = [str(f).strip() for f in (fi.get("files") or []) if str(f).strip()]
        if not files:
            files = _FILE_TOKEN_RE.findall(desc)[:4]

        # Collect best error text across attempts + final error
        err_parts: list[str] = []
        if fi.get("error"):
            err_parts.append(str(fi["error"]))
        for att in fi.get("attempts") or []:
            if isinstance(att, dict) and att.get("result_preview"):
                err_parts.append(str(att["result_preview"]))
        err_blob = "\n".join(err_parts)

        err_type, rule = _distill_rule(err_blob, desc, files)
        # Do not pollute future prompts with fragile raw assertion/mock trace snippets from failed attempts;
        # keep actionable structural rules (ImportError/NameError/SyntaxError/TypeError/TimeoutOrInput).
        if err_type == "CodingFailure":
            continue
        if err_type == "AssertionError" and any(tok in rule for tok in ("MagicMock", "assert 4 == 6", "side_effect", "with patch")):
            continue
        kw = _extract_keywords(f"{source_prompt} {desc} {' '.join(files)} {err_type}")
        lessons.append({
            "source_report_id": rid,
            "timestamp_utc": ts,
            "kind": kind,
            "files": files[:6],
            "keywords": kw,
            "error_type": err_type,
            "lesson": redact_secrets(rule)[:240],
            "hits": 1,
        })
    return lessons


class CodingLessonsStore:
    """Stores distilled coding lessons per account and retrieves relevant warnings."""

    def __init__(
        self,
        path: str | Path | None = None,
        report_manager: Any = None,
    ) -> None:
        self.report_manager = report_manager
        if path is not None:
            self.path = Path(path)
        elif report_manager is not None and getattr(report_manager, "path", None):
            self.path = Path(report_manager.path).with_name("coding_lessons.jsonl")
        elif os.environ.get("BAXX_CODING_LESSONS_FILE"):
            self.path = Path(os.environ["BAXX_CODING_LESSONS_FILE"])
        else:
            self.path = DEFAULT_LESSONS_PATH

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        items: list[dict[str, Any]] = []
        for ln in lines:
            if not ln.strip():
                continue
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict) and obj.get("lesson"):
                    items.append(obj)
            except json.JSONDecodeError:
                continue
        return items

    def _save_all(self, items: list[dict[str, Any]]) -> None:
        trimmed = items[-_MAX_STORED_LESSONS:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = "".join(json.dumps(it, ensure_ascii=False) + "\n" for it in trimmed)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, payload.encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp, self.path)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    @staticmethod
    def _norm_key(entry: dict[str, Any]) -> tuple[str, str]:
        return (
            str(entry.get("error_type") or "").lower(),
            re.sub(r"\s+", " ", str(entry.get("lesson") or "").strip().lower()),
        )

    def add_lessons(self, new_entries: list[dict[str, Any]]) -> int:
        if not new_entries:
            return 0
        existing = self._load()
        index = {self._norm_key(it): idx for idx, it in enumerate(existing)}
        added = 0
        changed = False
        for raw in new_entries:
            clean = dict(raw)
            clean["lesson"] = redact_secrets(str(clean.get("lesson") or "").strip())[:240]
            if not clean["lesson"]:
                continue
            key = self._norm_key(clean)
            if key in index:
                cur = existing[index[key]]
                cur["hits"] = int(cur.get("hits", 1)) + 1
                cur["timestamp_utc"] = clean.get("timestamp_utc") or cur.get("timestamp_utc")
                if clean.get("source_report_id"):
                    cur["source_report_id"] = clean["source_report_id"]
                merged_files = list(dict.fromkeys([*(cur.get("files") or []), *(clean.get("files") or [])]))
                cur["files"] = merged_files[:6]
                merged_kw = list(dict.fromkeys([*(cur.get("keywords") or []), *(clean.get("keywords") or [])]))
                cur["keywords"] = merged_kw[:20]
                changed = True
            else:
                existing.append(clean)
                index[key] = len(existing) - 1
                added += 1
                changed = True
        if changed:
            self._save_all(existing)
        return added

    def record_from_report(self, report: dict[str, Any]) -> int:
        extracted = extract_lessons_from_report(report)
        return self.add_lessons(extracted)

    def record_recovery(
        self,
        item: Any,
        failure_summary: str,
        recovery_stage: str,
    ) -> int:
        """Record a lesson when a coding item initially failed and later recovered."""
        desc = str(getattr(item, "description", "") or "")
        files = [str(f) for f in (getattr(item, "files", None) or []) if str(f).strip()]
        if not files:
            files = _FILE_TOKEN_RE.findall(desc)[:4]
        err_type, rule = _distill_rule(failure_summary, desc, files)
        entry = {
            "source_report_id": f"recovered:{recovery_stage}",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "kind": getattr(getattr(item, "kind", None), "value", "code"),
            "files": files[:6],
            "keywords": _extract_keywords(f"{desc} {' '.join(files)} {err_type}"),
            "error_type": err_type,
            "lesson": rule,
            "hits": 1,
        }
        return self.add_lessons([entry])

    def sync_from_reports(self, limit: int = 50) -> int:
        """Index any failed coding reports already in ReportManager not yet converted to lessons."""
        if self.report_manager is None or not callable(getattr(self.report_manager, "list_reports", None)):
            return 0
        reports = self.report_manager.list_reports(limit=limit) or []
        if not reports:
            return 0
        existing = self._load()
        seen_rids = {str(it.get("source_report_id") or "") for it in existing if it.get("source_report_id")}
        batch: list[dict[str, Any]] = []
        for rep in reports:
            rid = str(rep.get("report_id") or "")
            if rid and rid in seen_rids:
                continue
            batch.extend(extract_lessons_from_report(rep))
        return self.add_lessons(batch)

    def list_lessons(self, limit: int = 50) -> list[dict[str, Any]]:
        self.sync_from_reports(limit=max(limit, 50))
        items = self._load()
        return list(reversed(items[-limit:]))

    def relevant_lessons(
        self,
        prompt: str,
        files: list[str] | None = None,
        limit: int = 4,
    ) -> list[dict[str, Any]]:
        """Rank stored coding lessons by filename overlap, keyword overlap, and recurrence."""
        self.sync_from_reports(limit=50)
        items = self._load()
        if not items or limit <= 0:
            return []

        query_files = {Path(f).name.lower() for f in (files or []) if f}
        query_files.update(Path(f).name.lower() for f in _FILE_TOKEN_RE.findall(prompt or ""))
        query_stems = {Path(f).stem.lower() for f in query_files}
        query_kw = set(_extract_keywords(prompt or ""))

        scored: list[tuple[float, int, dict[str, Any]]] = []
        for idx, it in enumerate(items):
            lfiles = {Path(f).name.lower() for f in (it.get("files") or []) if f}
            lstems = {Path(f).stem.lower() for f in lfiles}
            lkw = {str(k).lower() for k in (it.get("keywords") or [])}

            score = 0.0
            score += 5.0 * len(query_files & lfiles)
            score += 3.0 * len(query_stems & lstems)
            score += 1.5 * len(query_kw & lkw)
            # Small tie-breaker for recurring mistakes and recency
            score += min(int(it.get("hits", 1)), 5) * 0.25 + (idx / max(len(items), 1)) * 0.1
            scored.append((score, idx, it))

        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        # Prefer lessons that actually match context; keep at most 1 general recent rule if zero keyword matches
        matched = [it for sc, _, it in scored if sc >= 1.5]
        if matched:
            return matched[:limit]
        return [it for _, _, it in scored[: min(2, limit)]]

    def format_for_prompt(
        self,
        prompt: str,
        files: list[str] | None = None,
        limit: int = 4,
        max_chars: int = 550,
    ) -> str:
        """Render a compact reminder block for TaskDecomposer or AgentExecutor prompts."""
        chosen = self.relevant_lessons(prompt, files=files, limit=limit)
        if not chosen:
            return ""
        lines = ["Lessons from past coding failures (apply proactively before writing code):"]
        total = len(lines[0])
        for it in chosen:
            line = f"- [{it.get('error_type', 'Rule')}] {it.get('lesson', '')}"
            if total + len(line) + 1 > max_chars:
                break
            lines.append(line)
            total += len(line) + 1
        return "\n".join(lines) if len(lines) > 1 else ""
