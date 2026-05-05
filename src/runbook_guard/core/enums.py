"""Enumerations used across the application."""

from __future__ import annotations

from enum import StrEnum


class RiskLevel(StrEnum):
    """Risk classification for a request or plan."""

    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class CapabilityMode(StrEnum):
    """Capability direction."""

    read = "read"
    write = "write"


class WorkflowStatus(StrEnum):
    """Workflow lifecycle states.

    Allowed transitions::

        pending → planning → planned | approval_required
        planned | approval_required → executing → verified | failed
    """

    pending = "pending"
    planning = "planning"
    planned = "planned"
    approval_required = "approval_required"
    executing = "executing"
    verified = "verified"
    failed = "failed"


class ApprovalStatus(StrEnum):
    """Approval state."""

    not_required = "not_required"
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class CheckStatus(StrEnum):
    """Verification result state."""

    passed = "passed"
    failed = "failed"
    skipped = "skipped"
