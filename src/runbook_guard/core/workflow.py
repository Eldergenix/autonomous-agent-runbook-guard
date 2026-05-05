"""Main workflow orchestration facade."""

from __future__ import annotations

import time

from runbook_guard.agents.evidence import EvidenceAgent
from runbook_guard.agents.executor import ExecutorAgent
from runbook_guard.agents.intake import IntakeAgent
from runbook_guard.agents.planner import PlannerAgent
from runbook_guard.agents.postcheck import PostcheckAgent
from runbook_guard.agents.verifier import VerifierAgent
from runbook_guard.core.enums import ApprovalStatus, CheckStatus, WorkflowStatus
from runbook_guard.core.errors import (
    ApprovalRejectedError,
    ExecutionError,
    PolicyViolationError,
    WorkflowStateError,
)
from runbook_guard.core.state import WorkflowState
from runbook_guard.observability.metrics import WorkflowMetrics
from runbook_guard.policies.approvals import ApprovalPolicy
from runbook_guard.policies.engine import PolicyEngine
from runbook_guard.schemas.audit import AuditBundle
from runbook_guard.schemas.receipt import ApprovalReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.storage.audit_store import FileAuditStore
from runbook_guard.storage.memory import InMemoryWorkflowStore
from runbook_guard.utils.clock import utc_now
from runbook_guard.utils.ids import make_prefixed_id

# Valid predecessor states for the execute transition.
_EXECUTE_PREDECESSORS: frozenset[WorkflowStatus] = frozenset(
    {WorkflowStatus.planned, WorkflowStatus.approval_required}
)


def _assert_transition(
    current: WorkflowStatus,
    allowed: frozenset[WorkflowStatus],
    operation: str,
) -> None:
    """Raise WorkflowStateError if *current* is not an allowed predecessor.

    Args:
        current: The workflow's current status.
        allowed: The set of states from which *operation* is permitted.
        operation: Human-readable name of the attempted operation.
    """
    if current not in allowed:
        raise WorkflowStateError(
            f"Cannot perform '{operation}' from status '{current}'. "
            f"Allowed predecessor states: {sorted(s.value for s in allowed)}."
        )


class RunbookGuardWorkflow:
    """Coordinate planning, execution, verification, and auditing.

    Lifecycle::

        plan_request  -> WorkflowState (planned | approval_required)
        execute_existing -> WorkflowState, AuditBundle | None

    Dry-run semantics are preserved end-to-end: a request with
    ``dry_run=True`` will never produce real mutations regardless of
    approval or execution path.
    """

    def __init__(
        self,
        intake: IntakeAgent,
        evidence: EvidenceAgent,
        planner: PlannerAgent,
        verifier: VerifierAgent,
        executor: ExecutorAgent,
        postcheck: PostcheckAgent,
        policy_engine: PolicyEngine,
        approval_policy: ApprovalPolicy,
        store: InMemoryWorkflowStore,
        audit_store: FileAuditStore,
        metrics: WorkflowMetrics | None = None,
    ) -> None:
        """Inject all required collaborators.

        Args:
            metrics: Optional metrics container. When None all metric calls are
                skipped, preserving backward compatibility.
        """
        self.intake = intake
        self.evidence = evidence
        self.planner = planner
        self.verifier = verifier
        self.executor = executor
        self.postcheck = postcheck
        self.policy_engine = policy_engine
        self.approval_policy = approval_policy
        self.store = store
        self.audit_store = audit_store
        self.metrics = metrics

    def plan_request(self, request: RunbookRequest) -> WorkflowState:
        """Normalize, validate, plan, and persist a new workflow.

        Transitions: pending -> planning -> planned | approval_required.

        The returned state will have status ``planned`` when no approval
        is required, or ``approval_required`` when the policy demands it.

        Args:
            request: The incoming runbook request to plan.

        Returns:
            A persisted WorkflowState with a valid plan attached.

        Raises:
            PolicyViolationError: if the request or resulting plan
                violates the configured capability budget.
        """
        if self.metrics:
            self.metrics.increment_workflow()

        try:
            normalized = self.intake.classify(request)
            self.policy_engine.validate_request(normalized)

            # Persist a transient planning snapshot so the store always has
            # a record even if a later step raises.
            state = WorkflowState(
                workflow_id=make_prefixed_id("workflow", normalized.request_id),
                request=normalized,
                status=WorkflowStatus.planning,
                approval=ApprovalReceipt(status=ApprovalStatus.not_required),
            )
            self.store.save(state)

            evidence = self.evidence.collect(normalized)
            plan = self.planner.build(normalized, evidence)
            self.policy_engine.validate_plan(plan)
        except PolicyViolationError:
            if self.metrics:
                self.metrics.increment_violations()
            raise

        findings = self.verifier.verify(normalized, plan)
        approval = self.approval_policy.initial_receipt(plan)

        target_status = (
            WorkflowStatus.approval_required
            if approval.status == ApprovalStatus.pending
            else WorkflowStatus.planned
        )
        state = state.model_copy(
            update={
                "status": target_status,
                "evidence": evidence,
                "plan": plan,
                "approval": approval,
                "messages": findings,
            }
        )
        return self.store.save(state)

    def execute_existing(
        self,
        workflow_id: str,
        approved: bool = False,
        approver: str | None = None,
    ) -> tuple[WorkflowState, AuditBundle | None]:
        """Execute a previously planned workflow.

        Transitions: planned | approval_required -> executing -> verified | failed.

        When approval is pending and ``approved`` is False the workflow
        stays in ``approval_required`` and no execution occurs.

        Args:
            workflow_id: Identifier of the stored workflow to execute.
            approved: Whether an external approver has granted execution.
            approver: Identity of the approver (recorded in the receipt).

        Returns:
            A tuple of (final WorkflowState, AuditBundle | None).
            The bundle is None when execution is blocked pending approval.

        Raises:
            WorkflowStateError: if the workflow is not in a state that
                permits execution.
            ExecutionError: if no plan is present on the state.
            ApprovalRejectedError: if the approval receipt is rejected.
        """
        state = self.store.get(workflow_id)
        _assert_transition(state.status, _EXECUTE_PREDECESSORS, "execute")

        if state.plan is None:
            raise ExecutionError(f"Workflow {workflow_id!r} has no plan; cannot execute.")
        plan = state.plan

        if state.approval.status == ApprovalStatus.rejected:
            raise ApprovalRejectedError(
                f"Workflow {workflow_id!r} approval was rejected; execution blocked."
            )

        if state.approval.status == ApprovalStatus.pending and not approved:
            state = state.model_copy(
                update={
                    "status": WorkflowStatus.approval_required,
                    "messages": [*state.messages, "Execution blocked pending approval."],
                }
            )
            self.store.save(state)
            return state, None

        if state.approval.status == ApprovalStatus.pending and approved:
            updated_approval = ApprovalReceipt(
                status=ApprovalStatus.approved,
                approver=approver or "unknown",
                rationale="Approved through scaffold execution path.",
                decided_at=utc_now(),
            )
            state = state.model_copy(update={"approval": updated_approval})

        # Persist executing status before running actions.
        state = state.model_copy(update={"status": WorkflowStatus.executing})
        self.store.save(state)

        t0 = time.monotonic()
        receipts = self.executor.execute(
            plan,
            state.request,
            dry_run=state.request.dry_run,
        )
        if self.metrics:
            self.metrics.record_duration(int((time.monotonic() - t0) * 1000))
            self.metrics.increment_actions(len(receipts))
        postcondition_results = self.postcheck.verify(plan, receipts)

        passed = all(result.status == CheckStatus.passed for result in postcondition_results)
        final_status = WorkflowStatus.verified if passed else WorkflowStatus.failed

        state = state.model_copy(
            update={
                "execution_receipts": receipts,
                "postcondition_results": postcondition_results,
                "status": final_status,
                "messages": [
                    *state.messages,
                    f"Execution completed with status {final_status}.",
                ],
            }
        )

        bundle = AuditBundle(
            audit_id=make_prefixed_id("audit", workflow_id),
            workflow_id=workflow_id,
            status=state.status,
            request=state.request,
            evidence=state.evidence,
            plan=plan,
            approval=state.approval,
            execution_receipts=receipts,
            postcondition_results=postcondition_results,
            summary=(
                f"Workflow {workflow_id} finished with {len(receipts)} receipts "
                f"and {len(postcondition_results)} postcondition results."
            ),
        )
        audit_path = self.audit_store.write(bundle)
        bundle = bundle.model_copy(update={"audit_path": audit_path})

        self.store.save(state)
        return state, bundle

    def execute_request(
        self,
        request: RunbookRequest,
        approved: bool = False,
        approver: str | None = None,
    ) -> tuple[WorkflowState, AuditBundle | None]:
        """Plan and then immediately execute a request.

        Convenience wrapper that calls ``plan_request`` followed by
        ``execute_existing`` with the same approval parameters.

        Args:
            request: The incoming runbook request.
            approved: Whether the caller grants approval inline.
            approver: Identity of the approver.

        Returns:
            A tuple of (final WorkflowState, AuditBundle | None).
        """
        state = self.plan_request(request)
        return self.execute_existing(state.workflow_id, approved=approved, approver=approver)
