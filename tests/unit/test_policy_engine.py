"""Policy engine tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from runbook_guard.core.enums import ApprovalStatus, CapabilityMode, RiskLevel
from runbook_guard.core.errors import PolicyViolationError
from runbook_guard.policies.approvals import ApprovalPolicy, ApprovalThresholds
from runbook_guard.policies.budgets import (
    BudgetTracker,
    CapabilityBudget,
    RiskLimitConfig,
    default_budget,
)
from runbook_guard.policies.engine import PolicyEngine
from runbook_guard.policies.validator import RequestValidator
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.receipt import ApprovalReceipt
from runbook_guard.schemas.request import RunbookRequest

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_request(
    *,
    reads: list[str] | None = None,
    writes: list[str] | None = None,
    risk: RiskLevel = RiskLevel.medium,
    dry_run: bool = True,
) -> RunbookRequest:
    return RunbookRequest(
        request_id="req-test",
        title="Test request",
        objective="Testing policy enforcement",
        requested_read_capabilities=reads or [],
        requested_write_capabilities=writes or [],
        risk_level=risk,
        dry_run=dry_run,
    )


def _make_plan(
    *,
    actions: list[PlanAction] | None = None,
    risk: RiskLevel = RiskLevel.medium,
    capabilities: list[str] | None = None,
) -> ChangePlan:
    return ChangePlan(
        plan_id="plan-test",
        summary="Test plan",
        risk_level=risk,
        required_capabilities=capabilities or [],
        actions=actions or [],
    )


def _write_action(capability: str = "github.pull_request.create") -> PlanAction:
    return PlanAction(
        action_id="act-w",
        title="Write action",
        description="A write action",
        capability=capability,
        mode=CapabilityMode.write,
        tool="github",
        dry_run_supported=True,
    )


def _read_action(capability: str = "github.read") -> PlanAction:
    return PlanAction(
        action_id="act-r",
        title="Read action",
        description="A read action",
        capability=capability,
        mode=CapabilityMode.read,
        tool="github",
        dry_run_supported=True,
    )


# ---------------------------------------------------------------------------
# PolicyEngine: request validation
# ---------------------------------------------------------------------------


def test_policy_engine_accepts_allowed_capabilities() -> None:
    """Allowed read capability passes without exception."""
    engine = PolicyEngine(default_budget())
    request = _make_request(reads=["github.read"])
    engine.validate_request(request)  # must not raise


def test_policy_engine_rejects_unknown_write_capability() -> None:
    """Unknown write capability raises PolicyViolationError."""
    engine = PolicyEngine(default_budget())
    request = _make_request(writes=["unsupported.write"])
    with pytest.raises(PolicyViolationError, match="unsupported write capability"):
        engine.validate_request(request)


def test_policy_engine_rejects_denied_read_capability() -> None:
    """Explicitly denied capability raises on read."""
    engine = PolicyEngine(default_budget())
    request = _make_request(reads=["shell.exec.raw"])
    with pytest.raises(PolicyViolationError, match="denied read capability"):
        engine.validate_request(request)


def test_policy_engine_rejects_denied_write_capability() -> None:
    """Explicitly denied capability raises on write."""
    engine = PolicyEngine(default_budget())
    request = _make_request(writes=["kubectl.apply.raw"])
    with pytest.raises(PolicyViolationError, match="denied write capability"):
        engine.validate_request(request)


def test_policy_engine_accepts_allowed_write() -> None:
    """Allowed write capability passes without exception."""
    engine = PolicyEngine(default_budget())
    request = _make_request(writes=["github.pull_request.create"])
    engine.validate_request(request)


# ---------------------------------------------------------------------------
# PolicyEngine: risk-level validation
# ---------------------------------------------------------------------------


def test_low_risk_request_with_allowed_caps_passes() -> None:
    """Low-risk request with allowed capabilities is accepted."""
    engine = PolicyEngine(default_budget())
    request = _make_request(reads=["github.read"], risk=RiskLevel.low)
    engine.validate_request(request)


def test_high_risk_request_with_normal_caps_passes() -> None:
    """High-risk request that only uses allowed capabilities is accepted."""
    engine = PolicyEngine(default_budget())
    request = _make_request(reads=["github.read"], risk=RiskLevel.high)
    engine.validate_request(request)


def test_critical_risk_request_with_allowed_caps_passes() -> None:
    """Critical-risk request using allowed capabilities is accepted."""
    engine = PolicyEngine(default_budget())
    request = _make_request(writes=["github.pull_request.create"], risk=RiskLevel.critical)
    engine.validate_request(request)


# ---------------------------------------------------------------------------
# PolicyEngine: plan validation
# ---------------------------------------------------------------------------


def test_plan_write_count_within_limit_passes() -> None:
    """Plan with write count at the global limit is accepted."""
    budget = default_budget()  # max_write_actions=2
    engine = PolicyEngine(budget)
    plan = _make_plan(actions=[_write_action(), _write_action()])
    engine.validate_plan(plan)


def test_plan_exceeds_global_write_limit_raises() -> None:
    """Plan exceeding global max_write_actions raises PolicyViolationError."""
    budget = default_budget()  # max_write_actions=2
    engine = PolicyEngine(budget)
    plan = _make_plan(
        actions=[_write_action(), _write_action(), _write_action()],
        risk=RiskLevel.low,  # use low so risk limit doesn't fire first
    )
    with pytest.raises(PolicyViolationError, match="exceeds max write actions"):
        engine.validate_plan(plan)


def test_plan_exceeds_risk_level_write_limit_raises() -> None:
    """Critical-risk plan with >1 write action raises PolicyViolationError."""
    budget = CapabilityBudget(
        allowed_write_capabilities=["github.pull_request.create"],
        max_write_actions=10,
        risk_limits=RiskLimitConfig(critical=1),
    )
    engine = PolicyEngine(budget)
    plan = _make_plan(
        actions=[_write_action(), _write_action()],
        risk=RiskLevel.critical,
    )
    with pytest.raises(PolicyViolationError, match="risk_level='critical'"):
        engine.validate_plan(plan)


def test_plan_with_denied_capability_raises() -> None:
    """Plan referencing a denied capability raises PolicyViolationError."""
    engine = PolicyEngine(default_budget())
    plan = _make_plan(capabilities=["terraform.apply.raw"])
    with pytest.raises(PolicyViolationError, match="denied capability"):
        engine.validate_plan(plan)


def test_plan_exceeds_read_limit_raises() -> None:
    """Plan exceeding max_read_actions raises PolicyViolationError."""
    budget = CapabilityBudget(
        allowed_read_capabilities=["github.read"],
        max_read_actions=2,
    )
    engine = PolicyEngine(budget)
    plan = _make_plan(actions=[_read_action(), _read_action(), _read_action()])
    with pytest.raises(PolicyViolationError, match="exceeds max read actions"):
        engine.validate_plan(plan)


# ---------------------------------------------------------------------------
# BudgetTracker: runtime exhaustion
# ---------------------------------------------------------------------------


def test_budget_tracker_read_exhaustion_raises() -> None:
    """Consuming more reads than the budget allows raises PolicyViolationError."""
    budget = CapabilityBudget(
        allowed_read_capabilities=["github.read"],
        max_read_actions=2,
    )
    tracker = BudgetTracker(budget=budget)
    tracker.consume_read("github.read")
    tracker.consume_read("github.read")
    with pytest.raises(PolicyViolationError, match="read budget exhausted"):
        tracker.consume_read("github.read")


def test_budget_tracker_write_exhaustion_raises() -> None:
    """Consuming more writes than the budget allows raises PolicyViolationError."""
    budget = CapabilityBudget(
        allowed_write_capabilities=["github.pull_request.create"],
        max_write_actions=1,
    )
    tracker = BudgetTracker(budget=budget)
    tracker.consume_write("github.pull_request.create")
    with pytest.raises(PolicyViolationError, match="write budget exhausted"):
        tracker.consume_write("github.pull_request.create")


def test_budget_tracker_capability_rate_limit_raises() -> None:
    """Per-capability rate limit raises PolicyViolationError when exceeded."""
    budget = CapabilityBudget(
        allowed_write_capabilities=["issue.comment.write"],
        max_write_actions=10,
        capability_rate_limits={"issue.comment.write": 2},
    )
    tracker = BudgetTracker(budget=budget)
    tracker.consume_write("issue.comment.write")
    tracker.consume_write("issue.comment.write")
    with pytest.raises(PolicyViolationError, match="capability rate limit reached"):
        tracker.consume_write("issue.comment.write")


def test_budget_tracker_counts_correctly() -> None:
    """BudgetTracker accurately reflects consumed counts."""
    budget = CapabilityBudget(
        allowed_read_capabilities=["github.read"],
        max_read_actions=5,
    )
    tracker = BudgetTracker(budget=budget)
    tracker.consume_read("github.read")
    tracker.consume_read("github.read")
    assert tracker.read_count == 2
    assert tracker.capability_count("github.read") == 2
    assert tracker.write_count == 0


# ---------------------------------------------------------------------------
# ApprovalPolicy: thresholds and escalation
# ---------------------------------------------------------------------------


def test_approval_not_required_for_read_only_plan() -> None:
    """Read-only plans never require approval."""
    policy = ApprovalPolicy(threshold=RiskLevel.low, require_for_writes=True)
    plan = _make_plan(actions=[_read_action()])
    assert not policy.requires_approval(plan)


def test_approval_required_when_require_for_writes_true() -> None:
    """require_for_writes=True forces approval for any write action."""
    policy = ApprovalPolicy(threshold=RiskLevel.high, require_for_writes=True)
    plan = _make_plan(actions=[_write_action()], risk=RiskLevel.low)
    assert policy.requires_approval(plan)


def test_low_risk_dry_run_auto_approved() -> None:
    """Low-risk plan with all dry_run_supported actions is auto-approved."""
    policy = ApprovalPolicy(threshold=RiskLevel.medium, require_for_writes=False)
    plan = _make_plan(actions=[_write_action()], risk=RiskLevel.low)
    assert not policy.requires_approval(plan)


def test_medium_risk_meets_threshold_requires_approval() -> None:
    """Medium-risk plan at the threshold requires approval."""
    policy = ApprovalPolicy(threshold=RiskLevel.medium, require_for_writes=False)
    plan = _make_plan(actions=[_write_action()], risk=RiskLevel.medium)
    assert policy.requires_approval(plan)


def test_high_risk_exceeds_threshold_requires_approval() -> None:
    """High-risk plan above the threshold requires approval."""
    policy = ApprovalPolicy(threshold=RiskLevel.medium, require_for_writes=False)
    plan = _make_plan(actions=[_write_action()], risk=RiskLevel.high)
    assert policy.requires_approval(plan)


def test_critical_risk_requires_identified_approver() -> None:
    """assert_approved raises when critical plan approver is not set."""
    policy = ApprovalPolicy(threshold=RiskLevel.medium, require_for_writes=False)
    plan = _make_plan(actions=[_write_action()], risk=RiskLevel.critical)
    receipt = ApprovalReceipt(status=ApprovalStatus.approved, approver=None)
    with pytest.raises(PolicyViolationError, match="identified approver"):
        policy.assert_approved(plan, receipt)


def test_critical_risk_approved_with_approver_identity_passes() -> None:
    """assert_approved passes when critical plan has an approver identity."""
    policy = ApprovalPolicy(threshold=RiskLevel.medium, require_for_writes=False)
    plan = _make_plan(actions=[_write_action()], risk=RiskLevel.critical)
    receipt = ApprovalReceipt(
        status=ApprovalStatus.approved,
        approver="change-manager@example.com",
    )
    policy.assert_approved(plan, receipt)  # must not raise


def test_assert_approved_raises_for_pending_receipt() -> None:
    """assert_approved raises when approval is required but status is pending."""
    policy = ApprovalPolicy(threshold=RiskLevel.medium, require_for_writes=True)
    plan = _make_plan(actions=[_write_action()], risk=RiskLevel.medium)
    receipt = ApprovalReceipt(status=ApprovalStatus.pending)
    with pytest.raises(PolicyViolationError, match="requires approval"):
        policy.assert_approved(plan, receipt)


def test_approver_role_escalation() -> None:
    """required_approver returns the correct escalated role per risk level."""
    thresholds = ApprovalThresholds(
        medium="operator",
        high="senior-operator",
        critical="change-manager",
    )
    policy = ApprovalPolicy(
        threshold=RiskLevel.medium,
        require_for_writes=False,
        thresholds=thresholds,
    )
    high_plan = _make_plan(actions=[_write_action()], risk=RiskLevel.high)
    critical_plan = _make_plan(actions=[_write_action()], risk=RiskLevel.critical)
    assert policy.required_approver(high_plan) == "senior-operator"
    assert policy.required_approver(critical_plan) == "change-manager"


def test_approval_thresholds_from_toml(tmp_path: Path) -> None:
    """ApprovalThresholds.from_toml loads roles from a TOML config file."""
    toml_content = (
        "[approvals]\n"
        'medium_risk_requires = "lead-engineer"\n'
        'high_risk_requires = "head-of-engineering"\n'
        'critical_risk_requires = "cto"\n'
    )
    config_file = tmp_path / "approvals.toml"
    config_file.write_text(toml_content, encoding="utf-8")
    thresholds = ApprovalThresholds.from_toml(config_file)
    assert thresholds.required_approver(RiskLevel.medium) == "lead-engineer"
    assert thresholds.required_approver(RiskLevel.high) == "head-of-engineering"
    assert thresholds.required_approver(RiskLevel.critical) == "cto"


def test_approval_thresholds_from_missing_toml_uses_defaults(tmp_path: Path) -> None:
    """ApprovalThresholds.from_toml falls back to defaults for a missing file."""
    thresholds = ApprovalThresholds.from_toml(tmp_path / "nonexistent.toml")
    assert thresholds.required_approver(RiskLevel.critical) == "change-manager"


# ---------------------------------------------------------------------------
# RequestValidator: combined checks
# ---------------------------------------------------------------------------


def _make_validator(budget: CapabilityBudget | None = None) -> RequestValidator:
    b = budget or default_budget()
    engine = PolicyEngine(b)
    approval_policy = ApprovalPolicy(
        threshold=RiskLevel.medium,
        require_for_writes=False,
    )
    return RequestValidator(engine=engine, approval_policy=approval_policy, budget=b)


def test_validator_passes_clean_request_and_plan() -> None:
    """Clean request and plan produces a passing ValidationResult."""
    validator = _make_validator()
    request = _make_request(reads=["github.read"])
    plan = _make_plan(actions=[_read_action()], risk=RiskLevel.low)
    result = validator.validate(request, plan)
    assert result.passed
    assert result.violations == []
    assert not result.is_blocked


def test_validator_collects_engine_violation() -> None:
    """Engine violation is captured in violations list without raising."""
    validator = _make_validator()
    request = _make_request(writes=["unsupported.write"])
    plan = _make_plan()
    result = validator.validate(request, plan)
    assert not result.passed
    assert any("unsupported write capability" in v for v in result.violations)


def test_validator_marks_requires_approval_correctly() -> None:
    """Validator reports requires_approval=True for medium-risk write plans."""
    b = default_budget()
    engine = PolicyEngine(b)
    approval_policy = ApprovalPolicy(
        threshold=RiskLevel.medium,
        require_for_writes=False,
    )
    validator = RequestValidator(engine=engine, approval_policy=approval_policy, budget=b)
    request = _make_request(writes=["github.pull_request.create"])
    plan = _make_plan(actions=[_write_action()], risk=RiskLevel.medium)
    result = validator.validate(request, plan)
    assert result.requires_approval
    assert result.required_approver == "operator"


def test_validator_denylist_violation_captured() -> None:
    """Denylist violation appears in the result violations list."""
    validator = _make_validator()
    request = _make_request(reads=["shell.exec.raw"])
    plan = _make_plan(capabilities=["shell.exec.raw"])
    result = validator.validate(request, plan)
    assert not result.passed
    assert len(result.violations) >= 1
    combined = " ".join(result.violations)
    assert "denied" in combined
