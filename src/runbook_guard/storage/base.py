"""Abstract store protocols for dependency injection."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from runbook_guard.core.enums import WorkflowStatus
from runbook_guard.core.state import WorkflowState
from runbook_guard.schemas.audit import AuditBundle


@runtime_checkable
class WorkflowStore(Protocol):
    """Read/write interface for workflow state persistence.

    Implementations must be thread-safe.  The only required key is
    ``workflow_id``; all other fields are opaque to the store.
    """

    def save(self, state: WorkflowState) -> WorkflowState:
        """Persist *state* and return it unchanged."""
        ...

    def get(self, workflow_id: str) -> WorkflowState:
        """Return the stored state for *workflow_id*.

        Raises:
            WorkflowNotFoundError: if the id is absent.
        """
        ...

    def list_workflows(self) -> list[WorkflowState]:
        """Return all stored workflow states in insertion order."""
        ...

    def delete(self, workflow_id: str) -> None:
        """Remove the workflow identified by *workflow_id*.

        Raises:
            WorkflowNotFoundError: if the id is absent.
        """
        ...

    def list_by_status(self, status: WorkflowStatus) -> list[WorkflowState]:
        """Return all workflows whose ``status`` matches *status*."""
        ...


@runtime_checkable
class AuditStore(Protocol):
    """Read/write interface for audit bundle persistence."""

    def write(self, bundle: AuditBundle) -> Path:
        """Persist *bundle* and return the storage path.

        Raises:
            ValueError: if required fields are missing.
        """
        ...

    def read(self, workflow_id: str) -> AuditBundle:
        """Reload and return the bundle for *workflow_id*.

        Raises:
            FileNotFoundError: if no bundle exists for the id.
        """
        ...

    def list_bundles(self) -> list[str]:
        """Return workflow ids for all stored bundles."""
        ...
