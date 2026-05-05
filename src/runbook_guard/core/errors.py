"""Domain exceptions."""

from __future__ import annotations


class RunbookGuardError(Exception):
    """Base exception for the application."""


class PolicyViolationError(RunbookGuardError):
    """Raised when a request or plan violates policy."""


class WorkflowNotFoundError(RunbookGuardError):
    """Raised when a workflow cannot be found in the store."""


class WorkflowStateError(RunbookGuardError):
    """Raised when an illegal workflow state transition is attempted."""


class PlanningError(RunbookGuardError):
    """Raised when planning fails due to an unresolvable condition."""


class ApprovalRejectedError(RunbookGuardError):
    """Raised when an approval receipt carries a rejected status."""


class ExecutionError(RunbookGuardError):
    """Raised when execution cannot proceed due to a missing prerequisite."""
