from __future__ import annotations

from dataclasses import dataclass

from core.activation.models import ActivationState

from .lifecycle import PackageState, transition
from .manifest import PackageManifest
from .packages import PackageRecord, PackageRegistry


@dataclass(frozen=True)
class BaxxStatus:
    """Read-only snapshot of Baxx management state."""

    name: str
    version: str
    planner: str
    management: str


class ManagementManager:
    """
    Control-plane entry point for Baxx.

    Package management currently handles registration,
    inspection, and validated lifecycle transitions.

    Lifecycle transitions do not yet activate resources
    or authorize capabilities.
    """

    def __init__(
        self,
        name: str = "Baxx",
        version: str = "unknown",
        package_registry: PackageRegistry | None = None,
    ) -> None:
        self.name = name
        self.version = version

        self.packages = (
            package_registry
            or PackageRegistry()
        )

    def status(self) -> BaxxStatus:
        """Return the current management-plane status."""

        return BaxxStatus(
            name=self.name,
            version=self.version,
            planner="available",
            management="available",
        )

    def discover_package(
        self,
        manifest: PackageManifest,
    ) -> PackageRecord:
        """
        Register a discovered package.

        Discovery does not imply verification, approval,
        activation, or capability authorization.
        """

        return self.packages.register(manifest)

    def get_package(
        self,
        package_id: str,
    ) -> PackageRecord | None:
        """Return a package record by stable package ID."""

        return self.packages.get(package_id)

    def all_packages(self) -> tuple[PackageRecord, ...]:
        """Return all registered package records."""

        return self.packages.all()

    def add_package_evidence(
        self,
        package_id: str,
        evidence: str,
    ) -> PackageRecord:
        """Record evidence for a discovered package."""

        return self.packages.add_evidence(
            package_id,
            evidence,
        )

    def verify_package(
        self,
        package_id: str,
        verifier: str,
    ) -> PackageRecord:
        """
        Mark a package as verified after evidence exists.

        Verification is management metadata only.
        It does not approve or activate the package.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.EVIDENCE_COLLECTION:
            raise ValueError(
                "Package must be in evidence_collection "
                "before verification."
            )

        record = self.packages.mark_verified(
            package_id,
            verifier,
        )

        return self.packages.update_state(
            package_id,
            PackageState.VERIFIED,
        )

    def propose_package(
        self,
        package_id: str,
        capabilities: list[str],
        reason: str,
        confidence: float,
    ) -> PackageRecord:
        """
        Create an integration proposal for a verified package.

        A proposal is not approval and does not activate anything.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.VERIFIED:
            raise ValueError(
                "Package must be VERIFIED before a proposal "
                "can be created."
            )

        if not record.evidence.verified:
            raise ValueError(
                "Package verification evidence is required."
            )

        record = self.packages.create_proposal(
            package_id=package_id,
            capabilities=capabilities,
            reason=reason,
            confidence=confidence,
        )

        return self.packages.update_state(
            package_id,
            PackageState.PROPOSED,
        )

    def request_approval(
        self,
        package_id: str,
    ) -> PackageRecord:
        """
        Move a proposed package into the mandatory
        user-approval state.

        This does not approve or activate anything.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.PROPOSED:
            raise ValueError(
                "Package must be PROPOSED before "
                "approval can be requested."
            )

        return self.packages.update_state(
            package_id,
            transition(
                record.state,
                PackageState.AWAITING_APPROVAL,
            ),
        )

    def approve_package(
        self,
        package_id: str,
        decided_by: str = "user",
        note: str = "",
    ) -> PackageRecord:
        """
        Record explicit user approval.

        Approval changes management metadata only.
        It does not activate resources or register capabilities.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.AWAITING_APPROVAL:
            raise ValueError(
                "Package must be AWAITING_APPROVAL before "
                "it can be approved."
            )

        self.packages.record_decision(
            package_id=package_id,
            decision="approved",
            decided_by=decided_by,
            note=note,
        )

        return self.packages.update_state(
            package_id,
            transition(
                record.state,
                PackageState.APPROVED,
            ),
        )

    def activate_package(
        self,
        package_id: str,
        activation_manager,
    ):
        """
        Activate an explicitly approved package.

        ManagementManager owns the approval boundary.
        ActivationManager owns runtime activation.

        This method does not:
        - register capabilities
        - authorize integrations
        - start resources
        - modify integration state
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.APPROVED:
            raise ValueError(
                "Package must be APPROVED before "
                "runtime activation."
            )

        if record.decision is None:
            raise ValueError(
                "Explicit user approval is required "
                "before activation."
            )

        if record.decision.decision != "approved":
            raise ValueError(
                "Package does not have an approved "
                "user decision."
            )

        if record.proposal is None:
            raise ValueError(
                "Approved package has no capability "
                "proposal."
            )

        activation_manager.activate(record)
        return self.packages.get(package_id)

    def deactivate_package(
        self,
        package_id: str,
        activation_manager,
    ):
        """
        Deactivate a package's runtime state.

        ManagementManager remains the administrative boundary.
        ActivationManager owns runtime deactivation.

        This method does not:
        - stop resources directly
        - modify integration state
        - unregister capabilities
        - change package approval state
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.APPROVED:
            raise ValueError(
                "Package must be APPROVED before "
                "runtime deactivation."
            )

        if record.decision is None:
            raise ValueError(
                "Explicit user approval is required "
                "before deactivation."
            )

        if record.decision.decision != "approved":
            raise ValueError(
                "Package does not have an approved "
                "user decision."
            )

        activation_manager.deactivate(
            package_id
        )
        return self.packages.get(package_id)

    def reject_package(
        self,
        package_id: str,
        decided_by: str = "user",
        note: str = "",
    ) -> PackageRecord:
        """
        Record explicit user rejection.

        Rejection is durable and does not activate anything.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state != PackageState.AWAITING_APPROVAL:
            raise ValueError(
                "Package must be AWAITING_APPROVAL before "
                "it can be rejected."
            )

        self.packages.record_decision(
            package_id=package_id,
            decision="rejected",
            decided_by=decided_by,
            note=note,
        )

        return self.packages.update_state(
            package_id,
            transition(
                record.state,
                PackageState.REJECTED,
            ),
        )

    def remove_package(
        self,
        package_id: str,
        activation_manager=None,
    ) -> PackageRecord:
        """
        Remove a package from the active management lifecycle.

        Removal is a durable terminal lifecycle state.

        An active runtime package must be deactivated through
        ActivationManager before removal. This method therefore
        fails closed when runtime activation is present but no
        ActivationManager is supplied.

        This method does not:
        - directly stop resources
        - unregister capabilities
        - modify integration authorization
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if record.state == PackageState.REMOVED:
            return record

        if activation_manager is None:
            raise ValueError(
                "ActivationManager is required to remove "
                "a package."
            )

        activation_record = (
            activation_manager.get_record(
                package_id
            )
        )

        if (
            activation_record is not None
            and activation_record.state
            == ActivationState.ACTIVE
        ):
            activation_manager.deactivate(
                package_id
            )

            record = self.packages.get(
                package_id
            )

            if record is None:
                raise RuntimeError(
                    "Package disappeared during runtime "
                    "deactivation."
                )

        next_state = transition(
            record.state,
            PackageState.REMOVED,
        )

        return self.packages.update_state(
            package_id,
            next_state,
        )

    def transition_package(
        self,
        package_id: str,
        target: PackageState,
    ) -> PackageRecord:
        """
        Perform one validated package lifecycle transition.

        This method changes lifecycle metadata only.
        It does not activate runtime resources or authorize
        capabilities.
        """

        record = self.packages.get(package_id)

        if record is None:
            raise KeyError(
                f"Unknown package: {package_id}"
            )

        if (
            target == PackageState.VERIFIED
            and not record.evidence.verified
        ):
            raise ValueError(
                "Package must be verified through "
                "verify_package() before entering VERIFIED."
            )

        next_state = transition(
            record.state,
            target,
        )

        return self.packages.update_state(
            package_id,
            next_state,
        )
