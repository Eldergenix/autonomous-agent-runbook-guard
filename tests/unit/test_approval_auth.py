"""Tests for ApprovalAuthenticator and validate_execution_ready defense-in-depth."""

from __future__ import annotations

import hashlib

import pytest

from runbook_guard.core.enums import ApprovalStatus, CapabilityMode, RiskLevel
from runbook_guard.core.errors import PolicyViolationError
from runbook_guard.policies.approvals import ApprovalPolicy
from runbook_guard.policies.auth import ApprovalAuthenticator, TokenApproverIdentity
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.receipt import ApprovalReceipt

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _write_plan(risk: RiskLevel = RiskLevel.medium) -> ChangePlan:
    action = PlanAction(
        action_id="act-1",
        title="Write action",
        description="A write action",
        capability="github.pull_request.create",
        mode=CapabilityMode.write,
        tool="github",
        dry_run_supported=True,
    )
    return ChangePlan(
        plan_id="plan-1",
        summary="Test plan",
        risk_level=risk,
        required_capabilities=["github.pull_request.create"],
        actions=[action],
    )


def _approval_policy(
    threshold: RiskLevel = RiskLevel.medium,
    require_for_writes: bool = True,
) -> ApprovalPolicy:
    return ApprovalPolicy(
        threshold=threshold,
        require_for_writes=require_for_writes,
    )


# ---------------------------------------------------------------------------
# TokenApproverIdentity
# ---------------------------------------------------------------------------


def test_token_identity_from_token_verified() -> None:
    """Correct token produces is_verified=True."""
    sample = "fixture"
    expected = _sha256(sample)
    identity = TokenApproverIdentity.from_token("alice", sample, expected)
    assert identity.is_verified is True
    assert identity.username == "alice"


def test_token_identity_from_token_unverified() -> None:
    """Wrong token produces is_verified=False."""
    expected = _sha256("correct-token")
    identity = TokenApproverIdentity.from_token("alice", "wrong-token", expected)
    assert identity.is_verified is False


# ---------------------------------------------------------------------------
# ApprovalAuthenticator: no registry configured
# ---------------------------------------------------------------------------


def test_authenticator_no_registry_trusts_username() -> None:
    """Empty registry with require_authentication=False returns verified identity."""
    auth = ApprovalAuthenticator()
    identity = auth.authenticate("alice", "any-token")
    assert identity.is_verified is True
    assert identity.username == "alice"


# ---------------------------------------------------------------------------
# ApprovalAuthenticator: registry present, auth not required
# ---------------------------------------------------------------------------


def test_authenticator_with_registry_valid_token() -> None:
    """Registered user with correct token is verified."""
    auth = ApprovalAuthenticator(require_authentication=False)
    auth.register_approver("alice", "my-token")
    identity = auth.authenticate("alice", "my-token")
    assert identity.is_verified is True


def test_authenticator_with_registry_invalid_token() -> None:
    """Registered user with wrong token is not verified but no error is raised."""
    auth = ApprovalAuthenticator(require_authentication=False)
    auth.register_approver("alice", "correct-token")
    identity = auth.authenticate("alice", "wrong-token")
    assert identity.is_verified is False


# ---------------------------------------------------------------------------
# ApprovalAuthenticator: require_authentication=True
# ---------------------------------------------------------------------------


def test_authenticator_required_invalid_raises() -> None:
    """require_authentication=True with wrong token raises PolicyViolationError."""
    auth = ApprovalAuthenticator(require_authentication=True)
    auth.register_approver("alice", "correct-token")
    with pytest.raises(PolicyViolationError, match="invalid approval token"):
        auth.authenticate("alice", "wrong-token")


def test_authenticator_required_unknown_user_raises() -> None:
    """require_authentication=True with unknown user raises PolicyViolationError."""
    auth = ApprovalAuthenticator(
        _token_registry={"alice": _sha256("token")},
        require_authentication=True,
    )
    with pytest.raises(PolicyViolationError, match="not in the approval registry"):
        auth.authenticate("unknown-user", "token")


# ---------------------------------------------------------------------------
# ApprovalAuthenticator: from_env
# ---------------------------------------------------------------------------


def test_authenticator_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """from_env loads registry and require flag from environment variables."""
    alice_hash = _sha256("alice-token")
    bob_hash = _sha256("bob-token")
    monkeypatch.setenv(
        "RUNBOOK_GUARD_APPROVAL_TOKENS",
        f"alice:{alice_hash},bob:{bob_hash}",
    )
    monkeypatch.setenv("RUNBOOK_GUARD_REQUIRE_APPROVAL_AUTH", "true")

    auth = ApprovalAuthenticator.from_env()

    assert auth.require_authentication is True
    alice_id = auth.authenticate("alice", "alice-token")
    assert alice_id.is_verified is True
    bob_id = auth.authenticate("bob", "bob-token")
    assert bob_id.is_verified is True


def test_authenticator_from_env_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """from_env with no env vars produces an unenforced empty-registry authenticator."""
    monkeypatch.delenv("RUNBOOK_GUARD_APPROVAL_TOKENS", raising=False)
    monkeypatch.delenv("RUNBOOK_GUARD_REQUIRE_APPROVAL_AUTH", raising=False)

    auth = ApprovalAuthenticator.from_env()

    assert auth.require_authentication is False
    identity = auth.authenticate("anyone", "any-token")
    assert identity.is_verified is True


# ---------------------------------------------------------------------------
# ApprovalAuthenticator: register_approver
# ---------------------------------------------------------------------------


def test_register_approver_returns_hash() -> None:
    """register_approver returns the SHA-256 hex digest of the token."""
    auth = ApprovalAuthenticator()
    sample = "fixture"
    returned_hash = auth.register_approver("carol", sample)
    assert returned_hash == _sha256(sample)
    # Subsequent authenticate with the same token succeeds.
    auth.require_authentication = True
    identity = auth.authenticate("carol", sample)
    assert identity.is_verified is True


# ---------------------------------------------------------------------------
# validate_execution_ready: defense-in-depth
# ---------------------------------------------------------------------------


def test_validate_execution_ready_raises_when_not_approved() -> None:
    """validate_execution_ready raises PolicyViolationError for a pending receipt."""
    policy = _approval_policy()
    plan = _write_plan()
    receipt = ApprovalReceipt(status=ApprovalStatus.pending)
    with pytest.raises(PolicyViolationError, match="requires approval"):
        policy.validate_execution_ready(plan, receipt)


def test_validate_execution_ready_passes_when_approved() -> None:
    """validate_execution_ready does not raise when receipt is approved."""
    policy = _approval_policy()
    plan = _write_plan()
    receipt = ApprovalReceipt(
        status=ApprovalStatus.approved, approver="operator@example.com"
    )
    policy.validate_execution_ready(plan, receipt)  # must not raise


def test_validate_execution_ready_raises_critical_no_approver() -> None:
    """validate_execution_ready raises for critical plan missing approver identity."""
    policy = _approval_policy(threshold=RiskLevel.medium, require_for_writes=True)
    plan = _write_plan(risk=RiskLevel.critical)
    receipt = ApprovalReceipt(status=ApprovalStatus.approved, approver=None)
    with pytest.raises(PolicyViolationError, match="identified approver"):
        policy.validate_execution_ready(plan, receipt)


# ---------------------------------------------------------------------------
# Backward-compat: existing ApprovalPolicy patterns still work
# ---------------------------------------------------------------------------


def test_backward_compat_approval_policy() -> None:
    """Core ApprovalPolicy methods behave identically after the modification."""
    policy = ApprovalPolicy(threshold=RiskLevel.medium, require_for_writes=False)
    plan = _write_plan(risk=RiskLevel.low)

    # Low-risk dry-run-only plan should not require approval.
    assert not policy.requires_approval(plan)

    # initial_receipt reflects auto-approval.
    receipt = policy.initial_receipt(plan)
    assert receipt.status == ApprovalStatus.not_required

    # assert_approved should not raise for an auto-approved plan.
    policy.assert_approved(plan, receipt)

    # validate_execution_ready delegates to assert_approved — also must not raise.
    policy.validate_execution_ready(plan, receipt)
