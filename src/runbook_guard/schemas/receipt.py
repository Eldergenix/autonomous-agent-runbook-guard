"""Receipt contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from runbook_guard.core.enums import ApprovalStatus, CapabilityMode
from runbook_guard.utils.clock import utc_now


class ExecutionReceipt(BaseModel):
    """Recorded outcome for a single executed or staged action."""

    receipt_id: str
    action_id: str
    tool: str
    mode: CapabilityMode
    status: str
    dry_run: bool
    message: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    content_hash: str = ""  # SHA-256 of receipt content; empty when not computed
    signature: str = ""     # HMAC-SHA256 signature; empty when signing not configured


class ApprovalReceipt(BaseModel):
    """Recorded approval decision."""

    status: ApprovalStatus
    approver: str | None = None
    rationale: str | None = None
    decided_at: datetime | None = None
