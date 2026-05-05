"""Unit tests for SQLiteWorkflowStore.

Covers:
- save/get round-trip
- missing workflow raises WorkflowNotFoundError
- list_workflows returns all saved states
- delete removes a workflow
- list_by_status filters correctly
- save overwrites an existing record
- persistence across separate store instances
- thread-safety: concurrent writes
- thread-safety: concurrent reads and writes
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from runbook_guard.core.enums import ApprovalStatus, CapabilityMode, RiskLevel, WorkflowStatus
from runbook_guard.core.errors import WorkflowNotFoundError
from runbook_guard.core.state import WorkflowState
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.receipt import ApprovalReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.storage.base import WorkflowStore
from runbook_guard.storage.sqlite_store import SQLiteWorkflowStore

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def _request(request_id: str = "req-sqlite") -> RunbookRequest:
    return RunbookRequest(
        request_id=request_id,
        title="SQLite store test",
        objective="Exercise SQLiteWorkflowStore",
        requested_read_capabilities=["github.read"],
    )


def _approval(status: ApprovalStatus = ApprovalStatus.not_required) -> ApprovalReceipt:
    return ApprovalReceipt(status=status)


def _plan(plan_id: str = "plan-sqlite") -> ChangePlan:
    return ChangePlan(
        plan_id=plan_id,
        summary="minimal sqlite plan",
        risk_level=RiskLevel.low,
        actions=[
            PlanAction(
                action_id=f"{plan_id}-action-1",
                title="Read action",
                description="Read-only step",
                capability="github.read",
                mode=CapabilityMode.read,
                tool="github.read",
            )
        ],
    )


def _state(
    workflow_id: str = "wf-sqlite",
    status: WorkflowStatus = WorkflowStatus.planned,
    request_id: str = "req-sqlite",
) -> WorkflowState:
    return WorkflowState(
        workflow_id=workflow_id,
        request=_request(request_id),
        status=status,
        approval=_approval(),
        plan=_plan(),
    )


# ---------------------------------------------------------------------------
# Basic CRUD
# ---------------------------------------------------------------------------


def test_save_and_get_roundtrip(tmp_path: Path) -> None:
    """save then get returns an equal WorkflowState."""
    store = SQLiteWorkflowStore(tmp_path / "test.db")
    original = _state("wf-roundtrip")
    store.save(original)
    loaded = store.get("wf-roundtrip")
    assert loaded.workflow_id == original.workflow_id
    assert loaded.status == original.status
    assert loaded.request.request_id == original.request.request_id


def test_get_missing_raises_key_error(tmp_path: Path) -> None:
    """get on an absent workflow_id raises WorkflowNotFoundError."""
    store = SQLiteWorkflowStore(tmp_path / "test.db")
    with pytest.raises(WorkflowNotFoundError, match="ghost-wf"):
        store.get("ghost-wf")


def test_list_workflows_returns_all(tmp_path: Path) -> None:
    """list_workflows returns every saved state."""
    store = SQLiteWorkflowStore(tmp_path / "test.db")
    for i in range(3):
        store.save(_state(f"wf-list-{i}", request_id=f"req-list-{i}"))
    result = store.list_workflows()
    assert len(result) == 3
    ids = {s.workflow_id for s in result}
    assert ids == {"wf-list-0", "wf-list-1", "wf-list-2"}


def test_delete_removes_workflow(tmp_path: Path) -> None:
    """delete removes the record; subsequent get raises WorkflowNotFoundError."""
    store = SQLiteWorkflowStore(tmp_path / "test.db")
    store.save(_state("wf-del"))
    store.delete("wf-del")
    with pytest.raises(WorkflowNotFoundError):
        store.get("wf-del")


def test_list_by_status_filters(tmp_path: Path) -> None:
    """list_by_status returns only workflows with the matching status."""
    store = SQLiteWorkflowStore(tmp_path / "test.db")
    store.save(_state("wf-planned-a", WorkflowStatus.planned, "req-a"))
    store.save(_state("wf-planned-b", WorkflowStatus.planned, "req-b"))
    store.save(_state("wf-verified", WorkflowStatus.verified, "req-c"))

    planned = store.list_by_status(WorkflowStatus.planned)
    assert len(planned) == 2
    assert all(s.status == WorkflowStatus.planned for s in planned)

    verified = store.list_by_status(WorkflowStatus.verified)
    assert len(verified) == 1
    assert verified[0].workflow_id == "wf-verified"


def test_save_overwrites_existing(tmp_path: Path) -> None:
    """Saving the same workflow_id twice keeps the latest state."""
    store = SQLiteWorkflowStore(tmp_path / "test.db")
    v1 = _state("wf-overwrite", WorkflowStatus.planned)
    v2 = v1.model_copy(update={"status": WorkflowStatus.verified})
    store.save(v1)
    store.save(v2)
    loaded = store.get("wf-overwrite")
    assert loaded.status == WorkflowStatus.verified


def test_delete_missing_raises(tmp_path: Path) -> None:
    """delete on a missing workflow_id raises WorkflowNotFoundError."""
    store = SQLiteWorkflowStore(tmp_path / "test.db")
    with pytest.raises(WorkflowNotFoundError):
        store.delete("no-such-wf")


def test_list_by_status_empty_when_none_match(tmp_path: Path) -> None:
    """list_by_status returns [] when no workflows match."""
    store = SQLiteWorkflowStore(tmp_path / "test.db")
    store.save(_state("wf-pending", WorkflowStatus.pending))
    assert store.list_by_status(WorkflowStatus.failed) == []


# ---------------------------------------------------------------------------
# Persistence across instances
# ---------------------------------------------------------------------------


def test_persistence_across_instances(tmp_path: Path) -> None:
    """Data written by one SQLiteWorkflowStore is visible to a second instance."""
    db_path = tmp_path / "persist.db"
    store_a = SQLiteWorkflowStore(db_path)
    store_a.save(_state("wf-persist"))

    store_b = SQLiteWorkflowStore(db_path)
    loaded = store_b.get("wf-persist")
    assert loaded.workflow_id == "wf-persist"


# ---------------------------------------------------------------------------
# Thread-safety
# ---------------------------------------------------------------------------


def test_thread_safety_concurrent_writes(tmp_path: Path) -> None:
    """10 concurrent writes all persist without data corruption."""
    store = SQLiteWorkflowStore(tmp_path / "threads.db")
    errors: list[Exception] = []

    def _write(index: int) -> None:
        try:
            store.save(_state(f"wf-thread-{index}", request_id=f"req-thread-{index}"))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_write, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == [], f"Thread errors: {errors}"
    result = store.list_workflows()
    assert len(result) == 10


def test_concurrent_read_write(tmp_path: Path) -> None:
    """Simultaneous reads and writes do not cause errors or data loss."""
    store = SQLiteWorkflowStore(tmp_path / "rw.db")
    store.save(_state("wf-rw-seed", WorkflowStatus.planned, "req-rw-seed"))

    errors: list[Exception] = []

    def _write(index: int) -> None:
        try:
            store.save(
                _state(f"wf-rw-write-{index}", request_id=f"req-rw-write-{index}")
            )
        except Exception as exc:
            errors.append(exc)

    def _read() -> None:
        try:
            store.list_workflows()
        except Exception as exc:
            errors.append(exc)

    threads: list[threading.Thread] = []
    for i in range(5):
        threads.append(threading.Thread(target=_write, args=(i,)))
        threads.append(threading.Thread(target=_read))

    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == [], f"Concurrent read/write errors: {errors}"
    # seed + 5 writes
    assert len(store.list_workflows()) == 6


# ---------------------------------------------------------------------------
# Protocol compliance
# ---------------------------------------------------------------------------


def test_satisfies_workflow_store_protocol(tmp_path: Path) -> None:
    """SQLiteWorkflowStore satisfies the WorkflowStore protocol."""
    store = SQLiteWorkflowStore(tmp_path / "proto.db")
    assert isinstance(store, WorkflowStore)
