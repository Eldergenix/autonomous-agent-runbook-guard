"""Runbook routers."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from runbook_guard.api.deps import get_workflow
from runbook_guard.core.errors import PolicyViolationError, WorkflowNotFoundError
from runbook_guard.core.workflow import RunbookGuardWorkflow
from runbook_guard.schemas.api import (
    ExecuteFromInputRequest,
    ExecuteRequest,
    ExecuteResponse,
    PlanResponse,
    StatusResponse,
)
from runbook_guard.schemas.request import RunbookRequest

router = APIRouter(prefix="/v1/runbooks", tags=["runbooks"])

WorkflowDep = Annotated[RunbookGuardWorkflow, Depends(get_workflow)]


@router.post("/plan", response_model=PlanResponse)
def plan_runbook(
    request: RunbookRequest,
    workflow: WorkflowDep,
) -> PlanResponse:
    """Plan a runbook request.

    Normalizes, validates, and plans the request without executing any
    mutations. Returns the workflow id for use in a subsequent execute call.

    Args:
        request: Incoming runbook request payload.
        workflow: Injected workflow service.

    Returns:
        PlanResponse with the planned workflow state.

    Raises:
        HTTPException 400: If the request violates policy.
        HTTPException 500: If the planner produces no plan.
    """
    try:
        state = workflow.plan_request(request)
    except PolicyViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    if state.plan is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Planner did not produce a plan.",
        )
    return PlanResponse(
        workflow_id=state.workflow_id,
        status=state.status,
        approval_status=state.approval.status,
        evidence_count=len(state.evidence),
        plan=state.plan,
        messages=state.messages,
    )


@router.get("/{workflow_id}/status", response_model=StatusResponse)
def get_status(
    workflow_id: str,
    workflow: WorkflowDep,
) -> StatusResponse:
    """Return current status of a workflow.

    Args:
        workflow_id: Identifier of the stored workflow.
        workflow: Injected workflow service.

    Returns:
        StatusResponse with current workflow and approval status.

    Raises:
        HTTPException 404: If the workflow is not found.
    """
    try:
        state = workflow.store.get(workflow_id)
    except WorkflowNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return StatusResponse(
        workflow_id=state.workflow_id,
        status=state.status,
        approval_status=state.approval.status,
        messages=state.messages,
    )


@router.post("/execute", response_model=ExecuteResponse)
def execute_runbook(
    request: ExecuteRequest,
    workflow: WorkflowDep,
) -> ExecuteResponse:
    """Execute a previously planned workflow.

    Args:
        request: Execution request carrying the workflow id and approval.
        workflow: Injected workflow service.

    Returns:
        ExecuteResponse with the final workflow state and audit bundle info.

    Raises:
        HTTPException 404: If the workflow is not found.
    """
    try:
        state, bundle = workflow.execute_existing(
            request.workflow_id,
            approved=request.approved,
            approver=request.approver,
        )
    except WorkflowNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return ExecuteResponse(
        workflow_id=state.workflow_id,
        status=state.status,
        approval_status=state.approval.status,
        receipts=state.execution_receipts,
        postcondition_results=state.postcondition_results,
        audit_id=bundle.audit_id if bundle is not None else None,
        audit_path=bundle.audit_path if bundle is not None else None,
        messages=state.messages,
    )


@router.post("/execute-inline", response_model=ExecuteResponse)
def execute_inline(
    request: ExecuteFromInputRequest,
    workflow: WorkflowDep,
) -> ExecuteResponse:
    """Plan and execute a request in one round trip.

    Convenience endpoint that combines planning and execution. The full
    runbook request is provided inline. Dry-run semantics are preserved
    when ``request.request.dry_run`` is True.

    Args:
        request: Inline execution request with embedded RunbookRequest.
        workflow: Injected workflow service.

    Returns:
        ExecuteResponse with the final workflow state and audit bundle info.

    Raises:
        HTTPException 400: If the request violates policy.
    """
    try:
        state, bundle = workflow.execute_request(
            request.request,
            approved=request.approved,
            approver=request.approver,
        )
    except PolicyViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return ExecuteResponse(
        workflow_id=state.workflow_id,
        status=state.status,
        approval_status=state.approval.status,
        receipts=state.execution_receipts,
        postcondition_results=state.postcondition_results,
        audit_id=bundle.audit_id if bundle is not None else None,
        audit_path=bundle.audit_path if bundle is not None else None,
        messages=state.messages,
    )
