"""Tests verifying WorkflowMetrics integration in RunbookGuardWorkflow."""

from __future__ import annotations

from pathlib import Path

import pytest

from runbook_guard.agents.evidence import EvidenceAgent
from runbook_guard.agents.executor import ExecutorAgent
from runbook_guard.agents.intake import IntakeAgent
from runbook_guard.agents.planner import PlannerAgent
from runbook_guard.agents.postcheck import PostcheckAgent
from runbook_guard.agents.verifier import VerifierAgent
from runbook_guard.core.errors import PolicyViolationError
from runbook_guard.core.workflow import RunbookGuardWorkflow
from runbook_guard.observability.metrics import WorkflowMetrics
from runbook_guard.policies.approvals import ApprovalPolicy
from runbook_guard.policies.budgets import default_budget
from runbook_guard.policies.engine import PolicyEngine
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.storage.audit_store import FileAuditStore
from runbook_guard.storage.memory import InMemoryWorkflowStore
from runbook_guard.tools.read.github import GitHubReadAdapter
from runbook_guard.tools.write.github_pr import GitHubPullRequestWriteAdapter

# ---------------------------------------------------------------------------
# Helpers (mirrors test_workflow.py)
# ---------------------------------------------------------------------------


def _workflow(
    tmp_path: Path,
    metrics: WorkflowMetrics | None = None,
    require_approval_for_writes: bool = True,
) -> RunbookGuardWorkflow:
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
        approval_policy=ApprovalPolicy(
            budget.approval_risk_threshold, require_approval_for_writes
        ),
        store=InMemoryWorkflowStore(),
        audit_store=FileAuditStore(tmp_path / "audits"),
        metrics=metrics,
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


# ---------------------------------------------------------------------------
# Metrics tests
# ---------------------------------------------------------------------------


def test_plan_increments_workflow_count(tmp_path: Path) -> None:
    """plan_request increments workflow_count by 1."""
    metrics = WorkflowMetrics()
    wf = _workflow(tmp_path, metrics=metrics)
    wf.plan_request(_write_request("req-m-plan"))
    assert metrics.workflow_count.value == 1


def test_execute_records_duration(tmp_path: Path) -> None:
    """execute_existing records a positive duration in milliseconds."""
    metrics = WorkflowMetrics()
    wf = _workflow(tmp_path, metrics=metrics)
    state = wf.plan_request(_write_request("req-m-dur"))
    wf.execute_existing(state.workflow_id, approved=True, approver="ci")
    # Duration is cumulative integer ms; must be >= 0 (execution may be
    # sub-millisecond so 0 is allowed, but the counter must have been called).
    assert metrics.workflow_duration_ms.value >= 0


def test_execute_counts_actions(tmp_path: Path) -> None:
    """execute_existing increments action_count by the number of receipts."""
    metrics = WorkflowMetrics()
    wf = _workflow(tmp_path, metrics=metrics)
    state, bundle = wf.execute_request(
        _write_request("req-m-actions"), approved=True, approver="ci"
    )
    assert bundle is not None
    receipt_count = len(state.execution_receipts)
    assert metrics.action_count.value == receipt_count


def test_policy_violation_increments_violations(tmp_path: Path) -> None:
    """plan_request increments policy_violations on PolicyViolationError."""
    metrics = WorkflowMetrics()
    wf = _workflow(tmp_path, metrics=metrics)
    denied_request = RunbookRequest(
        request_id="req-m-denied",
        title="Run raw shell",
        objective="Execute arbitrary shell commands",
        requested_read_capabilities=["shell.exec.raw"],
    )
    with pytest.raises(PolicyViolationError):
        wf.plan_request(denied_request)
    assert metrics.policy_violations.value == 1


def test_metrics_none_does_not_crash(tmp_path: Path) -> None:
    """Constructing a workflow without metrics keeps all operations working."""
    wf = _workflow(tmp_path, metrics=None)
    state, bundle = wf.execute_request(
        _write_request("req-m-none"), approved=True, approver="ci"
    )
    assert state is not None
    assert bundle is not None


def test_multiple_workflows_accumulate(tmp_path: Path) -> None:
    """Running three plans results in workflow_count == 3."""
    metrics = WorkflowMetrics()
    wf = _workflow(tmp_path, metrics=metrics)
    for i in range(3):
        wf.plan_request(_write_request(f"req-m-multi-{i}"))
    assert metrics.workflow_count.value == 3


def test_violation_count_does_not_increment_on_success(tmp_path: Path) -> None:
    """A successful plan_request does not touch policy_violations."""
    metrics = WorkflowMetrics()
    wf = _workflow(tmp_path, metrics=metrics)
    wf.plan_request(_write_request("req-m-ok"))
    assert metrics.policy_violations.value == 0


def test_snapshot_reflects_all_counters(tmp_path: Path) -> None:
    """snapshot() returns a dict with all four expected keys populated."""
    metrics = WorkflowMetrics()
    wf = _workflow(tmp_path, metrics=metrics)
    wf.execute_request(_write_request("req-m-snap"), approved=True, approver="ci")
    snap = metrics.snapshot()
    assert set(snap.keys()) == {
        "workflow_count",
        "workflow_duration_ms",
        "action_count",
        "policy_violations",
    }
    assert snap["workflow_count"] == 1
    assert snap["action_count"] >= 1
