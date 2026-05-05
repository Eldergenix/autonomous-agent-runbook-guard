"""API request and response models."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from runbook_guard.core.enums import ApprovalStatus, WorkflowStatus
from runbook_guard.schemas.plan import ChangePlan
from runbook_guard.schemas.postconditions import PostconditionResult
from runbook_guard.schemas.receipt import ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest


class HealthResponse(BaseModel):
    """Service health payload."""

    status: str
    service: str
    version: str


class ReadinessResponse(BaseModel):
    """Readiness check payload."""

    ready: bool
    detail: str = ""


class ErrorResponse(BaseModel):
    """Standardized error envelope for all 4xx/5xx responses."""

    error: str
    detail: str
    code: str = ""


class PaginationMeta(BaseModel):
    """Pagination metadata for list endpoints."""

    total: int
    page: int = Field(ge=1, default=1)
    page_size: int = Field(ge=1, le=200, default=50)


class StatusResponse(BaseModel):
    """Workflow status endpoint response."""

    workflow_id: str
    status: WorkflowStatus
    approval_status: ApprovalStatus
    messages: list[str] = Field(default_factory=list)


class PlanResponse(BaseModel):
    """Plan endpoint response."""

    workflow_id: str
    status: WorkflowStatus
    approval_status: ApprovalStatus
    evidence_count: int
    plan: ChangePlan
    messages: list[str] = Field(default_factory=list)


class ExecuteRequest(BaseModel):
    """Execution endpoint request."""

    workflow_id: str
    approved: bool = False
    approver: str | None = None


class ExecuteFromInputRequest(BaseModel):
    """Inline request execution helper."""

    request: RunbookRequest
    approved: bool = False
    approver: str | None = None


class ExecuteResponse(BaseModel):
    """Execution endpoint response."""

    workflow_id: str
    status: WorkflowStatus
    approval_status: ApprovalStatus
    receipts: list[ExecutionReceipt] = Field(default_factory=list)
    postcondition_results: list[PostconditionResult] = Field(default_factory=list)
    audit_id: str | None = None
    audit_path: Path | None = None
    messages: list[str] = Field(default_factory=list)
