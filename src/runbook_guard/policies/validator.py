"""Unified request validator combining engine, approvals, and budgets."""

from __future__ import annotations

from runbook_guard.core.errors import PolicyViolationError
from runbook_guard.schemas.plan import ChangePlan
from runbook_guard.schemas.policy import ValidationResult
from runbook_guard.schemas.request import RunbookRequest

from .approvals import ApprovalPolicy
from .budgets import BudgetTracker, CapabilityBudget
from .engine import PolicyEngine


class RequestValidator:
    """Single entry-point for full policy validation of a request/plan pair.

    Combines PolicyEngine, ApprovalPolicy, and BudgetTracker checks into one
    validate() call that returns a typed ValidationResult instead of raising.
    Callers that prefer exception-based flow can inspect ``result.violations``
    or call ``result.is_blocked``.
    """

    def __init__(
        self,
        engine: PolicyEngine,
        approval_policy: ApprovalPolicy,
        budget: CapabilityBudget,
    ) -> None:
        """Initialise the validator with its collaborating policies.

        Args:
            engine: Capability allowlist/denylist engine.
            approval_policy: Approval threshold and escalation rules.
            budget: Static budget configuration used to build a tracker.
        """
        self._engine = engine
        self._approval_policy = approval_policy
        self._budget = budget

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def validate(
        self,
        request: RunbookRequest,
        plan: ChangePlan,
    ) -> ValidationResult:
        """Run all policy checks and return a typed ValidationResult.

        Does not raise; all violations are collected into the result.

        Args:
            request: The incoming operator request.
            plan: The plan generated from the request.

        Returns:
            A ValidationResult describing every violation found.
        """
        violations: list[str] = []

        violations.extend(self._run_engine_checks(request, plan))
        violations.extend(self._run_budget_checks(request, plan))

        passed = len(violations) == 0
        requires_approval = self._approval_policy.requires_approval(plan)
        required_approver = self._approval_policy.required_approver(plan)

        return ValidationResult(
            passed=passed,
            violations=violations,
            requires_approval=requires_approval,
            required_approver=required_approver,
            risk_level=plan.risk_level,
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _run_engine_checks(self, request: RunbookRequest, plan: ChangePlan) -> list[str]:
        """Collect engine violations without raising."""
        collected: list[str] = []
        for check in (
            lambda: self._engine.validate_request(request),
            lambda: self._engine.validate_plan(plan),
        ):
            try:
                check()  # type: ignore[no-untyped-call]
            except PolicyViolationError as exc:
                collected.append(str(exc))
        return collected

    def _run_budget_checks(self, request: RunbookRequest, plan: ChangePlan) -> list[str]:
        """Dry-run budget consumption and collect exhaustion violations."""
        tracker = BudgetTracker(budget=self._budget)
        collected: list[str] = []

        for cap in request.requested_read_capabilities:
            if cap not in self._budget.allowed_read_capabilities:
                continue
            try:
                tracker.consume_read(cap)
            except PolicyViolationError as exc:
                collected.append(str(exc))
                break

        for cap in request.requested_write_capabilities:
            if cap not in self._budget.allowed_write_capabilities:
                continue
            try:
                tracker.consume_write(cap)
            except PolicyViolationError as exc:
                collected.append(str(exc))
                break

        return collected
