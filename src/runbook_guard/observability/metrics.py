"""Workflow metrics: stdlib-compatible counters with optional OTel meter.

All counters and gauges are backed by plain Python integers so the module
works without any extra dependencies.  When OpenTelemetry is installed and a
meter provider has been configured, each metric also records to an OTel
instrument.
"""

from __future__ import annotations

import contextlib
import threading
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# OTel optional import
# ---------------------------------------------------------------------------

try:
    from opentelemetry import metrics as _otel_metrics

    _OTEL_AVAILABLE = True
except ImportError:
    _OTEL_AVAILABLE = False


# ---------------------------------------------------------------------------
# Internal counter primitive
# ---------------------------------------------------------------------------


@dataclass
class _Counter:
    """Thread-safe integer counter."""

    _value: int = field(default=0, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def increment(self, amount: int = 1) -> None:
        """Add *amount* to the counter (thread-safe)."""
        with self._lock:
            self._value += amount

    @property
    def value(self) -> int:
        """Return current counter value."""
        with self._lock:
            return self._value

    def reset(self) -> None:
        """Reset counter to zero (useful in tests)."""
        with self._lock:
            self._value = 0


# ---------------------------------------------------------------------------
# Metrics container
# ---------------------------------------------------------------------------


class WorkflowMetrics:
    """Container for all workflow-scoped metrics.

    Metrics are always available as plain Python counters.  When OTel extras
    are installed and a meter provider is active, each ``increment_*`` call
    also records to the corresponding OTel instrument.

    Attributes:
        workflow_count: Total number of workflow runs started.
        workflow_duration_ms: Cumulative workflow duration in milliseconds.
        action_count: Total number of actions executed across all workflows.
        policy_violations: Total number of policy violations encountered.
    """

    def __init__(self) -> None:
        """Initialise all counters and, when available, OTel instruments."""
        self.workflow_count = _Counter()
        self.workflow_duration_ms = _Counter()
        self.action_count = _Counter()
        self.policy_violations = _Counter()

        self._otel_wf_count = None
        self._otel_wf_dur = None
        self._otel_act_count = None
        self._otel_violations = None

        if _OTEL_AVAILABLE:
            with contextlib.suppress(Exception):
                meter = _otel_metrics.get_meter("runbook-guard")
                self._otel_wf_count = meter.create_counter(
                    "runbook_guard.workflow.count",
                    description="Total workflow runs started.",
                )
                self._otel_wf_dur = meter.create_counter(
                    "runbook_guard.workflow.duration_ms",
                    description="Cumulative workflow duration in ms.",
                )
                self._otel_act_count = meter.create_counter(
                    "runbook_guard.action.count",
                    description="Total actions executed.",
                )
                self._otel_violations = meter.create_counter(
                    "runbook_guard.policy.violations",
                    description="Total policy violations.",
                )

    def increment_workflow(self, amount: int = 1) -> None:
        """Record *amount* new workflow runs."""
        self.workflow_count.increment(amount)
        if self._otel_wf_count is not None:
            with contextlib.suppress(Exception):
                self._otel_wf_count.add(amount)

    def record_duration(self, duration_ms: int) -> None:
        """Record a workflow duration in milliseconds."""
        self.workflow_duration_ms.increment(duration_ms)
        if self._otel_wf_dur is not None:
            with contextlib.suppress(Exception):
                self._otel_wf_dur.add(duration_ms)

    def increment_actions(self, amount: int = 1) -> None:
        """Record *amount* actions executed."""
        self.action_count.increment(amount)
        if self._otel_act_count is not None:
            with contextlib.suppress(Exception):
                self._otel_act_count.add(amount)

    def increment_violations(self, amount: int = 1) -> None:
        """Record *amount* policy violations."""
        self.policy_violations.increment(amount)
        if self._otel_violations is not None:
            with contextlib.suppress(Exception):
                self._otel_violations.add(amount)

    def snapshot(self) -> dict[str, int]:
        """Return a point-in-time snapshot of all counter values."""
        return {
            "workflow_count": self.workflow_count.value,
            "workflow_duration_ms": self.workflow_duration_ms.value,
            "action_count": self.action_count.value,
            "policy_violations": self.policy_violations.value,
        }


# ---------------------------------------------------------------------------
# Process-level singleton
# ---------------------------------------------------------------------------

_metrics_lock = threading.Lock()
_metrics_instance: WorkflowMetrics | None = None


def get_metrics() -> WorkflowMetrics:
    """Return the process-level :class:`WorkflowMetrics` singleton."""
    global _metrics_instance
    if _metrics_instance is None:
        with _metrics_lock:
            if _metrics_instance is None:
                _metrics_instance = WorkflowMetrics()
    return _metrics_instance
