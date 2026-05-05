"""CLI tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from runbook_guard.cli import OutputFormat, app

runner = CliRunner()

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

_VALID_PAYLOAD: dict[str, Any] = {
    "request_id": "request-cli-test",
    "title": "CLI request",
    "objective": "Stage a PR for review",
    "requested_read_capabilities": ["github.read"],
    "requested_write_capabilities": ["github.pull_request.create"],
    "dry_run": True,
}


def _write_request(path: Path, payload: dict[str, Any] | None = None) -> None:
    """Write a request JSON fixture to *path*."""
    path.write_text(json.dumps(payload or _VALID_PAYLOAD), encoding="utf-8")


# ---------------------------------------------------------------------------
# version
# ---------------------------------------------------------------------------


def test_version_command() -> None:
    """version command prints the package version."""
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert "runbook-guard" in result.stdout
    assert "0.1" in result.stdout


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def test_doctor_json_output() -> None:
    """doctor command returns valid JSON with app_name field."""
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["app_name"] == "runbook-guard"


def test_doctor_text_format() -> None:
    """doctor --output-format text emits key: value lines."""
    result = runner.invoke(app, ["doctor", "--output-format", "text"])
    assert result.exit_code == 0
    assert "app_name:" in result.stdout


def test_doctor_table_format() -> None:
    """doctor --output-format table emits key: value lines like text."""
    result = runner.invoke(app, ["doctor", "--output-format", "table"])
    assert result.exit_code == 0
    assert "app_name:" in result.stdout


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------


def test_validate_valid_file(tmp_path: Path) -> None:
    """validate exits 0 and reports valid=True for a well-formed request."""
    req = tmp_path / "request.json"
    _write_request(req)
    result = runner.invoke(app, ["validate", str(req)])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["valid"] is True
    assert data["request_id"] == "request-cli-test"


def test_validate_missing_file(tmp_path: Path) -> None:
    """validate exits 1 when the file does not exist."""
    result = runner.invoke(app, ["validate", str(tmp_path / "missing.json")])
    assert result.exit_code == 1
    assert "not found" in result.stderr or "not found" in result.output


def test_validate_invalid_json(tmp_path: Path) -> None:
    """validate exits 1 when the file contains malformed JSON."""
    bad = tmp_path / "bad.json"
    bad.write_text("{ this is not json }", encoding="utf-8")
    result = runner.invoke(app, ["validate", str(bad)])
    assert result.exit_code == 1


def test_validate_schema_violation(tmp_path: Path) -> None:
    """validate exits 1 when required fields are missing from the payload."""
    req = tmp_path / "request.json"
    req.write_text(json.dumps({"request_id": "r1"}), encoding="utf-8")
    result = runner.invoke(app, ["validate", str(req)])
    assert result.exit_code == 1


def test_validate_text_format(tmp_path: Path) -> None:
    """validate --output-format text emits key: value lines."""
    req = tmp_path / "request.json"
    _write_request(req)
    result = runner.invoke(app, ["validate", str(req), "--output-format", "text"])
    assert result.exit_code == 0
    assert "valid:" in result.stdout


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------


def test_plan_command(tmp_path: Path) -> None:
    """plan returns a workflow_id and plan block for a valid request."""
    request_path = tmp_path / "request.json"
    _write_request(request_path)
    result = runner.invoke(app, ["plan", str(request_path)])
    assert result.exit_code == 0
    assert "workflow-request-cli-test" in result.stdout


def test_plan_missing_file(tmp_path: Path) -> None:
    """plan exits 1 when the input file does not exist."""
    result = runner.invoke(app, ["plan", str(tmp_path / "gone.json")])
    assert result.exit_code == 1


def test_plan_text_format(tmp_path: Path) -> None:
    """plan --output-format text emits key: value lines."""
    req = tmp_path / "request.json"
    _write_request(req)
    result = runner.invoke(app, ["plan", str(req), "--output-format", "text"])
    assert result.exit_code == 0
    assert "workflow_id:" in result.stdout


# ---------------------------------------------------------------------------
# execute
# ---------------------------------------------------------------------------


def test_execute_no_args() -> None:
    """execute exits 1 when neither --input nor --workflow-id is supplied."""
    result = runner.invoke(app, ["execute"])
    assert result.exit_code == 1
    assert "Error" in result.output


def test_execute_from_file(tmp_path: Path) -> None:
    """execute --input runs the full workflow and returns receipts."""
    req = tmp_path / "request.json"
    _write_request(req)
    result = runner.invoke(app, ["execute", "--input", str(req)])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert "workflow_id" in data
    assert "status" in data


def test_execute_missing_workflow_id() -> None:
    """execute --workflow-id with an unknown id exits 1."""
    result = runner.invoke(app, ["execute", "--workflow-id", "nonexistent-wf"])
    assert result.exit_code == 1
    assert "Error" in result.output


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


def test_status_unknown_id() -> None:
    """status exits 1 for a workflow_id not in the store."""
    result = runner.invoke(app, ["status", "no-such-workflow"])
    assert result.exit_code == 1
    assert "Error" in result.output


def test_status_after_plan(tmp_path: Path) -> None:
    """status returns data after a workflow is planned."""
    req = tmp_path / "request.json"
    _write_request(req)
    plan_result = runner.invoke(app, ["plan", str(req)])
    assert plan_result.exit_code == 0
    wf_id = json.loads(plan_result.stdout)["workflow_id"]

    result = runner.invoke(app, ["status", wf_id])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["workflow_id"] == wf_id


def test_status_text_format(tmp_path: Path) -> None:
    """status --output-format text emits key: value lines."""
    req = tmp_path / "request.json"
    _write_request(req)
    plan_result = runner.invoke(app, ["plan", str(req)])
    wf_id = json.loads(plan_result.stdout)["workflow_id"]

    result = runner.invoke(app, ["status", wf_id, "--output-format", "text"])
    assert result.exit_code == 0
    assert "workflow_id:" in result.stdout


# ---------------------------------------------------------------------------
# audit-list
# ---------------------------------------------------------------------------


def test_audit_list_empty(tmp_path: Path) -> None:
    """audit-list returns an empty list when no bundles exist."""
    with patch("runbook_guard.dependencies.get_audit_store") as mock_store_fn:
        from runbook_guard.storage.audit_store import FileAuditStore

        store = FileAuditStore(tmp_path)
        mock_store_fn.return_value = store

        with patch("runbook_guard.cli.get_audit_store", return_value=store):
            result = runner.invoke(app, ["audit-list"])

    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["count"] == 0
    assert data["bundles"] == []


def test_audit_list_text_format(tmp_path: Path) -> None:
    """audit-list --output-format text emits count and entries."""
    from runbook_guard.storage.audit_store import FileAuditStore

    store = FileAuditStore(tmp_path)
    with patch("runbook_guard.cli.get_audit_store", return_value=store):
        result = runner.invoke(app, ["audit-list", "--output-format", "text"])

    assert result.exit_code == 0
    assert "count:" in result.stdout


def test_audit_list_with_bundles(tmp_path: Path) -> None:
    """audit-list returns present workflow IDs."""
    from runbook_guard.storage.audit_store import FileAuditStore

    store = FileAuditStore(tmp_path)
    # Write a dummy JSON file that looks like a bundle to the store directory
    (tmp_path / "workflow-abc.json").write_text("{}", encoding="utf-8")

    with patch("runbook_guard.cli.get_audit_store", return_value=store):
        result = runner.invoke(app, ["audit-list"])

    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert "workflow-abc" in data["bundles"]


# ---------------------------------------------------------------------------
# audit-show
# ---------------------------------------------------------------------------


def test_audit_show_not_found(tmp_path: Path) -> None:
    """audit-show exits 1 when no bundle exists for the given workflow ID."""
    from runbook_guard.storage.audit_store import FileAuditStore

    store = FileAuditStore(tmp_path)
    with patch("runbook_guard.cli.get_audit_store", return_value=store):
        result = runner.invoke(app, ["audit-show", "no-such-workflow"])

    assert result.exit_code == 1
    assert "Error" in result.output


def test_audit_show_after_execute(tmp_path: Path) -> None:
    """audit-show returns a bundle after a manual write."""
    from runbook_guard.schemas.audit import AuditBundle
    from runbook_guard.storage.audit_store import FileAuditStore

    audit_dir = tmp_path / "audits"
    store = FileAuditStore(audit_dir)

    from runbook_guard.core.enums import ApprovalStatus, RiskLevel, WorkflowStatus
    from runbook_guard.schemas.plan import ChangePlan
    from runbook_guard.schemas.receipt import ApprovalReceipt
    from runbook_guard.schemas.request import RunbookRequest

    # Write a synthetic audit bundle directly
    bundle = AuditBundle(
        audit_id="aud-test",
        workflow_id="wf-show-test",
        status=WorkflowStatus.verified,
        request=RunbookRequest(
            title="Test request",
            objective="test",
            target_systems=["svc"],
        ),
        plan=ChangePlan(
            plan_id="plan-test",
            summary="Test plan",
            risk_level=RiskLevel.low,
        ),
        approval=ApprovalReceipt(status=ApprovalStatus.not_required),
        summary="Test bundle",
    )
    store.write(bundle)

    with patch("runbook_guard.cli.get_audit_store", return_value=store):
        show_result = runner.invoke(app, ["audit-show", "wf-show-test"])

    assert show_result.exit_code == 0, show_result.output
    data = json.loads(show_result.stdout)
    assert data["workflow_id"] == "wf-show-test"


# ---------------------------------------------------------------------------
# serve
# ---------------------------------------------------------------------------


def test_serve_missing_uvicorn() -> None:
    """serve exits 1 with a helpful message when uvicorn is not installed."""
    with patch.dict("sys.modules", {"uvicorn": None}):
        result = runner.invoke(app, ["serve"])
    assert result.exit_code == 1
    assert "uvicorn" in result.output


def test_serve_invokes_uvicorn(tmp_path: Path) -> None:
    """serve calls uvicorn.run with the correct entrypoint and options."""
    mock_uvicorn = MagicMock()
    with patch.dict("sys.modules", {"uvicorn": mock_uvicorn}):
        result = runner.invoke(app, ["serve", "--host", "127.0.0.1", "--port", "9090"])

    assert result.exit_code == 0
    mock_uvicorn.run.assert_called_once()
    call_kwargs = mock_uvicorn.run.call_args
    assert call_kwargs[1]["host"] == "127.0.0.1"
    assert call_kwargs[1]["port"] == 9090


# ---------------------------------------------------------------------------
# output_format enum
# ---------------------------------------------------------------------------


def test_output_format_values() -> None:
    """OutputFormat enum contains json, text, and table variants."""
    assert OutputFormat.json == "json"
    assert OutputFormat.text == "text"
    assert OutputFormat.table == "table"
