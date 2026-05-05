"""Unit tests for storage layer.

Covers:
- InMemoryWorkflowStore CRUD: save, get, list, delete, list_by_status
- FileAuditStore write/read round-trip, list_bundles, validation errors
- Protocol compliance for both store types
- Error cases: missing workflow, missing bundle, invalid bundle
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from runbook_guard.core.enums import (
    ApprovalStatus,
    CapabilityMode,
    CheckStatus,
    RiskLevel,
    WorkflowStatus,
)
from runbook_guard.core.errors import WorkflowNotFoundError
from runbook_guard.core.state import WorkflowState
from runbook_guard.schemas.audit import AuditBundle
from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.postconditions import PostconditionResult
from runbook_guard.schemas.receipt import ApprovalReceipt, ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.storage.audit_store import FileAuditStore
from runbook_guard.storage.base import AuditStore, WorkflowStore
from runbook_guard.storage.memory import InMemoryWorkflowStore

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _request(request_id: str = "req-test") -> RunbookRequest:
    return RunbookRequest(
        request_id=request_id,
        title="Test request",
        objective="Exercise storage layer",
        requested_read_capabilities=["github.read"],
    )


def _approval(status: ApprovalStatus = ApprovalStatus.not_required) -> ApprovalReceipt:
    return ApprovalReceipt(status=status)


def _plan(plan_id: str = "plan-test") -> ChangePlan:
    return ChangePlan(
        plan_id=plan_id,
        summary="minimal test plan",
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


def _workflow_state(
    workflow_id: str = "workflow-test",
    status: WorkflowStatus = WorkflowStatus.planned,
) -> WorkflowState:
    return WorkflowState(
        workflow_id=workflow_id,
        request=_request(),
        status=status,
        approval=_approval(),
        plan=_plan(),
    )


def _audit_bundle(workflow_id: str = "workflow-test") -> AuditBundle:
    return AuditBundle(
        audit_id=f"audit-{workflow_id}",
        workflow_id=workflow_id,
        status=WorkflowStatus.verified,
        request=_request(),
        plan=_plan(),
        approval=_approval(),
        summary=f"Workflow {workflow_id} completed.",
        evidence=[
            EvidenceItem(
                kind="request-summary",
                source="intake.synthetic",
                summary="Test evidence",
                detail="Detail text",
                tags=["test"],
            )
        ],
        execution_receipts=[
            ExecutionReceipt(
                receipt_id="receipt-test-1",
                action_id="action-test-1",
                tool="read.synthetic",
                mode=CapabilityMode.read,
                status="already_collected",
                dry_run=True,
                message="Read evidence was collected.",
            )
        ],
        postcondition_results=[
            PostconditionResult(
                postcondition_id="check-1",
                description="Audit bundle generated.",
                status=CheckStatus.passed,
                verifier="receipt",
                detail="Bundle present.",
            )
        ],
    )


# ---------------------------------------------------------------------------
# InMemoryWorkflowStore - basic CRUD
# ---------------------------------------------------------------------------


class TestInMemoryWorkflowStoreSave:
    def test_save_returns_same_state(self) -> None:
        store = InMemoryWorkflowStore()
        state = _workflow_state("wf-save-1")
        result = store.save(state)
        assert result is state

    def test_save_and_get_round_trips(self) -> None:
        store = InMemoryWorkflowStore()
        state = _workflow_state("wf-roundtrip")
        store.save(state)
        assert store.get("wf-roundtrip").workflow_id == "wf-roundtrip"

    def test_save_overwrites_existing(self) -> None:
        store = InMemoryWorkflowStore()
        state_v1 = _workflow_state("wf-overwrite", WorkflowStatus.planned)
        state_v2 = state_v1.model_copy(update={"status": WorkflowStatus.verified})
        store.save(state_v1)
        store.save(state_v2)
        assert store.get("wf-overwrite").status == WorkflowStatus.verified


class TestInMemoryWorkflowStoreGet:
    def test_get_raises_on_missing_id(self) -> None:
        store = InMemoryWorkflowStore()
        with pytest.raises(WorkflowNotFoundError):
            store.get("does-not-exist")

    def test_get_error_contains_workflow_id(self) -> None:
        store = InMemoryWorkflowStore()
        with pytest.raises(WorkflowNotFoundError, match="missing-wf"):
            store.get("missing-wf")


class TestInMemoryWorkflowStoreList:
    def test_list_empty_store(self) -> None:
        assert InMemoryWorkflowStore().list_workflows() == []

    def test_list_returns_all_saved(self) -> None:
        store = InMemoryWorkflowStore()
        store.save(_workflow_state("wf-list-a"))
        store.save(_workflow_state("wf-list-b"))
        ids = {s.workflow_id for s in store.list_workflows()}
        assert ids == {"wf-list-a", "wf-list-b"}

    def test_list_is_a_snapshot_not_a_view(self) -> None:
        store = InMemoryWorkflowStore()
        store.save(_workflow_state("wf-snap"))
        snapshot = store.list_workflows()
        store.save(_workflow_state("wf-snap-2"))
        assert len(snapshot) == 1


class TestInMemoryWorkflowStoreDelete:
    def test_delete_removes_workflow(self) -> None:
        store = InMemoryWorkflowStore()
        store.save(_workflow_state("wf-del"))
        store.delete("wf-del")
        with pytest.raises(WorkflowNotFoundError):
            store.get("wf-del")

    def test_delete_missing_raises(self) -> None:
        store = InMemoryWorkflowStore()
        with pytest.raises(WorkflowNotFoundError):
            store.delete("ghost")

    def test_delete_does_not_affect_siblings(self) -> None:
        store = InMemoryWorkflowStore()
        store.save(_workflow_state("wf-keep"))
        store.save(_workflow_state("wf-gone"))
        store.delete("wf-gone")
        assert store.get("wf-keep").workflow_id == "wf-keep"


class TestInMemoryWorkflowStoreListByStatus:
    def test_list_by_status_filters_correctly(self) -> None:
        store = InMemoryWorkflowStore()
        store.save(_workflow_state("wf-planned", WorkflowStatus.planned))
        store.save(_workflow_state("wf-verified", WorkflowStatus.verified))
        store.save(_workflow_state("wf-planned-2", WorkflowStatus.planned))
        planned = store.list_by_status(WorkflowStatus.planned)
        assert len(planned) == 2
        assert all(s.status == WorkflowStatus.planned for s in planned)

    def test_list_by_status_empty_when_none_match(self) -> None:
        store = InMemoryWorkflowStore()
        store.save(_workflow_state("wf-pending", WorkflowStatus.pending))
        assert store.list_by_status(WorkflowStatus.failed) == []

    def test_list_by_status_empty_store(self) -> None:
        assert InMemoryWorkflowStore().list_by_status(WorkflowStatus.verified) == []


# ---------------------------------------------------------------------------
# Protocol compliance
# ---------------------------------------------------------------------------


class TestWorkflowStoreProtocol:
    def test_in_memory_store_satisfies_protocol(self) -> None:
        store = InMemoryWorkflowStore()
        assert isinstance(store, WorkflowStore)


class TestAuditStoreProtocol:
    def test_file_audit_store_satisfies_protocol(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path / "audits")
        assert isinstance(store, AuditStore)


# ---------------------------------------------------------------------------
# FileAuditStore - write / read round-trip
# ---------------------------------------------------------------------------


class TestFileAuditStoreWrite:
    def test_write_creates_json_file(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-write-1")
        path = store.write(bundle)
        assert path.exists()
        assert path.suffix == ".json"

    def test_write_uses_workflow_id_as_stem(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        path = store.write(_audit_bundle("wf-stem-check"))
        assert path.stem == "wf-stem-check"

    def test_write_produces_valid_json(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        store.write(_audit_bundle("wf-json-valid"))
        raw = (tmp_path / "wf-json-valid.json").read_text(encoding="utf-8")
        parsed = json.loads(raw)
        assert parsed["workflow_id"] == "wf-json-valid"

    def test_write_creates_base_dir_if_absent(self, tmp_path: Path) -> None:
        nested = tmp_path / "a" / "b" / "c"
        store = FileAuditStore(nested)
        store.write(_audit_bundle("wf-nested"))
        assert (nested / "wf-nested.json").exists()

    def test_write_raises_on_missing_audit_id(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-bad")
        bad = bundle.model_copy(update={"audit_id": ""})
        with pytest.raises(ValueError, match="audit_id"):
            store.write(bad)

    def test_write_raises_on_missing_workflow_id(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-bad2")
        bad = bundle.model_copy(update={"workflow_id": ""})
        with pytest.raises(ValueError, match="workflow_id"):
            store.write(bad)


class TestFileAuditStoreRead:
    def test_read_round_trips_bundle(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        original = _audit_bundle("wf-roundtrip")
        store.write(original)
        loaded = store.read("wf-roundtrip")
        assert loaded.workflow_id == "wf-roundtrip"
        assert loaded.audit_id == original.audit_id

    def test_read_preserves_summary(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-summary")
        store.write(bundle)
        loaded = store.read("wf-summary")
        assert loaded.summary == bundle.summary

    def test_read_preserves_new_schema_fields(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-new-fields")
        bundle = bundle.model_copy(
            update={
                "correlation_id": "trace-abc-123",
                "metadata": {"team": "platform"},
            }
        )
        store.write(bundle)
        loaded = store.read("wf-new-fields")
        assert loaded.correlation_id == "trace-abc-123"
        assert loaded.metadata["team"] == "platform"

    def test_read_raises_file_not_found_for_missing_id(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        with pytest.raises(FileNotFoundError):
            store.read("does-not-exist")

    def test_read_error_message_includes_workflow_id(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        with pytest.raises(FileNotFoundError, match="ghost-wf"):
            store.read("ghost-wf")


class TestFileAuditStoreListBundles:
    def test_list_bundles_empty_dir(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        assert store.list_bundles() == []

    def test_list_bundles_after_writes(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        store.write(_audit_bundle("wf-alpha"))
        store.write(_audit_bundle("wf-beta"))
        result = store.list_bundles()
        assert result == ["wf-alpha", "wf-beta"]

    def test_list_bundles_is_sorted(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        for wid in ["wf-z", "wf-a", "wf-m"]:
            store.write(_audit_bundle(wid))
        assert store.list_bundles() == ["wf-a", "wf-m", "wf-z"]

    def test_list_bundles_ignores_non_json_files(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        store.write(_audit_bundle("wf-keep"))
        (tmp_path / "README.txt").write_text("ignore me", encoding="utf-8")
        result = store.list_bundles()
        assert result == ["wf-keep"]


# ---------------------------------------------------------------------------
# AuditBundle schema - new fields
# ---------------------------------------------------------------------------


class TestAuditBundleNewFields:
    def test_correlation_id_defaults_to_none(self) -> None:
        bundle = _audit_bundle("wf-corr")
        assert bundle.correlation_id is None

    def test_correlation_id_roundtrips(self) -> None:
        bundle = _audit_bundle("wf-corr2")
        bundle = bundle.model_copy(update={"correlation_id": "span-xyz"})
        data = bundle.model_dump(mode="json")
        reloaded = AuditBundle.model_validate(data)
        assert reloaded.correlation_id == "span-xyz"

    def test_metadata_defaults_to_empty_dict(self) -> None:
        bundle = _audit_bundle("wf-meta")
        assert bundle.metadata == {}

    def test_metadata_roundtrips(self) -> None:
        bundle = _audit_bundle("wf-meta2")
        bundle = bundle.model_copy(update={"metadata": {"env": "prod", "region": "us-east-1"}})
        data = bundle.model_dump(mode="json")
        reloaded = AuditBundle.model_validate(data)
        assert reloaded.metadata["env"] == "prod"

    def test_completed_at_defaults_to_none(self) -> None:
        bundle = _audit_bundle("wf-completed")
        assert bundle.completed_at is None

    def test_completed_at_roundtrips(self, tmp_path: Path) -> None:
        from runbook_guard.utils.clock import utc_now

        ts = utc_now()
        bundle = _audit_bundle("wf-completed2")
        bundle = bundle.model_copy(update={"completed_at": ts})
        store = FileAuditStore(tmp_path)
        store.write(bundle)
        loaded = store.read("wf-completed2")
        assert loaded.completed_at is not None
        assert loaded.completed_at.isoformat() == ts.isoformat()
