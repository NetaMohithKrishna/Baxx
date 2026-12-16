"""Declarative SKILL.md workflow store scoped per account (Leon 2.0 inspired)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from core.integration.security import contains_secret_or_unsafe, redact_secrets


def _slug(name: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
    return (clean or "skill")[:48]


class SkillStore:
    """Manages editable Markdown skills (<name>.SKILL.md) under an account adaptive dir."""

    def __init__(self, skills_dir: str | Path) -> None:
        self.skills_dir = Path(skills_dir)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.skills_dir.chmod(0o700)
        except OSError:
            pass

    def _path_for(self, name: str) -> Path:
        return self.skills_dir / f"{_slug(name)}.SKILL.md"

    def save_skill(
        self,
        name: str,
        *,
        triggers: list[str] | str,
        instructions: str,
        description: str = "",
    ) -> dict[str, Any]:
        """Create or update a SKILL.md recipe after secret/safety validation."""
        clean_name = " ".join((name or "").split())[:60]
        if not clean_name:
            raise ValueError("Skill name cannot be empty.")
        trig_list = (
            [t.strip() for t in triggers.split(",") if t.strip()]
            if isinstance(triggers, str)
            else [str(t).strip() for t in triggers if str(t).strip()]
        )
        if not trig_list:
            trig_list = [clean_name.lower()]
        raw_body = (instructions or "").strip()
        if not raw_body:
            raise ValueError("Skill instructions cannot be empty.")
        bad, reason = contains_secret_or_unsafe(raw_body)
        if bad:
            raise PermissionError(f"Blocked unsafe skill content: {reason}")
        body = redact_secrets(raw_body)

        desc_clean = redact_secrets(" ".join((description or "").split())[:140])
        md = "\n".join([
            f"# Skill: {clean_name}",
            f"- **Slug:** `{_slug(clean_name)}`",
            f"- **Triggers:** {', '.join(trig_list[:10])}",
            *( [f"- **Description:** {desc_clean}"] if desc_clean else [] ),
            "",
            "## Instructions",
            body[:1200],
            "",
        ])
        path = self._path_for(clean_name)
        tmp = path.with_suffix(".md.tmp")
        tmp.write_text(md, encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(path)
        return self._parse_file(path)

    @staticmethod
    def _parse_file(path: Path) -> dict[str, Any]:
        raw = path.read_text(encoding="utf-8", errors="replace")
        title = path.stem.replace(".SKILL", "")
        triggers: list[str] = []
        desc = ""
        instr_lines: list[str] = []
        in_instr = False
        for ln in raw.splitlines():
            if ln.startswith("# Skill:"):
                title = ln.split(":", 1)[1].strip() or title
            elif ln.startswith("- **Triggers:**"):
                raw_t = ln.split("**Triggers:**", 1)[1].strip()
                triggers = [x.strip() for x in raw_t.split(",") if x.strip()]
            elif ln.startswith("- **Description:**"):
                desc = ln.split("**Description:**", 1)[1].strip()
            elif ln.strip() == "## Instructions":
                in_instr = True
            elif in_instr:
                instr_lines.append(ln)
        return {
            "slug": _slug(title),
            "name": title,
            "triggers": triggers,
            "description": desc,
            "instructions": "\n".join(instr_lines).strip(),
            "file": str(path),
        }

    def list_skills(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in sorted(self.skills_dir.glob("*.SKILL.md")):
            try:
                out.append(self._parse_file(p))
            except OSError:
                continue
        return out

    def delete_skill(self, name_or_slug: str) -> bool:
        target = self._path_for(name_or_slug)
        if target.is_file():
            target.unlink()
            return True
        return False

    def match_for_prompt(self, user_input: str, *, max_skills: int = 2, max_chars: int = 420) -> str:
        """Return compact Markdown instructions for relevant SKILL.md entries."""
        low = (user_input or "").lower().strip()
        if not low:
            return ""
        q_tokens = set(re.findall(r"[a-z0-9_]{3,}", low))
        scored: list[tuple[int, dict[str, Any]]] = []
        for sk in self.list_skills():
            score = 0
            for trig in sk.get("triggers") or []:
                tl = trig.lower().strip()
                if not tl:
                    continue
                if tl in low:
                    score += 3
                else:
                    t_words = set(re.findall(r"[a-z0-9_]{3,}", tl))
                    score += len(t_words & q_tokens)
            if score > 0:
                scored.append((score, sk))
        if not scored:
            return ""
        scored.sort(key=lambda item: item[0], reverse=True)
        lines: list[str] = []
        used = 0
        for _, sk in scored[:max_skills]:
            snippet = f"- {sk['name']}: {' '.join(sk['instructions'].split())[:200]}"
            if used + len(snippet) > max_chars:
                break
            lines.append(snippet)
            used += len(snippet) + 1
        return "\n".join(lines)
