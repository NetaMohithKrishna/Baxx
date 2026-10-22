from __future__ import annotations

from enum import Enum


class PackageState(str, Enum):
    """Lifecycle state of a Baxx managed package."""

    DISCOVERED = "discovered"
    SELF_DECLARED = "self_declared"
    EVIDENCE_COLLECTION = "evidence_collection"
    VERIFIED = "verified"
    PROPOSED = "proposed"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    ACTIVE = "active"
    DISABLED = "disabled"
    REMOVED = "removed"


_VALID_TRANSITIONS: dict[PackageState, frozenset[PackageState]] = {
    PackageState.DISCOVERED: frozenset({
        PackageState.SELF_DECLARED,
        PackageState.REMOVED,
    }),

    PackageState.SELF_DECLARED: frozenset({
        PackageState.EVIDENCE_COLLECTION,
        PackageState.REMOVED,
    }),

    PackageState.EVIDENCE_COLLECTION: frozenset({
        PackageState.VERIFIED,
        PackageState.REMOVED,
    }),

    PackageState.VERIFIED: frozenset({
        PackageState.PROPOSED,
        PackageState.REMOVED,
    }),

    PackageState.PROPOSED: frozenset({
        PackageState.AWAITING_APPROVAL,
        PackageState.REMOVED,
    }),

    PackageState.AWAITING_APPROVAL: frozenset({
        PackageState.APPROVED,
        PackageState.REJECTED,
        PackageState.REMOVED,
    }),

    PackageState.APPROVED: frozenset({
        PackageState.ACTIVE,
        PackageState.DISABLED,
        PackageState.REMOVED,
    }),

    PackageState.REJECTED: frozenset({
        PackageState.REMOVED,
    }),

    PackageState.ACTIVE: frozenset({
        PackageState.DISABLED,
        PackageState.REMOVED,
    }),

    PackageState.DISABLED: frozenset({
        PackageState.APPROVED,
        PackageState.ACTIVE,
        PackageState.REMOVED,
    }),

    PackageState.REMOVED: frozenset(),
}


class InvalidPackageTransition(RuntimeError):
    """Raised when a package lifecycle transition is not permitted."""


def can_transition(
    current: PackageState,
    target: PackageState,
) -> bool:
    """Return whether a lifecycle transition is allowed."""

    return target in _VALID_TRANSITIONS[current]


def transition(
    current: PackageState,
    target: PackageState,
) -> PackageState:
    """Validate and return the package's next lifecycle state."""

    if not can_transition(current, target):
        raise InvalidPackageTransition(
            f"Invalid package transition: "
            f"{current.value} -> {target.value}"
        )

    return target
