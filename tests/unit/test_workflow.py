"""Workflow unit tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from runbook_guard.agents.evidence import EvidenceAgent
from runbook_guard.agents.executor import ExecutorAgent
from runbook_guard.agents.intake import IntakeAgent
from runbook_guard.agents.planner import PlannerAgent
from runbook_guard.agents.postcheck import PostcheckAgent
from runbook_guard.agents.verifier import VerifierAgent
from runbook_guard.core.enums import (
    ApprovalStatus,
    CapabilityMode,
    CheckStatus,
    RiskLevel,
    WorkflowStatus,
)
from runbook_guard.core.errors import (
    ApprovalRejectedError,
    ExecutionError,
    PolicyViolationError,
    WorkflowStateError,
)
from runbook_guard.core.graph_seam import (
    AbstractEdgeCondition,
    AbstractGraphNode,
    GraphNodeInput,
    GraphNodeOutput,
    build_node_registry,
    extract_state_key,
)
from runbook_guard.core.state import WorkflowState
from runbook_guard.core.workflow import RunbookGuardWorkflow
from runbook_guard.policies.approvals import ApprovalPolicy
from runbook_guard.policies.budgets import default_budget
from runbook_guard.policies.engine import PolicyEngine
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.receipt import ApprovalReceipt, ExecutionReceipt
from runbook_guard.schemas.request import PostconditionSpec, RunbookRequest
from runbook_guard.storage.audit_store import FileAuditStore
from runbook_guard.storage.memory import InMemoryWorkflowStore
from runbook_guard.tools.base import BaseWriteToolAdapter
from runbook_guard.tools.read.github import GitHubReadAdapter
from runbook_guard.tools.write.github_pr import GitHubPullRequestWriteAdapter
from runbook_guard.utils.ids import make_child_id

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _workflow(tmp_path: Path, require_approval_for_writes: bool = True) -> RunbookGuardWorkflow:
    """Build a fully-wired workflow instance backed by temp storage."""
    budget = default_budget()
    return RunbookGuardWorkflow(
        intake=IntakeAgent(),
        evidence=EvidenceAgent([GitHubReadAdapter()]),
        planner=PlannerAgent(),
        verifier=VerifierAgent(),
        executor=ExecutorAgent([GitHubPullRequestWriteAdapter()]),
        postcheck=PostcheckAgent(),
        policy_engine=PolicyEngine(budget),
        approval_policy=ApprovalPolicy(budget.approval_risk_threshold, require_approval_for_writes),
        store=InMemoryWorkflowStore(),
        audit_store=FileAuditStore(tmp_path / "audits"),
    )


def _write_request(request_id: str = "req-write", dry_run: bool = True) -> RunbookRequest:
    """Return a request with a write capability."""
    return RunbookRequest(
        request_id=request_id,
        title="Create a safe PR",
        objective="Stage a PR for review",
        requested_read_capabilities=["github.read"],
        requested_write_capabilities=["github.pull_request.create"],
        dry_run=dry_run,
    )


def _write_plan(plan_id: str = "plan-t", approval_required: bool = False) -> ChangePlan:
    """Return a minimal ChangePlan with one write action."""
    return ChangePlan(
        plan_id=plan_id,
        summary="test plan",
        risk_level=RiskLevel.medium,
        required_capabilities=["github.pull_request.create"],
        actions=[
            PlanAction(
                action_id=f"{plan_id}-action-1",
                title="Write action",
                description="desc",
                capability="github.pull_request.create",
                mode=CapabilityMode.write,
                tool="github.pull_request.create",
                requires_approval=approval_required,
            )
        ],
        approval_required=approval_required,
    )


class _FailingWriteAdapter(BaseWriteToolAdapter):
    """Write adapter whose receipts always carry status='failed'."""

    def supports(self, capability: str) -> bool:
        """Accept any capability."""
        return True

    def execute(
        self, action: PlanAction, request: RunbookRequest, dry_run: bool
    ) -> ExecutionReceipt:
        """Return a receipt whose message contains 'failed'."""
        return ExecutionReceipt(
            receipt_id=make_child_id("receipt", action.action_id, "fail"),
            action_id=action.action_id,
            tool="fake.failing",
            mode=action.mode,
            status="failed",
            dry_run=dry_run,
            message="This action failed intentionally.",
        )


# ---------------------------------------------------------------------------
# Status transition tests
# ---------------------------------------------------------------------------


def test_plan_request_produces_approval_required_for_write(tmp_path: Path) -> None:
    """plan_request sets approval_required for a write request."""
    state = _workflow(tmp_path).plan_request(_write_request("req-plan-1"))
    assert state.status == WorkflowStatus.approval_required
    assert state.plan is not None
    assert len(state.evidence) >= 1


def test_plan_request_produces_planned_for_read_only(tmp_path: Path) -> None:
    """plan_request reaches planned when no writes are present."""
    wf = _workflow(tmp_path, require_approval_for_writes=False)
    request = RunbookRequest(
        request_id="req-read-only",
        title="Inspect GitHub repo",
        objective="Read-only review",
        requested_read_capabilities=["github.read"],
    )
    assert wf.plan_request(request).status == WorkflowStatus.planned


def test_execute_transitions_to_verified_when_approved(tmp_path: Path) -> None:
    """Approved execution transitions to verified and writes an audit bundle."""
    state, bundle = _workflow(tmp_path).execute_request(
        _write_request("req-exec"), approved=True, approver="tester"
    )
    assert state.status == WorkflowStatus.verified
    assert bundle is not None
    assert bundle.audit_path is not None
    assert bundle.audit_path.exists()


def test_plan_stores_snapshot_during_planning(tmp_path: Path) -> None:
    """Store always holds a record once plan_request is called."""
    wf = _workflow(tmp_path)
    state = wf.plan_request(_write_request("req-snapshot"))
    assert wf.store.get(state.workflow_id).workflow_id == state.workflow_id


# ---------------------------------------------------------------------------
# Approval gate tests
# ---------------------------------------------------------------------------


def test_execute_blocked_when_approval_pending(tmp_path: Path) -> None:
    """Unapproved execution leaves state as approval_required."""
    wf = _workflow(tmp_path)
    state = wf.plan_request(_write_request("req-blocked"))
    result, bundle = wf.execute_existing(state.workflow_id, approved=False)
    assert result.status == WorkflowStatus.approval_required
    assert bundle is None


def test_execute_records_approver_identity(tmp_path: Path) -> None:
    """The approver name is captured in the approval receipt."""
    state, _ = _workflow(tmp_path).execute_request(
        _write_request("req-approver"), approved=True, approver="alice"
    )
    assert state.approval.status == ApprovalStatus.approved
    assert state.approval.approver == "alice"


def test_execute_raises_on_rejected_approval(tmp_path: Path) -> None:
    """ApprovalRejectedError is raised when the receipt is rejected."""
    wf = _workflow(tmp_path)
    state = wf.plan_request(_write_request("req-rejected"))
    rejected = state.model_copy(
        update={"approval": ApprovalReceipt(status=ApprovalStatus.rejected)}
    )
    wf.store.save(rejected)
    with pytest.raises(ApprovalRejectedError):
        wf.execute_existing(state.workflow_id, approved=True)


# ---------------------------------------------------------------------------
# Policy violation tests
# ---------------------------------------------------------------------------


def test_denied_capability_raises_policy_violation(tmp_path: Path) -> None:
    """PolicyViolationError raised for a capability on the denylist."""
    request = RunbookRequest(
        request_id="req-denied",
        title="Run raw shell",
        objective="Execute arbitrary shell commands",
        requested_read_capabilities=["shell.exec.raw"],
    )
    with pytest.raises(PolicyViolationError):
        _workflow(tmp_path).plan_request(request)


def test_unsupported_write_capability_raises_policy_violation(tmp_path: Path) -> None:
    """PolicyViolationError raised for an unsupported write capability."""
    request = RunbookRequest(
        request_id="req-unsupported",
        title="Terraform apply",
        objective="Apply Terraform changes",
        requested_write_capabilities=["terraform.apply.custom"],
    )
    with pytest.raises(PolicyViolationError):
        _workflow(tmp_path).plan_request(request)


# ---------------------------------------------------------------------------
# Illegal state transition tests
# ---------------------------------------------------------------------------


def test_execute_from_pending_raises_workflow_state_error(tmp_path: Path) -> None:
    """Executing a pending workflow raises WorkflowStateError."""
    wf = _workflow(tmp_path)
    stub = WorkflowState(
        workflow_id="workflow-stuck",
        request=_write_request("req-stuck"),
        status=WorkflowStatus.pending,
        approval=ApprovalReceipt(status=ApprovalStatus.not_required),
    )
    wf.store.save(stub)
    with pytest.raises(WorkflowStateError):
        wf.execute_existing("workflow-stuck")


def test_execute_from_verified_raises_workflow_state_error(tmp_path: Path) -> None:
    """Re-executing a verified workflow raises WorkflowStateError."""
    wf = _workflow(tmp_path)
    state, _ = wf.execute_request(_write_request("req-double"), approved=True, approver="bot")
    with pytest.raises(WorkflowStateError):
        wf.execute_existing(state.workflow_id, approved=True)


def test_execute_missing_plan_raises_execution_error(tmp_path: Path) -> None:
    """ExecutionError raised when a planned state has no plan attached."""
    wf = _workflow(tmp_path)
    no_plan = WorkflowState(
        workflow_id="workflow-no-plan",
        request=_write_request("req-no-plan"),
        status=WorkflowStatus.planned,
        approval=ApprovalReceipt(status=ApprovalStatus.not_required),
        plan=None,
    )
    wf.store.save(no_plan)
    with pytest.raises(ExecutionError):
        wf.execute_existing("workflow-no-plan")


# ---------------------------------------------------------------------------
# Dry-run semantics tests
# ---------------------------------------------------------------------------


def test_dry_run_receipts_carry_dry_run_flag_and_produce_bundle(tmp_path: Path) -> None:
    """Dry-run write receipts have dry_run=True and a bundle is persisted."""
    request = RunbookRequest(
        request_id="req-dry",
        title="Dry run PR",
        objective="Test dry-run path",
        requested_write_capabilities=["github.pull_request.create"],
        dry_run=True,
    )
    state, bundle = _workflow(tmp_path).execute_request(request, approved=True, approver="ci")
    write_receipts = [r for r in state.execution_receipts if r.mode == "write"]
    assert all(r.dry_run for r in write_receipts)
    assert bundle is not None
    assert bundle.audit_path is not None
    assert bundle.audit_path.exists()


# ---------------------------------------------------------------------------
# Postcondition verification tests
# ---------------------------------------------------------------------------


def test_postconditions_pass_on_successful_execution(tmp_path: Path) -> None:
    """All postconditions pass for a normal successful run."""
    state, _ = _workflow(tmp_path).execute_request(
        _write_request("req-post-pass"), approved=True, approver="tester"
    )
    assert all(r.status == CheckStatus.passed for r in state.postcondition_results)


def test_failing_postcondition_marks_workflow_failed(tmp_path: Path) -> None:
    """A failing postcondition transitions the workflow to failed."""
    budget = default_budget()
    wf = RunbookGuardWorkflow(
        intake=IntakeAgent(),
        evidence=EvidenceAgent([]),
        planner=PlannerAgent(),
        verifier=VerifierAgent(),
        executor=ExecutorAgent([_FailingWriteAdapter()]),
        postcheck=PostcheckAgent(),
        policy_engine=PolicyEngine(budget),
        approval_policy=ApprovalPolicy(budget.approval_risk_threshold, True),
        store=InMemoryWorkflowStore(),
        audit_store=FileAuditStore(tmp_path / "audits"),
    )
    request = RunbookRequest(
        request_id="req-post-fail",
        title="Failing postcondition test",
        objective="Force a postcondition failure",
        requested_write_capabilities=["github.pull_request.create"],
        dry_run=True,
        postconditions=[
            PostconditionSpec(
                id="no-failed", description="no failed messages", verifier="synthetic"
            )
        ],
    )
    state, bundle = wf.execute_request(request, approved=True, approver="tester")
    assert state.status == WorkflowStatus.failed
    assert bundle is not None
    assert any(r.status == CheckStatus.failed for r in state.postcondition_results)


# ---------------------------------------------------------------------------
# Verifier agent tests
# ---------------------------------------------------------------------------


def test_verifier_warns_on_write_without_approval_flag() -> None:
    """VerifierAgent warns when a write action is missing requires_approval."""
    request = RunbookRequest(
        request_id="req-verify",
        title="Verify test",
        objective="Test verifier warnings",
        requested_write_capabilities=["github.pull_request.create"],
    )
    findings = VerifierAgent().verify(request, _write_plan("plan-no-approval", False))
    assert any("requires_approval" in f for f in findings)


def test_verifier_warns_on_dangerous_capability() -> None:
    """VerifierAgent warns when a known-dangerous capability is used."""
    plan = ChangePlan(
        plan_id="plan-dangerous",
        summary="dangerous",
        risk_level=RiskLevel.critical,
        required_capabilities=["shell.exec.raw"],
        actions=[
            PlanAction(
                action_id="action-d-1",
                title="Shell exec",
                description="desc",
                capability="shell.exec.raw",
                mode=CapabilityMode.write,
                tool="shell.exec.raw",
                requires_approval=True,
            )
        ],
        approval_required=True,
    )
    request = RunbookRequest(
        request_id="req-dangerous",
        title="Dangerous op",
        objective="Run dangerous capability",
        requested_write_capabilities=["shell.exec.raw"],
    )
    findings = VerifierAgent().verify(request, plan)
    assert any("dangerous" in f.lower() for f in findings)


def test_verifier_warns_on_empty_plan() -> None:
    """VerifierAgent warns when the plan has no actions."""
    plan = ChangePlan(plan_id="plan-empty", summary="empty", risk_level=RiskLevel.low, actions=[])
    request = RunbookRequest(request_id="req-empty", title="Empty plan", objective="Empty")
    assert any("no actions" in f for f in VerifierAgent().verify(request, plan))


# LangGraph seam tests


def test_build_node_registry_indexes_by_name() -> None:
    """build_node_registry creates a name-to-node mapping."""

    class DummyNode(AbstractGraphNode):
        @property
        def node_name(self) -> str:
            return "dummy"

        def __call__(self, state: GraphNodeInput) -> GraphNodeOutput:
            return GraphNodeOutput(state)

    node = DummyNode()
    registry = build_node_registry([node])
    assert registry["dummy"] is node


def test_build_node_registry_raises_on_duplicate() -> None:
    """build_node_registry raises ValueError for duplicate node names."""

    class DupeNode(AbstractGraphNode):
        @property
        def node_name(self) -> str:
            return "dupe"

        def __call__(self, state: GraphNodeInput) -> GraphNodeOutput:
            return GraphNodeOutput()

    with pytest.raises(ValueError, match="Duplicate node name"):
        build_node_registry([DupeNode(), DupeNode()])


def test_extract_state_key_and_edge_condition() -> None:
    """extract_state_key works with dicts/objects; edge condition routes."""
    assert extract_state_key({"workflow_id": "wf-123"}, "workflow_id") == "wf-123"
    assert extract_state_key({"x": 1}, "missing", default="fb") == "fb"

    class ConcreteEdge(AbstractEdgeCondition):
        def __call__(self, state: GraphNodeInput) -> str:
            return "next_node"

    assert ConcreteEdge()(GraphNodeInput()) == "next_node"
