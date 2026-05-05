"""In-memory workflow store."""

from __future__ import annotations

from threading import Lock

from runbook_guard.core.enums import WorkflowStatus
from runbook_guard.core.errors import WorkflowNotFoundError
from runbook_guard.core.state import WorkflowState


class InMemoryWorkflowStore:
    """Thread-safe in-memory workflow state store.

    All public methods acquire a single reentrant-style lock so that
    compound read-modify-write sequences remain isolated within a single
    call.  The store makes no effort to persist across process restarts;
    see the migration notes in ``storage/CHANGELOG.md`` for future paths.
    """

    def __init__(self) -> None:
        self._items: dict[str, WorkflowState] = {}
        self._lock = Lock()

    def save(self, state: WorkflowState) -> WorkflowState:
        """Persist *state* and return it unchanged."""
        with self._lock:
            self._items[state.workflow_id] = state
        return state

    def get(self, workflow_id: str) -> WorkflowState:
        """Return a workflow state by id.

        Raises:
            WorkflowNotFoundError: if *workflow_id* is absent.
        """
        with self._lock:
            try:
                return self._items[workflow_id]
            except KeyError as exc:
                raise WorkflowNotFoundError(workflow_id) from exc

    def list_workflows(self) -> list[WorkflowState]:
        """Return all stored workflow states in insertion order."""
        with self._lock:
            return list(self._items.values())

    def delete(self, workflow_id: str) -> None:
        """Remove the workflow identified by *workflow_id*.

        Raises:
            WorkflowNotFoundError: if *workflow_id* is absent.
        """
        with self._lock:
            if workflow_id not in self._items:
                raise WorkflowNotFoundError(workflow_id)
            del self._items[workflow_id]

    def list_by_status(self, status: WorkflowStatus) -> list[WorkflowState]:
        """Return all workflows whose ``status`` matches *status*."""
        with self._lock:
            return [s for s in self._items.values() if s.status == status]
