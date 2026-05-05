"""Workflow state model."""

from __future__ import annotations

from pydantic import BaseModel, Field

from runbook_guard.core.enums import WorkflowStatus
from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.plan import ChangePlan
from runbook_guard.schemas.postconditions import PostconditionResult
from runbook_guard.schemas.receipt import ApprovalReceipt, ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest


class WorkflowState(BaseModel):
    """In-memory representation of a workflow run."""

    workflow_id: str
    request: RunbookRequest
    status: WorkflowStatus = WorkflowStatus.pending
    evidence: list[EvidenceItem] = Field(default_factory=list)
    plan: ChangePlan | None = None
    approval: ApprovalReceipt
    execution_receipts: list[ExecutionReceipt] = Field(default_factory=list)
    postcondition_results: list[PostconditionResult] = Field(default_factory=list)
    messages: list[str] = Field(default_factory=list)
