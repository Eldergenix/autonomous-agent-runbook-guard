"""Approval policy logic."""

from __future__ import annotations

import tomllib
from pathlib import Path

from runbook_guard.core.enums import ApprovalStatus, CapabilityMode, RiskLevel
from runbook_guard.core.errors import PolicyViolationError
from runbook_guard.schemas.plan import ChangePlan
from runbook_guard.schemas.receipt import ApprovalReceipt
from runbook_guard.utils.clock import utc_now

_RISK_ORDER: dict[RiskLevel, int] = {
    RiskLevel.low: 0,
    RiskLevel.medium: 1,
    RiskLevel.high: 2,
    RiskLevel.critical: 3,
}


class ApprovalThresholds:
    """Configurable approver roles per risk level."""

    def __init__(
        self,
        medium: str = "operator",
        high: str = "senior-operator",
        critical: str = "change-manager",
    ) -> None:
        """Initialise with approver role names for each risk tier."""
        self._roles: dict[RiskLevel, str] = {
            RiskLevel.low: "operator",
            RiskLevel.medium: medium,
            RiskLevel.high: high,
            RiskLevel.critical: critical,
        }

    def required_approver(self, risk: RiskLevel) -> str:
        """Return the approver role required for the given risk level."""
        return self._roles[risk]

    @classmethod
    def from_toml(cls, path: Path) -> ApprovalThresholds:
        """Load thresholds from a TOML file, using defaults for missing keys."""
        if not path.exists():
            return cls()
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        approvals = data.get("approvals", {})
        return cls(
            medium=approvals.get("medium_risk_requires", "operator"),
            high=approvals.get("high_risk_requires", "senior-operator"),
            critical=approvals.get("critical_risk_requires", "change-manager"),
        )


class ApprovalPolicy:
    """Decide whether a plan requires explicit approval."""

    def __init__(
        self,
        threshold: RiskLevel,
        require_for_writes: bool,
        thresholds: ApprovalThresholds | None = None,
    ) -> None:
        """Initialise the policy.

        Args:
            threshold: Minimum risk level that triggers approval.
            require_for_writes: When True any write action requires approval.
            thresholds: Optional per-level escalation configuration.
        """
        self.threshold = threshold
        self.require_for_writes = require_for_writes
        self.thresholds = thresholds or ApprovalThresholds()

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def requires_approval(self, plan: ChangePlan) -> bool:
        """Return True when the plan must be approved before execution."""
        has_writes = any(action.mode == CapabilityMode.write for action in plan.actions)
        if not has_writes:
            return False
        if self.require_for_writes:
            return True
        # When require_for_writes is False, auto-approve low-risk dry-run plans.
        if plan.risk_level == RiskLevel.low and self._is_dry_run_only(plan):
            return False
        return _RISK_ORDER[plan.risk_level] >= _RISK_ORDER[self.threshold]

    def required_approver(self, plan: ChangePlan) -> str | None:
        """Return the approver role needed for this plan, or None if not required."""
        if not self.requires_approval(plan):
            return None
        return self.thresholds.required_approver(plan.risk_level)

    def assert_approved(self, plan: ChangePlan, receipt: ApprovalReceipt) -> None:
        """Raise PolicyViolationError when approval is required but not granted.

        Critical-risk plans additionally require a non-empty approver identity.
        """
        if not self.requires_approval(plan):
            return
        if receipt.status != ApprovalStatus.approved:
            raise PolicyViolationError(
                f"plan requires approval but status is '{receipt.status}'; "
                "obtain explicit approval before executing write actions"
            )
        if plan.risk_level == RiskLevel.critical and not receipt.approver:
            raise PolicyViolationError(
                "critical-risk plan requires an identified approver; "
                "set approver identity on the ApprovalReceipt"
            )

    def validate_execution_ready(
        self, plan: ChangePlan, receipt: ApprovalReceipt
    ) -> None:
        """Defense-in-depth: call immediately before executing write actions.

        This is a belt-and-suspenders check complementing the workflow's own
        approval guards.  It delegates to ``assert_approved`` so that all
        invariants defined there are enforced without duplication.
        """
        self.assert_approved(plan, receipt)

    def initial_receipt(self, plan: ChangePlan) -> ApprovalReceipt:
        """Return the initial approval state for a plan."""
        if self.requires_approval(plan):
            return ApprovalReceipt(status=ApprovalStatus.pending)
        return ApprovalReceipt(
            status=ApprovalStatus.not_required,
            rationale="approval not required by current policy",
            decided_at=utc_now(),
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _is_dry_run_only(plan: ChangePlan) -> bool:
        """Return True when every action in the plan supports dry-run."""
        return all(action.dry_run_supported for action in plan.actions)
