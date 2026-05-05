"""Base adapter classes."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, field
from typing import Any

from runbook_guard.core.enums import CapabilityMode
from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.plan import PlanAction
from runbook_guard.schemas.receipt import ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.utils.ids import make_child_id


@dataclass
class RetryConfig:
    """Retry and timeout settings for adapter calls."""

    max_retries: int = 3
    timeout: float = 30.0
    backoff_factor: float = 1.5


@dataclass
class HealthStatus:
    """Result of an adapter health check."""

    adapter: str
    healthy: bool
    message: str
    details: dict[str, Any] = field(default_factory=dict)


class BaseReadToolAdapter:
    """Base class for read-only evidence adapters."""

    name = "base.read"
    supported_capabilities: tuple[str, ...] = ()
    mode = CapabilityMode.read

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        retry_config: RetryConfig | None = None,
    ) -> None:
        """Initialise adapter with optional config and retry settings."""
        self.config: dict[str, Any] = config or {}
        self.retry_config: RetryConfig = retry_config or RetryConfig()
        self._validate_config()

    def _validate_config(self) -> None:
        """Validate required configuration fields; subclasses override."""

    def supports(self, capability: str) -> bool:
        """Return whether this adapter supports the capability."""
        return capability in self.supported_capabilities

    @abstractmethod
    def collect_evidence(self, request: RunbookRequest, capability: str) -> list[EvidenceItem]:
        """Collect normalised evidence items for the given capability.

        Implementations must be side-effect-free (read-only) and must never
        make network calls in test environments.
        """

    def collect(self, request: RunbookRequest, capability: str) -> list[EvidenceItem]:
        """Collect normalised evidence; delegates to collect_evidence."""
        return self.collect_evidence(request, capability)

    def health_check(self) -> HealthStatus:
        """Return adapter health status without hitting remote systems."""
        return HealthStatus(
            adapter=self.name,
            healthy=True,
            message="Adapter is configured and ready (synthetic mode).",
            details={
                "mode": "synthetic",
                "capabilities": list(self.supported_capabilities),
            },
        )


class BaseWriteToolAdapter:
    """Base class for write-capable adapters.

    Subclasses MUST override ``execute`` and SHOULD override
    ``pre_execute_check``, ``blast_radius``, and ``rollback_hint``
    with values specific to the target system.

    Dry-run support is mandatory.  Every code path through ``execute``
    must return an ``ExecutionReceipt`` — never raise without a receipt.
    Receipts are included in audit bundles and drive approval decisions.
    """

    name = "base.write"
    supported_capabilities: tuple[str, ...] = ()
    mode = CapabilityMode.write

    def supports(self, capability: str) -> bool:
        """Return whether this adapter supports the capability."""
        return capability in self.supported_capabilities

    def pre_execute_check(self, action: PlanAction, request: RunbookRequest) -> list[str]:
        """Validate required fields before execution.

        Returns a list of human-readable validation error strings.
        An empty list means the action is safe to proceed.
        Subclasses should call ``super()`` and extend the returned list.
        """
        errors: list[str] = []
        if not action.action_id:
            errors.append("action_id is required")
        if not action.capability:
            errors.append("capability is required")
        if not request.request_id:
            errors.append("request_id is required")
        return errors

    def blast_radius(self, action: PlanAction, request: RunbookRequest) -> str:
        """Return a human-readable estimate of mutation scope.

        Included in receipts and audit bundles so operators can assess
        impact before approving an action.  Subclasses must override
        with a concrete description of affected resources.
        """
        return (
            f"Unspecified write scope for capability '{action.capability}' "
            f"on request '{request.request_id}'"
        )

    def rollback_hint(self, action: PlanAction, request: RunbookRequest) -> str:
        """Return a human-readable description of how to undo this action.

        Best-effort hint for operators; does not constitute automated
        rollback capability.  Subclasses should provide specific steps.
        """
        return (
            f"Manual review and revert required for capability "
            f"'{action.capability}' on request '{request.request_id}'"
        )

    def execute(
        self, action: PlanAction, request: RunbookRequest, dry_run: bool
    ) -> ExecutionReceipt:
        """Execute an action and return a normalised receipt."""
        return ExecutionReceipt(
            receipt_id=make_child_id("receipt", action.action_id, self.name),
            action_id=action.action_id,
            tool=self.name,
            mode=self.mode,
            status="dry_run_completed" if dry_run else "completed",
            dry_run=dry_run,
            message=(
                f"Placeholder execution for {action.capability} on request {request.request_id}"
            ),
            metadata={
                "blast_radius": self.blast_radius(action, request),
                "rollback_hint": self.rollback_hint(action, request),
            },
        )
