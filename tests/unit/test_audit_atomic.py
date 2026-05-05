"""Unit tests for atomic write behaviour in FileAuditStore.

Covers:
- Atomic write produces a valid JSON file at the target path
- No .tmp files remain after a successful write
- Persisted audit_id matches the source bundle
- Concurrent writes from 20 threads leave all files valid
- A write failure during Path.write_text cleans up temp files
- Existing public API (read, list_bundles) still functions correctly
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from runbook_guard.core.enums import (
    ApprovalStatus,
    CapabilityMode,
    CheckStatus,
    RiskLevel,
    WorkflowStatus,
)
from runbook_guard.schemas.audit import AuditBundle
from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.postconditions import PostconditionResult
from runbook_guard.schemas.receipt import ApprovalReceipt, ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.storage.audit_store import FileAuditStore

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _request(request_id: str = "req-atomic") -> RunbookRequest:
    return RunbookRequest(
        request_id=request_id,
        title="Atomic test request",
        objective="Verify atomic write semantics",
        requested_read_capabilities=["github.read"],
    )


def _approval() -> ApprovalReceipt:
    return ApprovalReceipt(status=ApprovalStatus.not_required)


def _plan(plan_id: str = "plan-atomic") -> ChangePlan:
    return ChangePlan(
        plan_id=plan_id,
        summary="minimal atomic test plan",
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


def _audit_bundle(workflow_id: str = "wf-atomic") -> AuditBundle:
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
                summary="Atomic test evidence",
                detail="Detail text",
                tags=["atomic"],
            )
        ],
        execution_receipts=[
            ExecutionReceipt(
                receipt_id="receipt-atomic-1",
                action_id="action-atomic-1",
                tool="read.synthetic",
                mode=CapabilityMode.read,
                status="already_collected",
                dry_run=True,
                message="Read evidence was collected.",
            )
        ],
        postcondition_results=[
            PostconditionResult(
                postcondition_id="check-atomic-1",
                description="Audit bundle generated.",
                status=CheckStatus.passed,
                verifier="receipt",
                detail="Bundle present.",
            )
        ],
    )


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _tmp_files(directory: Path) -> list[Path]:
    """Return all .tmp.* files in *directory*."""
    return list(directory.glob("*.tmp.*"))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestAtomicWriteCreatesValidFile:
    def test_atomic_write_creates_valid_file(self, tmp_path: Path) -> None:
        """write() must produce a well-formed JSON file at the expected path."""
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-valid")
        returned_path = store.write(bundle)

        assert returned_path.exists(), "write() must return an existing path"
        assert returned_path.suffix == ".json"
        raw = returned_path.read_text(encoding="utf-8")
        parsed = json.loads(raw)
        assert parsed["workflow_id"] == "wf-valid"
        assert parsed["audit_id"] == "audit-wf-valid"


class TestAtomicWriteNoTempFileLeft:
    def test_atomic_write_no_temp_file_left(self, tmp_path: Path) -> None:
        """No .tmp files must remain in the store directory after a write."""
        store = FileAuditStore(tmp_path)
        store.write(_audit_bundle("wf-notmp"))

        leftovers = _tmp_files(tmp_path)
        assert leftovers == [], f"Unexpected temp files: {leftovers}"


class TestAtomicWriteValidatesContent:
    def test_atomic_write_validates_content(self, tmp_path: Path) -> None:
        """The persisted file's audit_id must match the bundle that was written."""
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-content")
        store.write(bundle)

        target = tmp_path / "wf-content.json"
        persisted = json.loads(target.read_text(encoding="utf-8"))
        assert persisted["audit_id"] == bundle.audit_id


class TestConcurrentWritesNoCorruption:
    def test_concurrent_writes_no_corruption(self, tmp_path: Path) -> None:
        """Writing 20 distinct bundles concurrently must not corrupt any file."""
        n = 20
        store = FileAuditStore(tmp_path)
        bundles = [_audit_bundle(f"wf-concurrent-{i:03d}") for i in range(n)]
        errors: list[Exception] = []

        def _write(b: AuditBundle) -> None:
            try:
                store.write(b)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_write, args=(b,)) for b in bundles]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors, f"Thread errors: {errors}"

        for bundle in bundles:
            path = tmp_path / f"{bundle.workflow_id}.json"
            assert path.exists(), f"Missing file for {bundle.workflow_id}"
            raw = json.loads(path.read_text(encoding="utf-8"))
            assert raw["audit_id"] == bundle.audit_id, (
                f"audit_id mismatch for {bundle.workflow_id}"
            )

        leftovers = _tmp_files(tmp_path)
        assert leftovers == [], f"Temp files left after concurrent writes: {leftovers}"


class TestWriteFailureCleansTemp:
    def test_write_failure_cleans_temp(self, tmp_path: Path) -> None:
        """If write_text raises IOError the temp file must be removed."""
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-fail")

        original_write_text = Path.write_text

        def _failing_write_text(
            self: Path,
            data: str,
            encoding: str | None = None,
            errors: str | None = None,
            newline: str | None = None,
        ) -> int:
            # Only fail for temp files, not regular writes.
            if ".tmp." in self.name:
                raise OSError("Simulated disk failure")
            return original_write_text(
                self,
                data,
                encoding=encoding,
                errors=errors,
                newline=newline,
            )

        with (
            patch.object(Path, "write_text", _failing_write_text),
            pytest.raises(OSError, match="Simulated disk failure"),
        ):
            store.write(bundle)

        leftovers = _tmp_files(tmp_path)
        assert leftovers == [], f"Temp file not cleaned up: {leftovers}"


class TestExistingTestsStillPass:
    """Sanity-check that the public API still behaves as before."""

    def test_write_read_round_trip(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-sanity")
        store.write(bundle)
        loaded = store.read("wf-sanity")
        assert loaded.workflow_id == "wf-sanity"
        assert loaded.audit_id == bundle.audit_id
        assert loaded.summary == bundle.summary

    def test_list_bundles_returns_written_ids(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        for wid in ["wf-list-a", "wf-list-b", "wf-list-c"]:
            store.write(_audit_bundle(wid))
        result = store.list_bundles()
        assert result == ["wf-list-a", "wf-list-b", "wf-list-c"]

    def test_read_raises_for_missing_id(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        with pytest.raises(FileNotFoundError):
            store.read("does-not-exist")

    def test_write_raises_on_invalid_bundle(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        bundle = _audit_bundle("wf-bad")
        bad = bundle.model_copy(update={"audit_id": ""})
        with pytest.raises(ValueError, match="audit_id"):
            store.write(bad)

    def test_verify_returns_true_for_written_bundle(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        store.write(_audit_bundle("wf-verify"))
        assert store.verify("wf-verify") is True

    def test_verify_returns_false_for_missing_id(self, tmp_path: Path) -> None:
        store = FileAuditStore(tmp_path)
        assert store.verify("does-not-exist") is False
