"""Lightweight direct LLM coding backend (no Aider/subprocess overhead).

Calls Baxx's resolved provider `/chat/completions` endpoint directly with a
minimal surgical prompt, validates target paths within the workspace, checks
Python syntax via `ast.parse`, and applies updated files cleanly.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from .base import AgentBackend, AgentResult
from .guardrails import WorkspaceSnapshot, validate_generated_python


_FILE_BLOCK_RE = re.compile(
    r"(?:^|\n)#{1,4}\s*FILE:\s*([^\n`]+?)\s*\n```[A-Za-z0-9_+-]*\n(.*?)```",
    re.S,
)
_ANY_FENCE_RE = re.compile(r"```(?:[A-Za-z0-9_+-]+)?\s*\n(.*?)```", re.S)
_SEARCH_REPLACE_RE = re.compile(
    r"<<<SEARCH\r?\n(.*?)\r?\n===\r?\n(.*?)\r?\n>>>REPLACE",
    re.S,
)


_VALID_PRIVACY_LEVELS = ("local_only", "no_training", "any_free", "any")


def resolve_coding_privacy_level() -> str:
    """Resolve privacy tier for coding agent cloud escalation (inherits BAXX_PRIVACY_LEVEL; fails closed to `local_only`)."""
    explicit_coding = os.environ.get("BAXX_CODING_PRIVACY_LEVEL", "").strip().lower()
    if explicit_coding in _VALID_PRIVACY_LEVELS:
        return explicit_coding
    global_lvl = os.environ.get("BAXX_PRIVACY_LEVEL", "").strip().lower()
    if global_lvl in _VALID_PRIVACY_LEVELS:
        return global_lvl
    return "local_only"


class DirectCodeBackend(AgentBackend):
    """Low-overhead coding backend using direct OpenAI-compatible chat calls."""

    name = "direct"

    def __init__(
        self,
        chain: str | None = "coding",
        per_candidate_timeout: int = 120,
        skip_local_on_retry: bool = False,
    ) -> None:
        self.chain = chain
        self.per_candidate_timeout = per_candidate_timeout
        self.skip_local_on_retry = skip_local_on_retry
        self._resolver = None

    def available(self) -> bool:
        return True

    def _get_resolver(self):
        if self._resolver is None:
            from core.providers import (
                ChainManager,
                ChainResolver,
                HealthChecker,
                QuotaTracker,
            )
            from core.providers.registry import default_registry

            self._resolver = ChainResolver(
                registry=default_registry(),
                chains=ChainManager(),
                quota=QuotaTracker(),
                privacy_level=resolve_coding_privacy_level(),
            )
        return self._resolver

    @staticmethod
    def _validate_workspace(cwd: str, files: list[str]) -> Path:
        """Ensure all target paths stay inside the designated workspace."""
        ws = Path(cwd).resolve()
        ws.mkdir(parents=True, exist_ok=True)
        for rel in files:
            target = (ws / rel).resolve() if not Path(rel).is_absolute() else Path(rel).resolve()
            try:
                target.relative_to(ws)
            except ValueError:
                raise PermissionError(
                    f"Code write restricted: file {rel!r} is outside workspace {ws}"
                )
        return ws

    @staticmethod
    def _chat_completion(
        base_url: str,
        api_key: str,
        model_id: str,
        messages: list[dict[str, str]],
        timeout: int,
        max_tokens: int | None = None,
        temperature: float = 0.1,
    ) -> str:
        url = base_url.rstrip("/") + "/chat/completions"
        payload: dict = {
            "model": model_id,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/agents/direct_backend.py: %s", exc)
            if exc.code == 400 and max_tokens is not None and "context" in err_body.lower():
                payload.pop("max_tokens", None)
                retry_req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {api_key}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(retry_req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
            else:
                raise urllib.error.HTTPError(exc.url, exc.code, f"{exc.reason} ({err_body[:200]})", exc.headers, None) from exc
        obj = json.loads(raw)
        choices = obj.get("choices") or []
        if not choices:
            raise ValueError("LLM returned no choices")
        msg = choices[0].get("message") or {}
        content = (msg.get("content") or "").strip()
        if not content:
            raise ValueError("LLM returned empty content")
        # Bounded multi-chunk tail-anchor continuation when a coding response hits max_tokens.
        if choices[0].get("finish_reason") == "length":
            from core.continuation import generate_with_continuation

            def _gen_chunk(cont_prompt: str) -> tuple[str, bool]:
                cont_payload = dict(payload)
                cont_payload["messages"] = list(payload.get("messages") or []) + [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": cont_prompt},
                ]
                cont_req = urllib.request.Request(
                    url,
                    data=json.dumps(cont_payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {api_key}",
                    },
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(cont_req, timeout=timeout) as resp:
                        cont_obj = json.loads(resp.read().decode("utf-8", errors="replace"))
                    cont_choices = cont_obj.get("choices") or []
                    if not cont_choices:
                        return "", False
                    txt = ((cont_choices[0].get("message") or {}).get("content") or "").strip()
                    hit_lim = cont_choices[0].get("finish_reason") == "length"
                    return txt, hit_lim
                except (OSError, ValueError, KeyError, IndexError):
                    return "", False

            first_hit = True
            _calls = [0]

            def _wrapped(p: str) -> tuple[str, bool]:
                _calls[0] += 1
                if _calls[0] == 1:
                    return content, first_hit
                return _gen_chunk(p)

            c_res = generate_with_continuation(_wrapped, "", fmt="markdown", max_continuations=3)
            if c_res.text:
                content = c_res.text
        return content

    @staticmethod
    def _apply_search_replace_hunks(original_text: str, section_text: str) -> str | None:
        hunks = _SEARCH_REPLACE_RE.findall(section_text)
        if not hunks:
            return None
        updated = original_text
        for old, new in hunks:
            if not old:
                return None
            if old in updated:
                updated = updated.replace(old, new, 1)
                continue
            old_trimmed = old.strip("\r\n")
            if old_trimmed and old_trimmed in updated:
                updated = updated.replace(old_trimmed, new.strip("\r\n"), 1)
                continue
            return None
        return updated if updated.endswith("\n") else (updated + "\n")

    @classmethod
    def _extract_file_updates(
        cls,
        response: str,
        allowed_files: list[str],
        ws: Path | None = None,
    ) -> dict[str, str]:
        """Parse targeted `<<<SEARCH / === / >>>REPLACE` hunks or `### FILE: path` / fenced code blocks."""
        updates: dict[str, str] = {}
        allowed_norm = {f.lstrip("./"): f for f in allowed_files}

        if "<<<SEARCH" in response and ">>>REPLACE" in response and ws is not None:
            file_hdr_re = re.compile(r"(?:^|\n)#{1,4}\s*FILE:\s*([^\n`]+?)\s*\n", re.S)
            hdr_matches = list(file_hdr_re.finditer(response))
            if hdr_matches:
                for idx, hm in enumerate(hdr_matches):
                    clean = hm.group(1).strip().strip("`'\"").lstrip("./")
                    target = allowed_norm.get(clean) or (allowed_files[0] if len(allowed_files) == 1 else None)
                    if target is None:
                        continue
                    end_pos = hdr_matches[idx + 1].start() if idx + 1 < len(hdr_matches) else len(response)
                    sec = response[hm.end():end_pos]
                    fp = ws / target
                    if fp.is_file():
                        patched = cls._apply_search_replace_hunks(fp.read_text(encoding="utf-8", errors="replace"), sec)
                        if patched is not None:
                            updates[target] = patched
            elif len(allowed_files) == 1:
                fp = ws / allowed_files[0]
                if fp.is_file():
                    patched = cls._apply_search_replace_hunks(fp.read_text(encoding="utf-8", errors="replace"), response)
                    if patched is not None:
                        updates[allowed_files[0]] = patched
            if updates:
                return updates

        for raw_path, code in _FILE_BLOCK_RE.findall(response):
            clean = raw_path.strip().strip("`'\"").lstrip("./")
            target = allowed_norm.get(clean)
            if target is None and len(allowed_files) == 1:
                target = allowed_files[0]
            if target is not None:
                updates[target] = code.rstrip() + "\n"

        if updates:
            return updates

        if allowed_files:
            blocks = _ANY_FENCE_RE.findall(response)
            chosen = blocks[-1] if blocks else response
            cleaned = chosen.strip()
            if cleaned and "<<<SEARCH" not in cleaned:
                updates[allowed_files[0]] = cleaned + "\n"
        return updates

    @staticmethod
    def _build_messages(
        task: str,
        ws: Path,
        files: list[str],
        read_files: list[str] | None = None,
    ) -> list[dict[str, str]]:
        multi = len(files) > 1
        has_existing_nontrivial = any(
            (ws / f).is_file() and len((ws / f).read_text(encoding="utf-8", errors="replace").splitlines()) > 12
            for f in files
        )
        if has_existing_nontrivial:
            if multi:
                format_hint = (
                    "For modifying existing files, prefer targeted patch hunks per file:\n"
                    "### FILE: <filename>\n<<<SEARCH\nexact lines to replace\n===\nupdated lines\n>>>REPLACE\n"
                    "(Or output complete file(s) as `### FILE: <filename>\\n```python\\n<code>\\n``` ` when rewriting >50%.)"
                )
            else:
                target_nm = files[0] if files else "main.py"
                format_hint = (
                    f"To edit `{target_nm}` concisely without breaking unrelated code, prefer surgical patch hunks:\n"
                    "<<<SEARCH\nexact existing lines\n===\nupdated lines\n>>>REPLACE\n"
                    f"(Or output ONLY the complete updated code for `{target_nm}` inside one ```python code block.)"
                )
        else:
            format_hint = (
                "Output each modified file strictly as:\n### FILE: <filename>\n```python\n<full code>\n```"
                if multi
                else f"Output ONLY the complete updated code for `{files[0] if files else 'main.py'}` inside one ```python code block (no prose outside the block)."
            )
        sys_msg = (
            "You are a precise Python software engineer. "
            "Write complete, clean, runnable code with zero placeholders or ellipsis. "
            f"{format_hint}"
        )

        ctx_parts: list[str] = []
        seen: set[str] = set()
        for rel, label in [
            *((r, "REFERENCE (read-only)") for r in (read_files or [])),
            *((f, "TARGET (to write/update)") for f in files),
        ]:
            if rel in seen:
                continue
            seen.add(rel)
            fp = ws / rel
            if fp.is_file():
                text = fp.read_text(encoding="utf-8", errors="replace").strip()
                if text:
                    ctx_parts.append(f"=== {label}: {rel} ===\n```python\n{text}\n```")

        ctx_block = ("\n\n".join(ctx_parts) + "\n\n") if ctx_parts else ""
        user_msg = f"{ctx_block}TASK:\n{task}"
        return [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg},
        ]

    def _run_candidate(
        self,
        *,
        task: str,
        ws: Path,
        base_url: str,
        api_key: str,
        model_id: str,
        is_local: bool,
        timeout: int,
        files: list[str],
        read_files: list[str] | None,
        extra_data: dict | None = None,
    ) -> AgentResult:
        messages = self._build_messages(task, ws, files, read_files=read_files)
        max_tok = (1600 if len(files) > 1 else 1100) if is_local else 2048
        temp = 0.25 if (is_local and self.skip_local_on_retry) else 0.1
        try:
            content = self._chat_completion(
                base_url=base_url,
                api_key=api_key,
                model_id=model_id,
                messages=messages,
                timeout=timeout,
                max_tokens=max_tok,
                temperature=temp,
            )
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
            return AgentResult(
                ok=False,
                agent=self.name,
                task=task,
                data=extra_data or {},
                error=f"{type(exc).__name__}: {exc}",
            )

        updates = self._extract_file_updates(content, files, ws=ws)
        if files and not updates:
            return AgentResult(
                ok=False,
                agent=self.name,
                task=task,
                output=content,
                data=extra_data or {},
                error="no code block returned for target file(s)",
            )

        for rel, code in updates.items():
            if rel.endswith(".py"):
                ok_code, issues = validate_generated_python(
                    code,
                    task=task,
                    filename=rel,
                    check_undefined=True,
                )
                if not ok_code:
                    return AgentResult(
                        ok=False,
                        agent=self.name,
                        task=task,
                        output=content,
                        data={**(extra_data or {}), "guardrail_issues": issues},
                        error=f"generated invalid Python in {rel}: {'; '.join(issues[:3])}",
                    )

        applied: list[str] = []
        snap = WorkspaceSnapshot(ws, list(updates.keys()))
        try:
            for rel, code in updates.items():
                target = (ws / rel).resolve()
                target.relative_to(ws)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(code, encoding="utf-8")
                applied.append(rel)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            snap.rollback()
            raise

        summary = "\n".join(f"Applied edit to {f}" for f in applied)
        return AgentResult(
            ok=True,
            agent=self.name,
            task=task,
            output=f"{summary}\n\n{content}" if summary else content,
            data={"applied_files": applied, **(extra_data or {})},
        )

    @staticmethod
    def _infer_workspace_files(ws: Path, task: str) -> list[str]:
        """Infer safe workspace target files when callers omit explicit file lists."""
        mentioned = re.findall(
            r"[A-Za-z0-9_./-]+\.(?:py|js|ts|html|css|sh)\b",
            task or "",
        )
        valid: list[str] = []
        for m in mentioned:
            clean = m.lstrip("/")
            if not clean:
                continue
            try:
                (ws / clean).resolve().relative_to(ws)
            except ValueError:
                continue
            if clean not in valid:
                valid.append(clean)
        if valid:
            return valid[:8]
        existing = [f.name for f in sorted(ws.glob("*.py"))[:8]]
        return existing or ["main.py"]

    def run(
        self,
        task: str,
        cwd: str,
        timeout: int = 300,
        files: list[str] | None = None,
        read_files: list[str] | None = None,
    ) -> AgentResult:
        read_files = read_files or []
        try:
            ws = self._validate_workspace(cwd, [*(files or []), *read_files])
        except PermissionError as exc:
            return AgentResult(ok=False, agent=self.name, task=task, data={}, error=str(exc))
        if not files:
            files = self._infer_workspace_files(ws, task)

        if not self.chain:
            return self._run_candidate(
                task=task,
                ws=ws,
                base_url=os.environ.get("OPENAI_API_BASE", "http://127.0.0.1:8080/v1"),
                api_key=os.environ.get("OPENAI_API_KEY", "sk-local-dummy"),
                model_id="baxx-local-qwen2.5-7b",
                is_local=True,
                timeout=min(self.per_candidate_timeout, timeout),
                files=files,
                read_files=read_files,
                extra_data={"provider": "local", "model": "baxx-local-qwen2.5-7b"},
            )

        resolver = self._get_resolver()
        resolution = resolver.resolve(self.chain)
        if not resolution:
            reasons = "; ".join(
                f"{r.provider_name}:{r.model_id} ({r.reason})"
                for r in resolution.rejections[:5]
            )
            return AgentResult(
                ok=False,
                agent=self.name,
                task=task,
                data={"chain": self.chain, "rejections": reasons},
                error=f"no usable candidates in chain {self.chain!r}: {reasons}",
            )

        deadline = time.time() + timeout
        failures: list[str] = []
        has_cloud = any(e.provider.api_key_env is not None for e in resolution.entries)

        for entry in resolution.entries:
            remaining = int(deadline - time.time())
            if remaining < 10:
                failures.append(f"{entry.provider.name}:{entry.model.id} (out of time)")
                continue

            is_local = entry.provider.api_key_env is None
            if self.skip_local_on_retry and has_cloud and is_local:
                failures.append(f"{entry.provider.name}:{entry.model.id} (local skipped on retry)")
                continue

            api_key = "sk-local-dummy"
            if entry.provider.api_key_env:
                api_key = os.environ.get(entry.provider.api_key_env, "")
                if not api_key:
                    failures.append(f"{entry.provider.name}:{entry.model.id} (missing {entry.provider.api_key_env})")
                    continue

            result = self._run_candidate(
                task=task,
                ws=ws,
                base_url=entry.provider.base_url,
                api_key=api_key,
                model_id=entry.model.id,
                is_local=is_local,
                timeout=min(self.per_candidate_timeout, remaining),
                files=files,
                read_files=read_files,
                extra_data={
                    "provider": entry.provider.name,
                    "model": entry.model.id,
                    "chain": self.chain,
                },
            )
            if result.ok:
                try:
                    resolver.quota.record(entry.provider.name)
                except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                    logger.debug("Fallback skipped in core/agents/direct_backend.py: %s", exc)
                return result
            failures.append(f"{entry.provider.name}:{entry.model.id} ({result.error or 'failed'})")

        summary = "; ".join(failures)
        return AgentResult(
            ok=False,
            agent=self.name,
            task=task,
            data={"chain": self.chain, "failures": summary},
            error=f"all {len(resolution.entries)} chain candidates for {self.chain!r} failed: {summary}",
        )
