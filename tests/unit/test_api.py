"""API contract tests.

Covers: health, readiness, plan, execute, execute-inline, status endpoints;
error responses (400, 404, 409, 422); CORS headers; standardized error envelope.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from runbook_guard.api.deps import get_workflow
from runbook_guard.app import create_app
from runbook_guard.config import Settings
from runbook_guard.core.enums import ApprovalStatus, RiskLevel, WorkflowStatus
from runbook_guard.core.errors import (
    PolicyViolationError,
    WorkflowNotFoundError,
    WorkflowStateError,
)
from runbook_guard.core.state import WorkflowState
from runbook_guard.schemas.plan import ChangePlan
from runbook_guard.schemas.receipt import ApprovalReceipt
from runbook_guard.schemas.request import RunbookRequest

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _make_state(
    workflow_id: str = "workflow-req-test",
    wf_status: WorkflowStatus = WorkflowStatus.planned,
    approval_status: ApprovalStatus = ApprovalStatus.not_required,
) -> WorkflowState:
    """Build a minimal WorkflowState for use in mock returns.

    Args:
        workflow_id: Identifier to assign to the state.
        wf_status: The workflow lifecycle status.
        approval_status: The approval state.

    Returns:
        A WorkflowState with a valid plan and empty receipts.
    """
    request = RunbookRequest(
        request_id="req-test",
        title="Test",
        objective="Test objective",
        requested_read_capabilities=["github.read"],
        requested_write_capabilities=[],
        dry_run=True,
    )
    plan = ChangePlan(
        plan_id="plan-test",
        summary="test plan",
        risk_level=RiskLevel.low,
        required_capabilities=["github.read"],
        actions=[],
        approval_required=False,
    )
    approval = ApprovalReceipt(status=approval_status)
    return WorkflowState(
        workflow_id=workflow_id,
        request=request,
        status=wf_status,
        approval=approval,
        plan=plan,
    )


def _mock_wf() -> MagicMock:
    """Return a MagicMock that satisfies RunbookGuardWorkflow interface."""
    wf = MagicMock()
    wf.store = MagicMock()
    wf.store.list_workflows.return_value = []
    return wf


def _client_with_mock(mock: MagicMock, settings: Settings) -> TestClient:
    """Build a TestClient whose get_workflow dependency returns *mock*.

    Args:
        mock: Workflow mock to inject via dependency override.
        settings: Application settings to use.

    Returns:
        A configured TestClient.
    """
    app = create_app(settings)
    app.dependency_overrides[get_workflow] = lambda: mock
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    """Return minimal Settings backed by a temporary directory."""
    return Settings(audit_dir=tmp_path / "audits")


@pytest.fixture()
def real_client(settings: Settings) -> TestClient:
    """Return a TestClient backed by the real dependency graph (no network)."""
    app = create_app(settings)
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Health endpoints
# ---------------------------------------------------------------------------


class TestHealthEndpoint:
    """Tests for GET /health."""

    def test_returns_200(self, real_client: TestClient) -> None:
        """Health endpoint returns HTTP 200."""
        response = real_client.get("/health")
        assert response.status_code == 200

    def test_status_ok(self, real_client: TestClient) -> None:
        """Health response carries status='ok'."""
        body = real_client.get("/health").json()
        assert body["status"] == "ok"

    def test_version_present(self, real_client: TestClient) -> None:
        """Health response includes a non-empty version string."""
        body = real_client.get("/health").json()
        assert body["version"]

    def test_service_name_present(self, real_client: TestClient) -> None:
        """Health response includes service name from settings."""
        body = real_client.get("/health").json()
        assert body["service"] == "runbook-guard"


class TestReadinessEndpoint:
    """Tests for GET /readiness."""

    def test_ready_when_store_is_healthy(self, settings: Settings) -> None:
        """Readiness returns ready=True when store.list_workflows succeeds."""
        wf = _mock_wf()
        c = _client_with_mock(wf, settings)
        response = c.get("/readiness")
        assert response.status_code == 200
        assert response.json()["ready"] is True

    def test_not_ready_when_store_raises(self, settings: Settings) -> None:
        """Readiness returns ready=False with detail when store raises."""
        wf = _mock_wf()
        wf.store.list_workflows.side_effect = RuntimeError("store down")
        c = _client_with_mock(wf, settings)
        response = c.get("/readiness")
        assert response.status_code == 200
        body = response.json()
        assert body["ready"] is False
        assert "store down" in body["detail"]


# ---------------------------------------------------------------------------
# CORS headers
# ---------------------------------------------------------------------------


class TestCORSHeaders:
    """Tests for CORS middleware configuration."""

    def test_cors_origin_header_present(self, real_client: TestClient) -> None:
        """CORS allow-origin header is present on responses when Origin is sent."""
        response = real_client.get("/health", headers={"Origin": "http://example.com"})
        assert "access-control-allow-origin" in response.headers

    def test_cors_preflight_returns_200(self, real_client: TestClient) -> None:
        """OPTIONS preflight returns 200 with CORS headers set."""
        response = real_client.options(
            "/health",
            headers={
                "Origin": "http://example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert response.status_code == 200


# ---------------------------------------------------------------------------
# /v1/runbooks/plan
# ---------------------------------------------------------------------------


class TestPlanEndpoint:
    """Tests for POST /v1/runbooks/plan."""

    _VALID_PAYLOAD: ClassVar[dict[str, object]] = {
        "request_id": "req-plan-ok",
        "title": "Safe PR",
        "objective": "Stage a PR",
        "requested_read_capabilities": ["github.read"],
        "requested_write_capabilities": [],
        "dry_run": True,
    }

    def test_plan_success_returns_200(self, settings: Settings) -> None:
        """Plan endpoint returns 200 with workflow_id on valid input."""
        wf = _mock_wf()
        state = _make_state()
        wf.plan_request.return_value = state
        c = _client_with_mock(wf, settings)

        response = c.post("/v1/runbooks/plan", json=self._VALID_PAYLOAD)
        assert response.status_code == 200
        assert response.json()["workflow_id"] == state.workflow_id

    def test_plan_response_has_evidence_count(self, settings: Settings) -> None:
        """Plan response includes evidence_count field."""
        wf = _mock_wf()
        wf.plan_request.return_value = _make_state()
        c = _client_with_mock(wf, settings)
        body = c.post("/v1/runbooks/plan", json=self._VALID_PAYLOAD).json()
        assert "evidence_count" in body

    def test_plan_policy_violation_returns_400(self, settings: Settings) -> None:
        """Plan endpoint returns 400 when PolicyViolationError is raised."""
        wf = _mock_wf()
        wf.plan_request.side_effect = PolicyViolationError("budget exceeded")
        c = _client_with_mock(wf, settings)
        response = c.post("/v1/runbooks/plan", json=self._VALID_PAYLOAD)
        assert response.status_code == 400
        assert "detail" in response.json()

    def test_plan_validation_error_returns_422(self, settings: Settings) -> None:
        """Plan endpoint returns 422 when request schema is invalid."""
        wf = _mock_wf()
        c = _client_with_mock(wf, settings)
        response = c.post("/v1/runbooks/plan", json={"bad_field": "x"})
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# /v1/runbooks/{workflow_id}/status
# ---------------------------------------------------------------------------


class TestStatusEndpoint:
    """Tests for GET /v1/runbooks/{workflow_id}/status."""

    def test_status_returns_200_for_known_workflow(self, settings: Settings) -> None:
        """Status endpoint returns 200 and workflow details for known id."""
        wf = _mock_wf()
        state = _make_state(workflow_id="workflow-known")
        wf.store.get.return_value = state
        c = _client_with_mock(wf, settings)

        response = c.get("/v1/runbooks/workflow-known/status")
        assert response.status_code == 200
        body = response.json()
        assert body["workflow_id"] == "workflow-known"
        assert body["status"] == WorkflowStatus.planned

    def test_status_returns_404_for_unknown_workflow(self, settings: Settings) -> None:
        """Status endpoint returns 404 for an unknown workflow_id."""
        wf = _mock_wf()
        wf.store.get.side_effect = WorkflowNotFoundError("workflow-missing")
        c = _client_with_mock(wf, settings)

        response = c.get("/v1/runbooks/workflow-missing/status")
        assert response.status_code == 404

    def test_status_response_schema(self, settings: Settings) -> None:
        """Status response includes workflow_id, status, approval_status, messages."""
        wf = _mock_wf()
        state = _make_state(approval_status=ApprovalStatus.not_required)
        wf.store.get.return_value = state
        c = _client_with_mock(wf, settings)

        body = c.get(f"/v1/runbooks/{state.workflow_id}/status").json()
        for key in ("workflow_id", "status", "approval_status", "messages"):
            assert key in body


# ---------------------------------------------------------------------------
# /v1/runbooks/execute
# ---------------------------------------------------------------------------


class TestExecuteEndpoint:
    """Tests for POST /v1/runbooks/execute."""

    def test_execute_success_returns_200(self, settings: Settings) -> None:
        """Execute endpoint returns 200 with final workflow status."""
        wf = _mock_wf()
        state = _make_state(wf_status=WorkflowStatus.verified)
        bundle = MagicMock()
        bundle.audit_id = "audit-123"
        bundle.audit_path = Path("/tmp/audit-123.json")  # noqa: S108
        wf.execute_existing.return_value = (state, bundle)
        c = _client_with_mock(wf, settings)

        payload = {"workflow_id": state.workflow_id, "approved": True, "approver": "ops"}
        response = c.post("/v1/runbooks/execute", json=payload)
        assert response.status_code == 200
        assert response.json()["status"] == WorkflowStatus.verified

    def test_execute_not_found_returns_404(self, settings: Settings) -> None:
        """Execute endpoint returns 404 when workflow is not found."""
        wf = _mock_wf()
        wf.execute_existing.side_effect = WorkflowNotFoundError("workflow-gone")
        c = _client_with_mock(wf, settings)

        payload = {"workflow_id": "workflow-gone", "approved": False}
        response = c.post("/v1/runbooks/execute", json=payload)
        assert response.status_code == 404

    def test_execute_state_error_returns_409(self, settings: Settings) -> None:
        """Execute endpoint returns 409 when WorkflowStateError is raised."""
        wf = _mock_wf()
        wf.execute_existing.side_effect = WorkflowStateError("bad transition")
        c = _client_with_mock(wf, settings)

        payload = {"workflow_id": "workflow-bad-state", "approved": False}
        response = c.post("/v1/runbooks/execute", json=payload)
        assert response.status_code == 409

    def test_execute_blocked_pending_approval_returns_200(self, settings: Settings) -> None:
        """Execute blocked by approval returns 200 with approval_required status."""
        wf = _mock_wf()
        state = _make_state(
            wf_status=WorkflowStatus.approval_required,
            approval_status=ApprovalStatus.pending,
        )
        wf.execute_existing.return_value = (state, None)
        c = _client_with_mock(wf, settings)

        payload = {"workflow_id": state.workflow_id, "approved": False}
        response = c.post("/v1/runbooks/execute", json=payload)
        assert response.status_code == 200
        assert response.json()["approval_status"] == ApprovalStatus.pending

    def test_execute_missing_workflow_id_returns_422(self, settings: Settings) -> None:
        """Execute returns 422 when workflow_id is absent from the request."""
        wf = _mock_wf()
        c = _client_with_mock(wf, settings)
        response = c.post("/v1/runbooks/execute", json={"approved": True})
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# /v1/runbooks/execute-inline
# ---------------------------------------------------------------------------


class TestExecuteInlineEndpoint:
    """Tests for POST /v1/runbooks/execute-inline."""

    _VALID_PAYLOAD: ClassVar[dict[str, object]] = {
        "request": {
            "request_id": "request-api-inline",
            "title": "Plan and execute inline",
            "objective": "Stage a PR for review",
            "requested_read_capabilities": ["github.read"],
            "requested_write_capabilities": ["github.pull_request.create"],
            "dry_run": True,
        },
        "approved": True,
        "approver": "api-test",
    }

    def test_execute_inline_success(self, real_client: TestClient) -> None:
        """Execute-inline returns 200 with verified status for dry-run payload."""
        response = real_client.post("/v1/runbooks/execute-inline", json=self._VALID_PAYLOAD)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "verified"
        assert body["approval_status"] == "approved"

    def test_execute_inline_policy_violation_returns_400(self, settings: Settings) -> None:
        """Execute-inline returns 400 when PolicyViolationError is raised."""
        wf = _mock_wf()
        wf.execute_request.side_effect = PolicyViolationError("capability denied")
        c = _client_with_mock(wf, settings)
        response = c.post("/v1/runbooks/execute-inline", json=self._VALID_PAYLOAD)
        assert response.status_code == 400

    def test_execute_inline_missing_request_returns_422(self, settings: Settings) -> None:
        """Execute-inline returns 422 when the request field is absent."""
        wf = _mock_wf()
        c = _client_with_mock(wf, settings)
        response = c.post("/v1/runbooks/execute-inline", json={"approved": True})
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# Standardized error responses
# ---------------------------------------------------------------------------


class TestErrorResponses:
    """Tests for standardized error response shapes."""

    def test_404_response_has_detail(self, settings: Settings) -> None:
        """404 response from the status endpoint includes a detail field."""
        wf = _mock_wf()
        wf.store.get.side_effect = WorkflowNotFoundError("wf-env-test")
        c = _client_with_mock(wf, settings)
        body = c.get("/v1/runbooks/wf-env-test/status").json()
        assert "detail" in body

    def test_400_policy_violation_has_detail(self, settings: Settings) -> None:
        """400 from PolicyViolationError inline handler includes detail field."""
        wf = _mock_wf()
        wf.plan_request.side_effect = PolicyViolationError("denied")
        c = _client_with_mock(wf, settings)
        payload = {
            "request_id": "req-env-400",
            "title": "T",
            "objective": "O",
            "requested_read_capabilities": [],
            "requested_write_capabilities": [],
            "dry_run": True,
        }
        response = c.post("/v1/runbooks/plan", json=payload)
        assert response.status_code == 400
        assert "detail" in response.json()

    def test_409_state_error_envelope(self, settings: Settings) -> None:
        """409 from WorkflowStateError app handler uses ErrorResponse envelope."""
        wf = _mock_wf()
        wf.execute_existing.side_effect = WorkflowStateError("illegal transition")
        c = _client_with_mock(wf, settings)
        payload = {"workflow_id": "wf-state", "approved": False}
        body = c.post("/v1/runbooks/execute", json=payload).json()
        assert "error" in body
        assert "detail" in body
        assert "code" in body
        assert body["code"] == "workflow_state_error"
