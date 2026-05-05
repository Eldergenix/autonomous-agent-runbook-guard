"""Unit tests for ExecutorAgent sandbox routing."""

from __future__ import annotations

from runbook_guard.agents.executor import ExecutorAgent
from runbook_guard.core.enums import CapabilityMode, RiskLevel
from runbook_guard.sandbox.base import BaseSandboxRunner, SandboxResult
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.receipt import ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.tools.base import BaseWriteToolAdapter
from runbook_guard.utils.ids import make_child_id

# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------


class MockSandboxRunner(BaseSandboxRunner):
    """Deterministic sandbox runner for testing."""

    def __init__(self, result: SandboxResult) -> None:
        """Initialise with a fixed result to return."""
        super().__init__()
        self._result = result
        self.calls: list[dict[str, object]] = []

    def _execute(self, command: str) -> SandboxResult:
        """Record call arguments and return the configured result."""
        self.calls.append({"command": command})
        return self._result


class _StubWriteAdapter(BaseWriteToolAdapter):
    """Write adapter that accepts all capabilities and records invocations."""

    def __init__(self) -> None:
        """Initialise call log."""
        self.calls: list[tuple[PlanAction, RunbookRequest, bool]] = []

    def supports(self, capability: str) -> bool:
        """Accept any capability that does not start with 'sandbox.'."""
        return not capability.startswith("sandbox.")

    def execute(
        self, action: PlanAction, request: RunbookRequest, dry_run: bool
    ) -> ExecutionReceipt:
        """Record invocation and return a completed receipt."""
        self.calls.append((action, request, dry_run))
        return ExecutionReceipt(
            receipt_id=make_child_id("receipt", action.action_id, "stub"),
            action_id=action.action_id,
            tool=action.tool,
            mode=CapabilityMode.write,
            status="completed",
            dry_run=dry_run,
            message="stub adapter executed",
        )


def _make_request(request_id: str = "req-test") -> RunbookRequest:
    """Return a minimal RunbookRequest."""
    return RunbookRequest(
        request_id=request_id,
        title="Test request",
        objective="Exercise executor sandbox routing",
        dry_run=True,
    )


def _make_sandbox_action(
    action_id: str = "action-sbx-1",
    capability: str = "sandbox.run",
    description: str = "echo hello",
) -> PlanAction:
    """Return a PlanAction routed to the sandbox."""
    return PlanAction(
        action_id=action_id,
        title="Sandbox action",
        description=description,
        capability=capability,
        mode=CapabilityMode.write,
        tool=capability,
    )


def _make_adapter_action(
    action_id: str = "action-adp-1",
    capability: str = "github.pull_request.create",
) -> PlanAction:
    """Return a PlanAction routed to a write adapter."""
    return PlanAction(
        action_id=action_id,
        title="Adapter action",
        description="Create a pull request",
        capability=capability,
        mode=CapabilityMode.write,
        tool=capability,
    )


def _make_plan(actions: list[PlanAction], plan_id: str = "plan-test") -> ChangePlan:
    """Wrap actions in a minimal ChangePlan."""
    return ChangePlan(
        plan_id=plan_id,
        summary="test plan",
        risk_level=RiskLevel.low,
        actions=actions,
    )


def _ok_result() -> SandboxResult:
    """Return a SandboxResult representing success."""
    return SandboxResult(
        runner="sandbox.mock",
        status="ok",
        output="hello",
        exit_code=0,
        duration_ms=10,
    )


def _fail_result() -> SandboxResult:
    """Return a SandboxResult representing failure."""
    return SandboxResult(
        runner="sandbox.mock",
        status="error",
        output="command not found",
        exit_code=1,
        duration_ms=5,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_executor_without_sandbox_unchanged() -> None:
    """ExecutorAgent without sandbox param behaves exactly as before."""
    adapter = _StubWriteAdapter()
    executor = ExecutorAgent([adapter])
    request = _make_request("req-no-sbx")
    plan = _make_plan([_make_adapter_action()])

    receipts = executor.execute(plan, request, dry_run=True)

    assert len(receipts) == 1
    assert receipts[0].status == "completed"
    assert len(adapter.calls) == 1


def test_sandbox_action_routes_to_sandbox() -> None:
    """An action with a 'sandbox.' capability is routed to the sandbox runner."""
    mock = MockSandboxRunner(_ok_result())
    executor = ExecutorAgent([], sandbox=mock)
    request = _make_request()
    plan = _make_plan([_make_sandbox_action(description="echo hello")])

    receipts = executor.execute(plan, request, dry_run=False)

    assert len(receipts) == 1
    assert len(mock.calls) == 1
    assert mock.calls[0]["command"] == "echo hello"


def test_sandbox_dry_run_passes_dry_run_flag() -> None:
    """dry_run=True is propagated and the receipt carries dry_run=True."""
    mock = MockSandboxRunner(_ok_result())
    executor = ExecutorAgent([], sandbox=mock)
    request = _make_request()
    plan = _make_plan([_make_sandbox_action()])

    receipts = executor.execute(plan, request, dry_run=True)

    assert receipts[0].dry_run is True
    # sandbox.run is still called — dry_run semantics are in the runner itself
    assert len(mock.calls) == 1


def test_sandbox_success_returns_completed() -> None:
    """A sandbox result with exit_code=0 produces status='completed'."""
    mock = MockSandboxRunner(_ok_result())
    executor = ExecutorAgent([], sandbox=mock)
    request = _make_request()
    plan = _make_plan([_make_sandbox_action()])

    receipts = executor.execute(plan, request, dry_run=False)

    assert receipts[0].status == "completed"


def test_sandbox_dry_run_success_returns_dry_run_completed() -> None:
    """A sandbox result with exit_code=0 and dry_run=True produces 'dry_run_completed'."""
    mock = MockSandboxRunner(_ok_result())
    executor = ExecutorAgent([], sandbox=mock)
    request = _make_request()
    plan = _make_plan([_make_sandbox_action()])

    receipts = executor.execute(plan, request, dry_run=True)

    assert receipts[0].status == "dry_run_completed"


def test_sandbox_failure_returns_failed() -> None:
    """A sandbox result with exit_code=1 produces status='failed'."""
    mock = MockSandboxRunner(_fail_result())
    executor = ExecutorAgent([], sandbox=mock)
    request = _make_request()
    plan = _make_plan([_make_sandbox_action()])

    receipts = executor.execute(plan, request, dry_run=False)

    assert receipts[0].status == "failed"
    assert receipts[0].message  # some error message present


def test_sandbox_unavailable_returns_status() -> None:
    """sandbox=None + sandbox capability produces a sandbox_unavailable receipt."""
    executor = ExecutorAgent([])  # no sandbox
    request = _make_request()
    plan = _make_plan([_make_sandbox_action(capability="sandbox.run")])

    receipts = executor.execute(plan, request, dry_run=True)

    assert len(receipts) == 1
    assert receipts[0].status == "sandbox_unavailable"


def test_non_sandbox_action_uses_adapter() -> None:
    """A non-sandbox capability bypasses the sandbox and hits the write adapter."""
    mock = MockSandboxRunner(_ok_result())
    adapter = _StubWriteAdapter()
    executor = ExecutorAgent([adapter], sandbox=mock)
    request = _make_request()
    plan = _make_plan([_make_adapter_action()])

    receipts = executor.execute(plan, request, dry_run=False)

    assert receipts[0].status == "completed"
    assert len(mock.calls) == 0
    assert len(adapter.calls) == 1


def test_mixed_actions_route_correctly() -> None:
    """Mix of sandbox and adapter actions each route to the correct handler."""
    mock = MockSandboxRunner(_ok_result())
    adapter = _StubWriteAdapter()
    executor = ExecutorAgent([adapter], sandbox=mock)
    request = _make_request()

    actions = [
        _make_sandbox_action(action_id="sbx-1", description="echo from sandbox"),
        _make_adapter_action(action_id="adp-1"),
        _make_sandbox_action(action_id="sbx-2", capability="sandbox.check", description="ls /tmp"),
    ]
    plan = _make_plan(actions)

    receipts = executor.execute(plan, request, dry_run=False)

    assert len(receipts) == 3
    # sandbox actions
    assert receipts[0].status == "completed"
    assert receipts[2].status == "completed"
    # adapter action
    assert receipts[1].status == "completed"
    # call counts
    assert len(mock.calls) == 2
    assert len(adapter.calls) == 1
    # commands passed to sandbox
    assert mock.calls[0]["command"] == "echo from sandbox"
    assert mock.calls[1]["command"] == "ls /tmp"
