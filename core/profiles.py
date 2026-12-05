"""AI Profiles manager: bundle role prompts, allowed tools, and scoped RAG namespaces."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.config import BASE_DIR

DEFAULT_PROFILES_PATH = Path(os.environ.get("BAXX_PROFILES_FILE", str(BASE_DIR / "data" / "profiles.json")))
DEFAULT_PROFILES_DOCS_ROOT = BASE_DIR / "data" / "profiles"


@dataclass
class AIProfile:
    id: str
    name: str
    description: str
    system_prompt: str
    allowed_tools: list[str] = field(default_factory=lambda: ["*"])
    rag_namespace: str = ""
    is_builtin: bool = False
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_PROFILES: tuple[AIProfile, ...] = (
    AIProfile(
        id="general",
        name="General Assistant",
        description="Balanced everyday assistant with access to all approved tools.",
        system_prompt="",
        allowed_tools=["*"],
        rag_namespace="",
        is_builtin=True,
    ),
    AIProfile(
        id="research",
        name="Research Assistant",
        description="Deep web & document researcher focusing on verified sources and citations.",
        system_prompt=(
            "You are Baxx in Research Assistant mode. Prioritize factual accuracy, cite "
            "retrieved sources/documents clearly, and state uncertainty when evidence is incomplete."
        ),
        allowed_tools=["rag", "obsidian", "memory", "calculator", "date_time", "facts"],
        rag_namespace="profile:research/",
        is_builtin=True,
    ),
    AIProfile(
        id="tutor",
        name="Study Tutor",
        description="Patient step-by-step tutor using your uploaded study notes and PDFs.",
        system_prompt=(
            "You are Baxx in Study Tutor mode. Explain concepts step by step in clear plain language, "
            "check understanding with brief examples, and ground answers in the user's indexed study docs."
        ),
        allowed_tools=["rag", "obsidian", "memory", "calculator", "date_time", "facts", "mcp:math_solver"],
        rag_namespace="profile:tutor/",
        is_builtin=True,
    ),
    AIProfile(
        id="analyst",
        name="Docs & Data Analyst",
        description="Summarizes documents, performs exact calculations, and formats structured tables.",
        system_prompt=(
            "You are Baxx in Docs & Data Analyst mode. Present comparisons, metrics, and document "
            "summaries concisely using structured bullets or tables."
        ),
        allowed_tools=[
            "rag",
            "calculator",
            "date_time",
            "memory",
            "obsidian",
            "mcp:math_solver",
            "mcp:sqlite_db",
        ],
        rag_namespace="profile:analyst/",
        is_builtin=True,
    ),
    AIProfile(
        id="developer",
        name="Developer Workbench",
        description="Technical coding assistant with coding agent, MCP tools, and local docs.",
        system_prompt=(
            "You are Baxx in Developer Workbench mode. Give concise, accurate technical solutions, "
            "prefer minimal clean diffs, and respect sandbox/security boundaries."
        ),
        allowed_tools=["*"],
        rag_namespace="profile:developer/",
        is_builtin=True,
    ),
)


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "_", (raw or "").strip().lower()).strip("_-")
    return slug[:36] or f"profile_{int(time.time())}"


class ProfileManager:
    """Manages built-in and custom AI profiles with 0600 atomic persistence."""

    def __init__(
        self,
        path: str | Path | None = None,
        docs_root: str | Path | None = None,
    ) -> None:
        self.path = Path(path) if path else DEFAULT_PROFILES_PATH
        self.docs_root = Path(docs_root) if docs_root else DEFAULT_PROFILES_DOCS_ROOT
        self.active_id: str = "general"
        self._profiles: dict[str, AIProfile] = {p.id: p for p in DEFAULT_PROFILES}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        for raw in data.get("custom_profiles") or []:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            pid = _slugify(str(raw["id"]))
            if pid in {p.id for p in DEFAULT_PROFILES}:
                continue
            self._profiles[pid] = AIProfile(
                id=pid,
                name=str(raw.get("name") or pid),
                description=str(raw.get("description") or ""),
                system_prompt=str(raw.get("system_prompt") or ""),
                allowed_tools=list(raw.get("allowed_tools") or ["*"]),
                rag_namespace=str(raw.get("rag_namespace") or f"profile:{pid}/"),
                is_builtin=False,
                created_at=float(raw.get("created_at") or 0.0),
            )
        aid = str(data.get("active_id") or "general")
        if aid in self._profiles:
            self.active_id = aid

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        custom = [p.to_dict() for p in self._profiles.values() if not p.is_builtin]
        payload = {
            "version": 1,
            "active_id": self.active_id,
            "custom_profiles": custom,
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    def list_profiles(self) -> list[dict[str, Any]]:
        out = []
        for p in self._profiles.values():
            d = p.to_dict()
            d["active"] = (p.id == self.active_id)
            out.append(d)
        return out

    def get(self, profile_id: str) -> AIProfile | None:
        return self._profiles.get((profile_id or "").strip().lower())

    def get_active(self) -> AIProfile:
        return self._profiles.get(self.active_id) or self._profiles["general"]

    def set_active(self, profile_id: str) -> AIProfile:
        pid = (profile_id or "").strip().lower()
        if pid not in self._profiles:
            raise KeyError(f"Unknown AI profile: {profile_id!r}")
        self.active_id = pid
        self._save()
        return self._profiles[pid]

    def docs_dir(self, profile_id: str | None = None) -> Path:
        pid = _slugify(profile_id or self.active_id)
        d = (self.docs_root / pid / "docs").resolve()
        d.mkdir(parents=True, exist_ok=True)
        return d

    def create_profile(
        self,
        name: str,
        description: str = "",
        system_prompt: str = "",
        allowed_tools: list[str] | None = None,
        rag_namespace: str | None = None,
        activate: bool = True,
    ) -> AIProfile:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Profile name is required.")
        base_id = _slugify(clean_name)
        pid = base_id
        n = 2
        while pid in self._profiles:
            pid = f"{base_id[:30]}_{n}"
            n += 1

        ns = rag_namespace if rag_namespace is not None else f"profile:{pid}/"
        prof = AIProfile(
            id=pid,
            name=clean_name[:60],
            description=(description or f"Custom AI profile: {clean_name}")[:200],
            system_prompt=(system_prompt or f"You are {clean_name}. Follow the user's goal accurately using approved tools.").strip(),
            allowed_tools=list(allowed_tools) if allowed_tools else ["*"],
            rag_namespace=ns,
            is_builtin=False,
            created_at=round(time.time(), 3),
        )
        self._profiles[pid] = prof
        self.docs_dir(pid)
        if activate:
            self.active_id = pid
        self._save()
        return prof

    def delete_profile(self, profile_id: str) -> bool:
        pid = (profile_id or "").strip().lower()
        prof = self._profiles.get(pid)
        if not prof or prof.is_builtin:
            return False
        del self._profiles[pid]
        if self.active_id == pid:
            self.active_id = "general"
        self._save()
        return True

    def create_from_prompt(
        self,
        goal_text: str,
        available_tools: list[str] | None = None,
        activate: bool = True,
    ) -> AIProfile:
        """Build a specialized AI profile from a plain-English user description."""
        raw = (goal_text or "").strip()
        if not raw:
            raise ValueError("Describe the AI assistant you want to create.")

        low = raw.lower()
        # Derive a clean title (e.g. "Create a Study Tutor AI using..." -> "Study Tutor")
        name_match = re.search(
            r"(?:create|make|build|turn(?:\s+baxx)?\s+into)\s+(?:a|an)\s+(.+?)(?:\s+ai\b|\s+assistant\b|\s+bot\b|\s+using\b|\s+with\b|$)",
            raw,
            flags=re.IGNORECASE,
        )
        if name_match:
            name = name_match.group(1).strip(" .,:;-").title()[:45]
        else:
            words = re.findall(r"[A-Za-z0-9]+", raw)[:4]
            name = " ".join(words).title() or "Custom Assistant"

        tools: list[str] = ["memory", "calculator", "date_time"]
        if any(k in low for k in ("pdf", "doc", "document", "file", "study", "notes", "rag", "book", "paper")):
            tools.extend(["rag", "obsidian"])

        matched_mcp: list[str] = []
        keyword_packs = (
            (("math", "calculus", "equation", "algebra", "sympy", "matrix", "integral"), "mcp:math_solver"),
            (("sql", "sqlite", "database", "insert", "table", "schema"), "mcp:sqlite_db"),
            (("code", "repo", "repository", "git", "ast", "symbol", "debug"), "mcp:code_intel"),
        )
        for kws, pack_tool in keyword_packs:
            if any(k in low for k in kws) and pack_tool not in matched_mcp and pack_tool not in tools:
                matched_mcp.append(pack_tool)
        for t in available_tools or ():
            short = t[4:] if t.startswith("mcp:") else t
            short_low = short.lower()
            short_root = re.sub(r"^py", "", short_low)
            if short and (
                short_low in low
                or t.lower() in low
                or short_low.replace("_", " ") in low
                or (len(short_root) >= 3 and short_root in low)
            ):
                if t not in tools:
                    matched_mcp.append(t)

        if matched_mcp:
            tools.extend(matched_mcp)
        elif not any(k in low for k in ("only ", "no external", "offline only")):
            # Keep flexibility if user didn't restrict tools by name
            tools = ["*"]

        role_prompt = (
            f"You are Baxx configured as '{name}'. User goal: {raw}. "
            "Focus strictly on this role, use your profile documents and approved tools when helpful, "
            "and answer clearly for the user."
        )
        return self.create_profile(
            name=name,
            description=raw[:200],
            system_prompt=role_prompt,
            allowed_tools=list(dict.fromkeys(tools)),
            activate=activate,
        )

    def tool_allowed_for_active(self, tool_name: str) -> bool:
        prof = self.get_active()
        allowed = prof.allowed_tools or ["*"]
        if "*" in allowed:
            return True
        if tool_name in allowed:
            return True
        short = tool_name[4:] if tool_name.startswith("mcp:") else tool_name
        return short in allowed
