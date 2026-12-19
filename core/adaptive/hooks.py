"""Modular before_prompt / after_reply adaptive hook pipeline (Cheshire Cat inspired)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .continuity import EpisodeDistiller
from .curiosity import CuriosityEngine
from .feedback_dataset import FeedbackDatasetStore
from .skills import SkillStore


class AdaptiveHookPipeline:
    """Coordinates episodic continuity, SKILL.md workflows, gated curiosity, and feedback capture."""

    def __init__(self, adaptive_dir: str | Path) -> None:
        self.adaptive_dir = Path(adaptive_dir)
        self.adaptive_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.adaptive_dir.chmod(0o700)
        except OSError:
            pass
        self.skills = SkillStore(self.adaptive_dir / "skills")
        self.curiosity = CuriosityEngine(self.adaptive_dir / "curiosity.json")
        self.continuity = EpisodeDistiller(self.adaptive_dir)
        self.feedback = FeedbackDatasetStore(self.adaptive_dir)

    def before_prompt(
        self,
        user_input: str,
        *,
        is_new_session: bool = False,
        max_chars: int = 560,
    ) -> str:
        """Return compact continuity + matched SKILL.md context to prepend to LLM prompts."""
        sections: list[str] = []
        if is_new_session:
            brief = self.continuity.build_brief(max_chars=300)
            if brief:
                sections.append("Recent user continuity:\n" + brief)
        matched_skills = self.skills.match_for_prompt(user_input, max_skills=2, max_chars=260)
        if matched_skills:
            sections.append("Learned user SKILL.md workflows:\n" + matched_skills)
        out = "\n\n".join(sections).strip()
        return out[:max_chars]

    def after_reply(
        self,
        user_input: str,
        assistant_reply: str,
        *,
        route: str = "",
        intent: str = "",
        chat_id: str = "",
        persona: Any = None,
        memory: Any = None,
        auto_capture: bool = True,
    ) -> str:
        """Capture curiosity answers/topics and return 1 gated curiosity question if eligible."""
        self.curiosity.observe_turn(
            user_input,
            route=route,
            intent=intent,
            reply=assistant_reply,
            chat_id=chat_id,
            persona=persona,
            memory=memory,
            auto_capture=auto_capture,
        )
        question = self.curiosity.maybe_next_question(
            user_input,
            route=route,
            intent=intent,
            reply=assistant_reply,
            chat_id=chat_id,
        )
        return question

    def status(self) -> dict[str, Any]:
        return {
            "adaptive_dir": str(self.adaptive_dir),
            "continuity": self.continuity.status(),
            "curiosity": self.curiosity.status(),
            "skills": self.skills.list_skills(),
            "dataset": self.feedback.stats(),
        }
