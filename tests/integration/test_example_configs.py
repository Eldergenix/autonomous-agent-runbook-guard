"""Example fixture and audit bundle schema validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from runbook_guard.schemas.request import RunbookRequest

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"
FIXTURES = ROOT / "tests" / "fixtures"

EXAMPLE_NAMES = ["incident_to_pr", "flaky_ci_fix", "db_migration_review"]

REQUIRED_AUDIT_FIELDS = {
    "audit_id",
    "workflow_id",
    "status",
    "request",
    "evidence",
    "plan",
    "approval",
    "execution_receipts",
    "postcondition_results",
    "summary",
    "correlation_id",
    "metadata",
    "created_at",
    "completed_at",
}

REQUIRED_PLAN_FIELDS = {
    "plan_id",
    "summary",
    "risk_level",
    "required_capabilities",
    "actions",
    "approval_required",
    "postconditions",
    "rollback_strategy",
}


# ---------------------------------------------------------------------------
# Request validation
# ---------------------------------------------------------------------------


def test_example_requests_are_valid() -> None:
    """All example request.json files must parse as RunbookRequest."""
    for name in EXAMPLE_NAMES:
        path = EXAMPLES / name / "request.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        model = RunbookRequest.model_validate(payload)
        assert model.request_id, f"{name}: request_id must not be empty"


def test_fixture_valid_request_parses() -> None:
    """tests/fixtures/valid_request.json must parse as RunbookRequest."""
    payload = json.loads((FIXTURES / "valid_request.json").read_text(encoding="utf-8"))
    model = RunbookRequest.model_validate(payload)
    assert model.title
    assert model.objective


def test_fixture_invalid_request_rejected() -> None:
    """tests/fixtures/invalid_request.json must fail RunbookRequest validation."""
    payload = json.loads((FIXTURES / "invalid_request.json").read_text(encoding="utf-8"))
    with pytest.raises(ValidationError):
        RunbookRequest.model_validate(payload)


def test_fixture_high_risk_request_parses() -> None:
    """tests/fixtures/high_risk_request.json must parse and carry high risk level."""
    payload = json.loads((FIXTURES / "high_risk_request.json").read_text(encoding="utf-8"))
    model = RunbookRequest.model_validate(payload)
    assert model.risk_level == "high"
    assert model.requested_write_capabilities


# ---------------------------------------------------------------------------
# Audit bundle field presence
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", EXAMPLE_NAMES)
def test_audit_bundle_has_required_fields(name: str) -> None:
    """expected_audit_bundle.json must contain all required top-level fields."""
    path = EXAMPLES / name / "expected_audit_bundle.json"
    bundle = json.loads(path.read_text(encoding="utf-8"))
    missing = REQUIRED_AUDIT_FIELDS - bundle.keys()
    assert not missing, f"{name}: audit bundle missing fields: {missing}"


@pytest.mark.parametrize("name", EXAMPLE_NAMES)
def test_audit_bundle_plan_has_required_fields(name: str) -> None:
    """The plan sub-object inside each audit bundle must have required keys."""
    path = EXAMPLES / name / "expected_audit_bundle.json"
    bundle = json.loads(path.read_text(encoding="utf-8"))
    plan = bundle.get("plan", {})
    missing = REQUIRED_PLAN_FIELDS - plan.keys()
    assert not missing, f"{name}: audit bundle plan missing fields: {missing}"


@pytest.mark.parametrize("name", EXAMPLE_NAMES)
def test_audit_bundle_status_is_verified(name: str) -> None:
    """Each expected audit bundle must end in 'verified' status."""
    path = EXAMPLES / name / "expected_audit_bundle.json"
    bundle = json.loads(path.read_text(encoding="utf-8"))
    assert bundle["status"] == "verified", f"{name}: expected status 'verified'"


@pytest.mark.parametrize("name", EXAMPLE_NAMES)
def test_audit_bundle_request_matches_example(name: str) -> None:
    """The embedded request inside the audit bundle must match request.json."""
    req_payload = json.loads((EXAMPLES / name / "request.json").read_text(encoding="utf-8"))
    bundle = json.loads(
        (EXAMPLES / name / "expected_audit_bundle.json").read_text(encoding="utf-8")
    )
    embedded = bundle.get("request", {})
    assert embedded.get("request_id") == req_payload["request_id"], (
        f"{name}: embedded request_id mismatch"
    )
    assert embedded.get("title") == req_payload["title"], f"{name}: embedded title mismatch"
