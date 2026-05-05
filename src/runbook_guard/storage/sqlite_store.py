"""SQLite-backed durable workflow store."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from threading import Lock

from runbook_guard.core.enums import WorkflowStatus
from runbook_guard.core.errors import WorkflowNotFoundError
from runbook_guard.core.state import WorkflowState

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS workflows (
    workflow_id TEXT PRIMARY KEY,
    status      TEXT NOT NULL,
    data        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

_UPSERT_SQL = """
INSERT OR REPLACE INTO workflows (workflow_id, status, data, created_at, updated_at)
VALUES (
    :workflow_id,
    :status,
    :data,
    COALESCE(
        (SELECT created_at FROM workflows WHERE workflow_id = :workflow_id),
        CURRENT_TIMESTAMP
    ),
    CURRENT_TIMESTAMP
)
"""

_SELECT_DATA_SQL = "SELECT data FROM workflows WHERE workflow_id = ?"
_SELECT_ALL_SQL = "SELECT data FROM workflows ORDER BY created_at"
_DELETE_SQL = "DELETE FROM workflows WHERE workflow_id = ?"
_SELECT_BY_STATUS_SQL = (
    "SELECT data FROM workflows WHERE status = ? ORDER BY created_at"
)


class SQLiteWorkflowStore:
    """Thread-safe SQLite-backed workflow state store.

    Uses a single ``threading.Lock`` to serialize all writes so that
    compound read-modify-write sequences remain isolated.  Reads are also
    protected so that concurrent reads during a write do not observe
    partial state.

    Each connection is created per-call within a context manager so that
    the store is safe to share across threads without connection-level
    locks at the sqlite3 layer.

    Args:
        db_path: Filesystem path for the SQLite database file.  Defaults
            to ``runbook_guard.db`` in the current working directory.
            Pass ``:memory:`` only in tests that do **not** require
            persistence across instances.
    """

    def __init__(self, db_path: str | Path = "runbook_guard.db") -> None:
        self._db_path = str(db_path)
        self._lock = Lock()
        self._ensure_table()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        """Return a new SQLite connection with WAL journal mode enabled."""
        conn = sqlite3.connect(self._db_path)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _ensure_table(self) -> None:
        """Create the workflows table if it does not already exist."""
        with self._lock, self._connect() as conn:
            conn.execute(_CREATE_TABLE_SQL)

    @staticmethod
    def _deserialize(row: tuple[str, ...]) -> WorkflowState:
        """Deserialize a single *data* column value into a WorkflowState."""
        return WorkflowState.model_validate_json(row[0])

    # ------------------------------------------------------------------
    # WorkflowStore protocol
    # ------------------------------------------------------------------

    def save(self, state: WorkflowState) -> WorkflowState:
        """Persist *state* via INSERT OR REPLACE and return it unchanged."""
        payload = {
            "workflow_id": state.workflow_id,
            "status": str(state.status),
            "data": state.model_dump_json(),
        }
        with self._lock, self._connect() as conn:
            conn.execute(_UPSERT_SQL, payload)
        return state

    def get(self, workflow_id: str) -> WorkflowState:
        """Return the stored state for *workflow_id*.

        Raises:
            WorkflowNotFoundError: if *workflow_id* is absent.
        """
        with self._lock, self._connect() as conn:
            cursor = conn.execute(_SELECT_DATA_SQL, (workflow_id,))
            row = cursor.fetchone()
        if row is None:
            raise WorkflowNotFoundError(workflow_id)
        return self._deserialize(row)

    def list_workflows(self) -> list[WorkflowState]:
        """Return all stored workflow states ordered by insertion time."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(_SELECT_ALL_SQL).fetchall()
        return [self._deserialize(r) for r in rows]

    def delete(self, workflow_id: str) -> None:
        """Remove the workflow identified by *workflow_id*.

        Raises:
            WorkflowNotFoundError: if *workflow_id* is absent.
        """
        with self._lock, self._connect() as conn:
            cursor = conn.execute(_DELETE_SQL, (workflow_id,))
            if cursor.rowcount == 0:
                raise WorkflowNotFoundError(workflow_id)

    def list_by_status(self, status: WorkflowStatus) -> list[WorkflowState]:
        """Return all workflows whose ``status`` matches *status*."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                _SELECT_BY_STATUS_SQL, (str(status),)
            ).fetchall()
        return [self._deserialize(r) for r in rows]
