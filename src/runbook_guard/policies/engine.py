"""Policy validation logic."""

from __future__ import annotations

from runbook_guard.core.enums import RiskLevel
from runbook_guard.core.errors import PolicyViolationError
from runbook_guard.schemas.plan import ChangePlan
from runbook_guard.schemas.request import RunbookRequest

from .budgets import CapabilityBudget

# Risk-level ordering for threshold comparisons.
_RISK_ORDER: dict[RiskLevel, int] = {
    RiskLevel.low: 0,
    RiskLevel.medium: 1,
    RiskLevel.high: 2,
    RiskLevel.critical: 3,
}


class PolicyEngine:
    """Validate requests and plans against capability budgets."""

    def __init__(self, budget: CapabilityBudget) -> None:
        """Initialise the engine with a capability budget."""
        self.budget = budget

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def validate_request(self, request: RunbookRequest) -> None:
        """Validate requested capabilities before planning.

        Raises PolicyViolationError on the first detected violation.
        """
        self._check_read_capabilities(request)
        self._check_write_capabilities(request)
        self._check_risk_level_write_cap(request)

    def validate_plan(self, plan: ChangePlan) -> None:
        """Validate a typed plan before execution.

        Raises PolicyViolationError on the first detected violation.
        """
        self._check_plan_denied_capabilities(plan)
        self._check_plan_write_count(plan)
        self._check_plan_risk_write_limit(plan)
        self._check_plan_read_count(plan)

    # ------------------------------------------------------------------
    # Private helpers: request validation
    # ------------------------------------------------------------------

    def _check_read_capabilities(self, request: RunbookRequest) -> None:
        for cap in request.requested_read_capabilities:
            if cap in self.budget.denied_capabilities:
                raise PolicyViolationError(
                    f"denied read capability '{cap}': "
                    "this capability is explicitly blocked by policy"
                )
            if cap not in self.budget.allowed_read_capabilities:
                raise PolicyViolationError(
                    f"unsupported read capability '{cap}': "
                    "add it to the allowlist before requesting it"
                )

    def _check_write_capabilities(self, request: RunbookRequest) -> None:
        for cap in request.requested_write_capabilities:
            if cap in self.budget.denied_capabilities:
                raise PolicyViolationError(
                    f"denied write capability '{cap}': "
                    "this capability is explicitly blocked by policy"
                )
            if cap not in self.budget.allowed_write_capabilities:
                raise PolicyViolationError(
                    f"unsupported write capability '{cap}': "
                    "add it to the allowlist before requesting it"
                )

    def _check_risk_level_write_cap(self, request: RunbookRequest) -> None:
        """High-risk and critical requests may not request raw-exec capabilities."""
        if _RISK_ORDER[request.risk_level] < _RISK_ORDER[RiskLevel.high]:
            return
        raw_caps = {
            cap
            for cap in (request.requested_read_capabilities + request.requested_write_capabilities)
            if cap in self.budget.denied_capabilities
        }
        if raw_caps:
            caps_str = ", ".join(sorted(raw_caps))
            raise PolicyViolationError(
                f"high/critical-risk request references denied capabilities: {caps_str}"
            )

    # ------------------------------------------------------------------
    # Private helpers: plan validation
    # ------------------------------------------------------------------

    def _check_plan_denied_capabilities(self, plan: ChangePlan) -> None:
        for cap in plan.required_capabilities:
            if cap in self.budget.denied_capabilities:
                raise PolicyViolationError(
                    f"plan contains denied capability '{cap}': "
                    "remove it or request a policy exception"
                )

    def _check_plan_write_count(self, plan: ChangePlan) -> None:
        write_count = sum(1 for action in plan.actions if action.mode == "write")
        if write_count > self.budget.max_write_actions:
            raise PolicyViolationError(
                f"plan exceeds max write actions: {write_count} > "
                f"{self.budget.max_write_actions} (global limit)"
            )

    def _check_plan_risk_write_limit(self, plan: ChangePlan) -> None:
        """Enforce stricter per-risk-level write limits."""
        risk_limit = self.budget.risk_limits.limit_for(plan.risk_level)
        write_count = sum(1 for action in plan.actions if action.mode == "write")
        if write_count > risk_limit:
            raise PolicyViolationError(
                f"plan with risk_level='{plan.risk_level}' exceeds allowed write "
                f"actions: {write_count} > {risk_limit}"
            )

    def _check_plan_read_count(self, plan: ChangePlan) -> None:
        read_count = sum(1 for action in plan.actions if action.mode == "read")
        if read_count > self.budget.max_read_actions:
            raise PolicyViolationError(
                f"plan exceeds max read actions: {read_count} > {self.budget.max_read_actions}"
            )
