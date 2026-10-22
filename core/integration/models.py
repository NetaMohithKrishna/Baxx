from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum


class IntegrationState(str, Enum):
    DISCOVERED = "discovered"
    EVIDENCE_FOUND = "evidence_found"
    PROPOSED = "proposed"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    INTEGRATED = "integrated"
    DISABLED = "disabled"


@dataclass
class ToolEvidence:
    total_uses: int = 0
    successful_uses: int = 0
    failed_uses: int = 0
    capability_usage: dict[str, int] | None = None
    workflow_usage: dict[str, int] | None = None

    def __post_init__(self) -> None:
        if self.capability_usage is None:
            self.capability_usage = {}

        if self.workflow_usage is None:
            self.workflow_usage = {}

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ToolRecord:
    name: str
    version: str = ""
    description: str = ""
    state: IntegrationState = (
        IntegrationState.DISCOVERED
    )
    capabilities: list[str] | None = None
    evidence: ToolEvidence | None = None
    confidence: float = 0.0

    def __post_init__(self) -> None:
        if self.capabilities is None:
            self.capabilities = []

        if self.evidence is None:
            self.evidence = ToolEvidence()

    def to_dict(self) -> dict:
        data = asdict(self)
        data["state"] = self.state.value
        return data
