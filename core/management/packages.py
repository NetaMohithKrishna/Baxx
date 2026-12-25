from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .lifecycle import PackageState
from .manifest import (
    CapabilityDeclaration,
    PackageManifest,
    PackageRequirements,
)


@dataclass
class PackageEvidence:
    """Evidence collected while evaluating a package."""

    items: list[str] = field(default_factory=list)
    verified: bool = False
    verifier: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": list(self.items),
            "verified": self.verified,
            "verifier": self.verifier,
        }


@dataclass
class PackageProposal:
    """A proposed package integration awaiting user approval."""

    capabilities: list[str] = field(default_factory=list)
    reason: str = ""
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "capabilities": list(self.capabilities),
            "reason": self.reason,
            "confidence": self.confidence,
        }


@dataclass
class PackageDecision:
    """Explicit user decision about a package proposal."""

    decision: str = ""
    decided_by: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "decided_by": self.decided_by,
            "note": self.note,
        }


@dataclass
class PackageRecord:
    """Persistent management record for one Baxx package."""

    manifest: PackageManifest
    state: PackageState = PackageState.DISCOVERED
    evidence: PackageEvidence = field(
        default_factory=PackageEvidence
    )
    proposal: PackageProposal | None = None
    decision: PackageDecision | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest": self.manifest.to_dict(),
            "state": self.state.value,
            "evidence": self.evidence.to_dict(),
            "proposal": (
                self.proposal.to_dict()
                if self.proposal is not None
                else None
            ),
            "decision": (
                self.decision.to_dict()
                if self.decision is not None
                else None
            ),
        }


class PackageRegistry:
    """
    Persistent registry of discovered Baxx packages.

    This registry stores package metadata, evidence,
    and lifecycle state.

    It does not authorize capabilities or activate resources.
    """

    def __init__(
        self,
        path: str | Path | None = None,
    ) -> None:
        from core.paths import PACKAGES_FILE

        self.path = Path(path) if path is not None else PACKAGES_FILE
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._records: dict[str, PackageRecord] = {}
        self._load()

    @staticmethod
    def _manifest_from_dict(
        data: dict[str, Any],
    ) -> PackageManifest:
        capabilities = tuple(
            CapabilityDeclaration(
                name=item["name"],
                description=item.get(
                    "description",
                    "",
                ),
            )
            for item in data.get(
                "capabilities",
                [],
            )
        )

        requirements_data = data.get(
            "requirements",
            {},
        )

        return PackageManifest(
            id=data["id"],
            type=data["type"],
            version=data["version"],
            description=data.get(
                "description",
                "",
            ),
            entrypoint=data.get(
                "entrypoint",
                "",
            ),
            provider_id=str(
                data.get(
                    "provider_id",
                    "",
                )
            ),
            capabilities=capabilities,
            requirements=PackageRequirements(
                network=bool(
                    requirements_data.get(
                        "network",
                        False,
                    )
                ),
                models=bool(
                    requirements_data.get(
                        "models",
                        False,
                    )
                ),
            ),
        )

    def _load(self) -> None:
        if not self.path.exists():
            return

        try:
            data = json.loads(
                self.path.read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, json.JSONDecodeError):
            return

        if not isinstance(data, dict):
            return

        for package_id, raw in data.items():
            try:
                manifest = self._manifest_from_dict(
                    raw["manifest"]
                )

                state = PackageState(
                    raw.get(
                        "state",
                        PackageState.DISCOVERED.value,
                    )
                )

                evidence_data = raw.get(
                    "evidence",
                    {},
                )

                evidence = PackageEvidence(
                    items=list(
                        evidence_data.get(
                            "items",
                            [],
                        )
                    ),
                    verified=bool(
                        evidence_data.get(
                            "verified",
                            False,
                        )
                    ),
                    verifier=str(
                        evidence_data.get(
                            "verifier",
                            ""
                        )
                    ),
                )

                proposal_data = raw.get(
                    "proposal"
                )

                proposal = None

                if isinstance(
                    proposal_data,
                    dict,
                ):
                    proposal = PackageProposal(
                        capabilities=list(
                            proposal_data.get(
                                "capabilities",
                                [],
                            )
                        ),
                        reason=str(
                            proposal_data.get(
                                "reason",
                                "",
                            )
                        ),
                        confidence=float(
                            proposal_data.get(
                                "confidence",
                                0.0,
                            )
                        ),
                    )

                decision_data = raw.get(
                    "decision"
                )

                decision = None

                if isinstance(
                    decision_data,
                    dict,
                ):
                    decision = PackageDecision(
                        decision=str(
                            decision_data.get(
                                "decision",
                                "",
                            )
                        ),
                        decided_by=str(
                            decision_data.get(
                                "decided_by",
                                "",
                            )
                        ),
                        note=str(
                            decision_data.get(
                                "note",
                                "",
                            )
                        ),
                    )

                self._records[package_id] = PackageRecord(
                    manifest=manifest,
                    state=state,
                    evidence=evidence,
                    proposal=proposal,
                    decision=decision,
                )

            except (
                KeyError,
                TypeError,
                ValueError,
            ):
                continue

    def _save(self) -> None:
        payload = {
            package_id: record.to_dict()
            for package_id, record in self._records.items()
        }

        temporary = self.path.with_suffix(".tmp")

        temporary.write_text(
            json.dumps(
                payload,
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        temporary.replace(self.path)

    def register(
        self,
        manifest: PackageManifest,
    ) -> PackageRecord:
        """Register a package as discovered."""

        existing = self._records.get(manifest.id)

        if existing is not None:
            return existing

        record = PackageRecord(
            manifest=manifest,
            state=PackageState.DISCOVERED,
        )

        self._records[manifest.id] = record
        self._save()

        return record

    def get(
        self,
        package_id: str,
    ) -> PackageRecord | None:
        return self._records.get(package_id)

    def all(self) -> tuple[PackageRecord, ...]:
        return tuple(self._records.values())

    def packages_for_provider(
        self,
        provider_id: str,
    ) -> tuple[PackageRecord, ...]:
        """
        Return non-removed packages that declare the provider.
        """

        provider_id = provider_id.strip()

        if not provider_id:
            raise ValueError(
                "Provider ID cannot be empty."
            )

        return tuple(
            record
            for record in self._records.values()
            if (
                record.state != PackageState.REMOVED
                and record.manifest.provider_id
                == provider_id
            )
        )

    def create_proposal(
        self,
        package_id: str,
        capabilities: list[str],
        reason: str,
        confidence: float,
    ) -> PackageRecord:
        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        capabilities = sorted(
            set(
                capability.strip()
                for capability in capabilities
                if capability.strip()
            )
        )

        reason = reason.strip()

        if not reason:
            raise ValueError(
                "Proposal reason cannot be empty."
            )

        if not 0.0 <= confidence <= 1.0:
            raise ValueError(
                "Proposal confidence must be between 0.0 and 1.0."
            )

        record.proposal = PackageProposal(
            capabilities=capabilities,
            reason=reason,
            confidence=confidence,
        )

        self._save()

        return record

    def record_decision(
        self,
        package_id: str,
        decision: str,
        decided_by: str,
        note: str = "",
    ) -> PackageRecord:
        """Persist an explicit user decision."""

        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        decision = decision.strip().lower()
        decided_by = decided_by.strip()
        note = note.strip()

        if decision not in {"approved", "rejected"}:
            raise ValueError(
                "Decision must be 'approved' or 'rejected'."
            )

        if not decided_by:
            raise ValueError(
                "Decision maker cannot be empty."
            )

        if record.proposal is None:
            raise ValueError(
                "A package proposal is required before "
                "a user decision can be recorded."
            )

        record.decision = PackageDecision(
            decision=decision,
            decided_by=decided_by,
            note=note,
        )

        self._save()

        return record

    def update_state(
        self,
        package_id: str,
        state: PackageState,
    ) -> PackageRecord:
        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        record.state = state
        self._save()

        return record

    def add_evidence(
        self,
        package_id: str,
        evidence: str,
    ) -> PackageRecord:
        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        evidence = evidence.strip()

        if not evidence:
            raise ValueError(
                "Evidence cannot be empty."
            )

        if evidence not in record.evidence.items:
            record.evidence.items.append(evidence)

        self._save()

        return record

    def mark_verified(
        self,
        package_id: str,
        verifier: str,
    ) -> PackageRecord:
        record = self._records.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if not record.evidence.items:
            raise ValueError(
                "Package cannot be verified without evidence."
            )

        verifier = verifier.strip()

        if not verifier:
            raise ValueError(
                "Verifier cannot be empty."
            )

        record.evidence.verified = True
        record.evidence.verifier = verifier

        self._save()

        return record
