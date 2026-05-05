"""Optional OpenTelemetry tracing with audit-to-trace correlation.

OpenTelemetry is an optional dependency (``pip install runbook-guard[observability]``).
All OTel imports are guarded behind ``try/except ImportError`` so the module is
fully functional without the extras installed.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from pydantic import BaseModel, Field

from runbook_guard.logging_utils import set_correlation_ids

# ---------------------------------------------------------------------------
# OTel optional import
# ---------------------------------------------------------------------------

try:
    from opentelemetry import trace as _otel_trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
    )

    _OTEL_AVAILABLE = True
except ImportError:
    _OTEL_AVAILABLE = False


# ---------------------------------------------------------------------------
# Configuration model
# ---------------------------------------------------------------------------


class TracingConfig(BaseModel):
    """Tracing configuration for OpenTelemetry integration.

    Attributes:
        enabled: Whether tracing is active.
        service_name: OTel ``service.name`` resource attribute.
        endpoint: OTLP exporter endpoint (e.g. ``http://localhost:4317``).
        sample_rate: Fraction of traces to sample; ``1.0`` means all traces.
    """

    enabled: bool = False
    service_name: str = "runbook-guard"
    endpoint: str = "http://localhost:4317"
    sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------


def setup_tracing(config: TracingConfig) -> None:
    """Initialise OTel tracing when enabled and the SDK is available.

    This is a no-op when ``config.enabled`` is *False* or OTel extras are
    not installed.

    Args:
        config: :class:`TracingConfig` controlling tracing behaviour.
    """
    if not config.enabled or not _OTEL_AVAILABLE:
        return

    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
        OTLPSpanExporter,
    )

    resource = Resource(attributes={"service.name": config.service_name})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=config.endpoint, insecure=True)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    _otel_trace.set_tracer_provider(provider)


# ---------------------------------------------------------------------------
# Context managers
# ---------------------------------------------------------------------------


@contextmanager
def trace_workflow(
    name: str,
    *,
    workflow_id: str | None = None,
    audit_id: str | None = None,
    attributes: dict[str, Any] | None = None,
) -> Iterator[object]:
    """Context manager that creates an OTel span for a workflow operation.

    Falls back to a plain no-op context when OTel is unavailable so callers
    need no conditional logic.

    Args:
        name: Span name (e.g. ``"workflow.execute"``).
        workflow_id: Workflow run identifier; attached as a span attribute.
        audit_id: Audit bundle identifier; attached as a span attribute.
        attributes: Additional key/value span attributes.
    """
    extra_attrs: dict[str, Any] = dict(attributes or {})
    if workflow_id:
        extra_attrs["workflow.id"] = workflow_id
    if audit_id:
        extra_attrs["audit.id"] = audit_id

    if not _OTEL_AVAILABLE:
        yield None
        return

    tracer = _otel_trace.get_tracer("runbook-guard")
    with tracer.start_as_current_span(name, attributes=extra_attrs) as span:
        yield span


@contextmanager
def correlation_context(
    *,
    workflow_id: str | None = None,
    audit_id: str | None = None,
) -> Iterator[None]:
    """Set correlation IDs for the duration of a block.

    Injects ``workflow_id`` and ``audit_id`` into the thread-local store used
    by the structured JSON formatter, then removes them on exit.

    Args:
        workflow_id: Identifier of the active workflow run.
        audit_id: Identifier of the associated audit bundle.
    """
    set_correlation_ids(workflow_id=workflow_id, audit_id=audit_id)
    try:
        yield
    finally:
        set_correlation_ids(workflow_id=None, audit_id=None)
