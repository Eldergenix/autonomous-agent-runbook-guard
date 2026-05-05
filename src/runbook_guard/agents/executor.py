"""Execution workflow node."""

from __future__ import annotations

from runbook_guard.core.enums import CapabilityMode
from runbook_guard.sandbox.base import BaseSandboxRunner, SandboxResult
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.receipt import ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.tools.base import BaseWriteToolAdapter
from runbook_guard.utils.ids import make_child_id

# Type alias so callers can reference the protocol name used in the task spec.
SandboxRunner = BaseSandboxRunner


class ExecutorAgent:
    """Execute plan actions via registered write adapters or a sandbox runner."""

    def __init__(
        self,
        write_adapters: list[BaseWriteToolAdapter],
        sandbox: BaseSandboxRunner | None = None,
    ) -> None:
        """Initialise with adapters and an optional sandbox runner.

        Args:
            write_adapters: Ordered list of write adapters; first match wins.
            sandbox: Optional sandbox runner for capabilities prefixed with
                     ``sandbox.``.  When ``None``, sandbox capabilities return
                     ``sandbox_unavailable`` receipts.
        """
        self.adapters = write_adapters
        self.sandbox = sandbox

    # ------------------------------------------------------------------
    # Sandbox execution
    # ------------------------------------------------------------------

    def execute_sandboxed(
        self, action: PlanAction, request: RunbookRequest, dry_run: bool
    ) -> ExecutionReceipt:
        """Route *action* through the configured sandbox runner.

        Args:
            action: The plan action to execute in the sandbox.
            request: Originating runbook request (used for metadata only).
            dry_run: When ``True`` the sandbox must not make real mutations.

        Returns:
            ``ExecutionReceipt`` reflecting the sandbox outcome.
        """
        if self.sandbox is None:
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "sandbox-unavailable"),
                action_id=action.action_id,
                tool="sandbox.unavailable",
                mode=CapabilityMode.write,
                status="sandbox_unavailable",
                dry_run=dry_run,
                message="No sandbox runner is configured for this executor.",
            )

        command = action.description.strip()
        result: SandboxResult = self.sandbox.run(command=command)

        if dry_run:
            status = "dry_run_completed" if result.exit_code in (0, None) else "failed"
        else:
            status = "completed" if result.exit_code == 0 else "failed"

        message = result.output or ""
        if status == "failed":
            message = (
                (result.output or "").strip()
                or "Sandbox command exited with a non-zero code."
            )

        return ExecutionReceipt(
            receipt_id=make_child_id("receipt", action.action_id, "sandbox"),
            action_id=action.action_id,
            tool=action.capability,
            mode=CapabilityMode.write,
            status=status,
            dry_run=dry_run,
            message=message,
            metadata={
                "sandbox_id": result.sandbox_id,
                "exit_code": result.exit_code,
                "duration_ms": result.duration_ms,
            },
        )

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    def execute(
        self, plan: ChangePlan, request: RunbookRequest, dry_run: bool
    ) -> list[ExecutionReceipt]:
        """Execute a plan and return receipts.

        Read-mode actions are passed through as ``already_collected``.
        Actions whose capability starts with ``sandbox.`` are routed to
        :meth:`execute_sandboxed`.  All other write actions are dispatched to
        the first matching write adapter.

        Args:
            plan: The change plan containing ordered actions.
            request: Originating runbook request.
            dry_run: Propagated to every adapter and sandbox invocation.

        Returns:
            List of ``ExecutionReceipt`` objects, one per action.
        """
        receipts: list[ExecutionReceipt] = []
        for action in plan.actions:
            if action.mode == CapabilityMode.read:
                receipts.append(
                    ExecutionReceipt(
                        receipt_id=make_child_id("receipt", action.action_id, "read"),
                        action_id=action.action_id,
                        tool="read.synthetic",
                        mode=CapabilityMode.read,
                        status="already_collected",
                        dry_run=True,
                        message="Read evidence was collected during planning.",
                    )
                )
                continue

            if action.capability.startswith("sandbox."):
                receipts.append(self.execute_sandboxed(action, request, dry_run))
                continue

            for adapter in self.adapters:
                if adapter.supports(action.capability):
                    receipts.append(adapter.execute(action, request, dry_run))
                    break
            else:
                receipts.append(
                    ExecutionReceipt(
                        receipt_id=make_child_id("receipt", action.action_id, "missing"),
                        action_id=action.action_id,
                        tool="write.synthetic",
                        mode=CapabilityMode.write,
                        status="not_implemented",
                        dry_run=dry_run,
                        message=f"No adapter registered for {action.capability}.",
                    )
                )
        return receipts
