"""Audit bundle contracts."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from runbook_guard.core.enums import WorkflowStatus
from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.plan import ChangePlan
from runbook_guard.schemas.postconditions import PostconditionResult
from runbook_guard.schemas.receipt import ApprovalReceipt, ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.utils.clock import utc_now


class AuditBundle(BaseModel):
    """End-to-end audit artifact for a workflow run.

    Every field that is populated during execution is preserved here so
    that the bundle can be replayed, diffed, or indexed without access to
    the live workflow store.

    Fields:
        audit_id: Unique identifier for this audit record.
        workflow_id: Identifier of the originating workflow.
        status: Terminal status of the workflow at bundle creation.
        request: Original operator request.
        evidence: Evidence items collected during planning.
        plan: Change plan produced by the planner.
        approval: Approval receipt (approved, rejected, or not_required).
        execution_receipts: Per-action execution outcomes.
        postcondition_results: Verification results run after execution.
        summary: Human-readable outcome summary.
        correlation_id: Optional trace or span id for external observability.
        metadata: Extensible key-value context for downstream consumers.
        created_at: UTC timestamp when the bundle was assembled.
        completed_at: UTC timestamp when the workflow reached a terminal
            state.  ``None`` if the bundle was written mid-flight.
        audit_path: Filesystem path where the bundle was persisted.
        content_hash: SHA-256 digest of the bundle content, excluding the
            hash and signature fields themselves.  Empty when not computed.
        signature: HMAC-SHA256 signature of the bundle.  Empty when the
            ``RUNBOOK_GUARD_SIGNING_KEY`` environment variable is not set.
        previous_audit_hash: Content hash (or chain hash) of the preceding
            audit bundle in a sequence.  Empty for the first bundle.
        chain_hash: SHA-256(previous_audit_hash + content_hash).  Provides
            a tamper-evident link to the preceding bundle.  Empty when not
            computed.
    """

    audit_id: str
    workflow_id: str
    status: WorkflowStatus
    request: RunbookRequest
    evidence: list[EvidenceItem] = Field(default_factory=list)
    plan: ChangePlan
    approval: ApprovalReceipt
    execution_receipts: list[ExecutionReceipt] = Field(default_factory=list)
    postcondition_results: list[PostconditionResult] = Field(default_factory=list)
    summary: str
    correlation_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None
    audit_path: Path | None = None
    content_hash: str = ""       # SHA-256 of bundle content (excludes hash/sig fields)
    signature: str = ""          # HMAC-SHA256 signature; empty when signing not configured
    previous_audit_hash: str = ""  # Chain link: hash of the preceding audit bundle
    chain_hash: str = ""         # SHA-256(previous_audit_hash + content_hash)
