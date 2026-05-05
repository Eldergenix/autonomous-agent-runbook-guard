"""Observability unit tests."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from runbook_guard.logging_utils import (
    _StructuredJsonFormatter,
    clear_correlation_ids,
    configure_logging,
    get_correlation_ids,
    get_logger,
    set_correlation_ids,
)
from runbook_guard.observability.metrics import WorkflowMetrics, _Counter, get_metrics
from runbook_guard.observability.tracing import (
    TracingConfig,
    correlation_context,
    setup_tracing,
    trace_workflow,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_record(msg: str = "hello") -> logging.LogRecord:
    """Return a minimal LogRecord for formatter tests."""
    record = logging.LogRecord(
        name="test.logger",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg=msg,
        args=(),
        exc_info=None,
    )
    return record


def _emit_to_stream(
    msg: str = "hello",
    *,
    workflow_id: str | None = None,
    audit_id: str | None = None,
) -> dict[str, object]:
    """Emit one log record via _StructuredJsonFormatter and parse the result."""
    set_correlation_ids(workflow_id=workflow_id, audit_id=audit_id)
    try:
        formatter = _StructuredJsonFormatter()
        record = _make_record(msg)
        output = formatter.format(record)
    finally:
        clear_correlation_ids()
    return cast(dict[str, object], json.loads(output))


# ---------------------------------------------------------------------------
# _StructuredJsonFormatter
# ---------------------------------------------------------------------------


class TestStructuredJsonFormatter:
    """Tests for the JSON log formatter."""

    def test_output_is_valid_json(self) -> None:
        """Formatted record must be parseable as JSON."""
        formatter = _StructuredJsonFormatter()
        output = formatter.format(_make_record("test message"))
        data = json.loads(output)
        assert isinstance(data, dict)

    def test_required_fields_present(self) -> None:
        """Output must contain timestamp, level, logger, and message."""
        data = _emit_to_stream("ping")
        assert "timestamp" in data
        assert data["level"] == "INFO"
        assert data["logger"] == "test.logger"
        assert data["message"] == "ping"

    def test_correlation_ids_injected_when_set(self) -> None:
        """workflow_id and audit_id appear when correlation IDs are active."""
        data = _emit_to_stream("op", workflow_id="wf-123", audit_id="au-456")
        assert data["workflow_id"] == "wf-123"
        assert data["audit_id"] == "au-456"

    def test_correlation_ids_absent_when_not_set(self) -> None:
        """workflow_id and audit_id are omitted when not set."""
        data = _emit_to_stream("quiet")
        assert "workflow_id" not in data
        assert "audit_id" not in data

    def test_exc_info_serialised(self) -> None:
        """Exception info is captured as a string field."""
        import sys

        formatter = _StructuredJsonFormatter()
        try:
            raise ValueError("boom")
        except ValueError:
            record = _make_record("error occurred")
            record.exc_info = sys.exc_info()
            output = formatter.format(record)
        data = json.loads(output)
        assert "exc_info" in data
        assert "boom" in data["exc_info"]


# ---------------------------------------------------------------------------
# Correlation ID thread-local helpers
# ---------------------------------------------------------------------------


class TestCorrelationIds:
    """Tests for set/clear/get_correlation_ids."""

    def setup_method(self) -> None:
        """Ensure a clean slate before each test."""
        clear_correlation_ids()

    def test_set_and_get_round_trip(self) -> None:
        """IDs set on the thread are retrievable."""
        set_correlation_ids(workflow_id="wf-1", audit_id="au-1")
        ids = get_correlation_ids()
        assert ids["workflow_id"] == "wf-1"
        assert ids["audit_id"] == "au-1"

    def test_clear_removes_ids(self) -> None:
        """clear_correlation_ids resets both fields to None."""
        set_correlation_ids(workflow_id="wf-2", audit_id="au-2")
        clear_correlation_ids()
        ids = get_correlation_ids()
        assert ids["workflow_id"] is None
        assert ids["audit_id"] is None

    def test_thread_isolation(self) -> None:
        """IDs set in one thread do not leak to another."""
        set_correlation_ids(workflow_id="main-thread")
        captured: dict[str, object] = {}

        def _worker() -> None:
            captured["ids"] = get_correlation_ids()

        t = threading.Thread(target=_worker)
        t.start()
        t.join()
        ids = cast(dict[str, object], captured["ids"])
        assert ids["workflow_id"] is None


# ---------------------------------------------------------------------------
# configure_logging / get_logger
# ---------------------------------------------------------------------------


class TestConfigureLogging:
    """Tests for configure_logging and get_logger."""

    def test_plain_text_fallback_does_not_raise(self) -> None:
        """configure_logging with no config path must not raise."""
        configure_logging(level="WARNING")

    def test_json_format_attaches_json_formatter(self) -> None:
        """json_format=True results in a StreamHandler with JSON formatter."""
        # Reset root logger handlers to isolate test
        root = logging.getLogger()
        original_handlers = root.handlers[:]
        try:
            root.handlers.clear()
            configure_logging(json_format=True)
            handler = root.handlers[0]
            assert isinstance(handler.formatter, _StructuredJsonFormatter)
        finally:
            root.handlers = original_handlers

    def test_config_path_not_found_falls_back(self, tmp_path: Path) -> None:
        """Missing config_path triggers basicConfig fallback without error."""
        missing = tmp_path / "no_such_file.json"
        configure_logging(config_path=missing, level="DEBUG")

    def test_config_path_loaded_when_present(self, tmp_path: Path) -> None:
        """A valid JSON config file is loaded via dictConfig."""
        cfg = {
            "version": 1,
            "disable_existing_loggers": False,
            "handlers": {"null": {"class": "logging.NullHandler"}},
            "root": {"handlers": ["null"], "level": "CRITICAL"},
        }
        config_file = tmp_path / "logging.json"
        config_file.write_text(json.dumps(cfg), encoding="utf-8")
        configure_logging(config_path=config_file)
        assert logging.getLogger().level == logging.CRITICAL

    def test_get_logger_returns_logger(self) -> None:
        """get_logger must return a logging.Logger instance."""
        logger = get_logger("runbook_guard.test")
        assert isinstance(logger, logging.Logger)
        assert logger.name == "runbook_guard.test"


# ---------------------------------------------------------------------------
# TracingConfig
# ---------------------------------------------------------------------------


class TestTracingConfig:
    """Tests for the TracingConfig Pydantic model."""

    def test_defaults(self) -> None:
        """Default config disables tracing and uses sentinel values."""
        cfg = TracingConfig()
        assert cfg.enabled is False
        assert cfg.service_name == "runbook-guard"
        assert cfg.endpoint == "http://localhost:4317"
        assert cfg.sample_rate == 1.0

    def test_custom_values(self) -> None:
        """Custom values are stored correctly."""
        cfg = TracingConfig(
            enabled=True,
            service_name="my-service",
            endpoint="http://collector:4317",
            sample_rate=0.5,
        )
        assert cfg.enabled is True
        assert cfg.service_name == "my-service"
        assert cfg.sample_rate == 0.5

    def test_sample_rate_bounds(self) -> None:
        """sample_rate must be in [0.0, 1.0]."""
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            TracingConfig(sample_rate=1.5)
        with pytest.raises(ValidationError):
            TracingConfig(sample_rate=-0.1)


# ---------------------------------------------------------------------------
# setup_tracing
# ---------------------------------------------------------------------------


class TestSetupTracing:
    """Tests for setup_tracing without OTel installed."""

    def test_disabled_config_is_noop(self) -> None:
        """setup_tracing with enabled=False must not raise."""
        cfg = TracingConfig(enabled=False)
        setup_tracing(cfg)  # no error expected

    def test_enabled_without_otel_is_noop(self) -> None:
        """setup_tracing with enabled=True but OTel absent must not raise."""
        with patch("runbook_guard.observability.tracing._OTEL_AVAILABLE", False):
            cfg = TracingConfig(enabled=True)
            setup_tracing(cfg)  # no error expected


# ---------------------------------------------------------------------------
# trace_workflow context manager
# ---------------------------------------------------------------------------


class TestTraceWorkflow:
    """Tests for the trace_workflow context manager."""

    def test_yields_none_without_otel(self) -> None:
        """Without OTel, the context manager yields None."""
        with (
            patch("runbook_guard.observability.tracing._OTEL_AVAILABLE", False),
            trace_workflow("workflow.test") as span,
        ):
            assert span is None

    def test_accepts_correlation_attributes(self) -> None:
        """Attributes including correlation IDs are accepted without error."""
        with (
            patch("runbook_guard.observability.tracing._OTEL_AVAILABLE", False),
            trace_workflow(
                "workflow.corr",
                workflow_id="wf-abc",
                audit_id="au-def",
                attributes={"custom": "value"},
            ) as span,
        ):
            assert span is None

    def test_body_executes_normally(self) -> None:
        """Code inside the context manager runs when OTel is absent."""
        executed = []
        with (
            patch("runbook_guard.observability.tracing._OTEL_AVAILABLE", False),
            trace_workflow("test"),
        ):
            executed.append("ran")
        assert executed == ["ran"]


# ---------------------------------------------------------------------------
# correlation_context
# ---------------------------------------------------------------------------


class TestCorrelationContext:
    """Tests for the correlation_context context manager."""

    def setup_method(self) -> None:
        """Reset correlation IDs before each test."""
        clear_correlation_ids()

    def test_ids_set_inside_block(self) -> None:
        """IDs are active inside the context manager block."""
        with correlation_context(workflow_id="wf-ctx", audit_id="au-ctx"):
            ids = get_correlation_ids()
            assert ids["workflow_id"] == "wf-ctx"
            assert ids["audit_id"] == "au-ctx"

    def test_ids_cleared_after_block(self) -> None:
        """IDs are removed after the context manager exits normally."""
        with correlation_context(workflow_id="wf-ctx"):
            pass
        ids = get_correlation_ids()
        assert ids["workflow_id"] is None

    def test_ids_cleared_after_exception(self) -> None:
        """IDs are removed even when the block raises an exception."""
        with pytest.raises(RuntimeError), correlation_context(workflow_id="wf-exc"):
            raise RuntimeError("intentional")
        ids = get_correlation_ids()
        assert ids["workflow_id"] is None


# ---------------------------------------------------------------------------
# WorkflowMetrics
# ---------------------------------------------------------------------------


class TestWorkflowMetrics:
    """Tests for WorkflowMetrics counters."""

    def _fresh(self) -> WorkflowMetrics:
        return WorkflowMetrics()

    def test_initial_snapshot_all_zeros(self) -> None:
        """Fresh metrics instance has all counters at zero."""
        m = self._fresh()
        snap = m.snapshot()
        assert all(v == 0 for v in snap.values())

    def test_increment_workflow(self) -> None:
        """increment_workflow increases workflow_count."""
        m = self._fresh()
        m.increment_workflow()
        m.increment_workflow(3)
        assert m.snapshot()["workflow_count"] == 4

    def test_record_duration(self) -> None:
        """record_duration accumulates in workflow_duration_ms."""
        m = self._fresh()
        m.record_duration(100)
        m.record_duration(250)
        assert m.snapshot()["workflow_duration_ms"] == 350

    def test_increment_actions(self) -> None:
        """increment_actions increases action_count."""
        m = self._fresh()
        m.increment_actions(5)
        assert m.snapshot()["action_count"] == 5

    def test_increment_violations(self) -> None:
        """increment_violations increases policy_violations."""
        m = self._fresh()
        m.increment_violations()
        m.increment_violations(2)
        assert m.snapshot()["policy_violations"] == 3

    def test_snapshot_keys(self) -> None:
        """Snapshot contains exactly the expected keys."""
        keys = set(self._fresh().snapshot().keys())
        assert keys == {
            "workflow_count",
            "workflow_duration_ms",
            "action_count",
            "policy_violations",
        }


# ---------------------------------------------------------------------------
# _Counter
# ---------------------------------------------------------------------------


class TestCounter:
    """Tests for the internal _Counter primitive."""

    def test_increment_and_reset(self) -> None:
        """Increment accumulates; reset returns to zero."""
        c = _Counter()
        c.increment(10)
        c.increment(5)
        assert c.value == 15
        c.reset()
        assert c.value == 0

    def test_thread_safe_increments(self) -> None:
        """Concurrent increments from multiple threads produce correct total."""
        c = _Counter()
        threads = [threading.Thread(target=lambda: c.increment()) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert c.value == 50


# ---------------------------------------------------------------------------
# get_metrics singleton
# ---------------------------------------------------------------------------


class TestGetMetrics:
    """Tests for the process-level metrics singleton."""

    def test_returns_workflow_metrics(self) -> None:
        """get_metrics must return a WorkflowMetrics instance."""
        m = get_metrics()
        assert isinstance(m, WorkflowMetrics)

    def test_singleton_identity(self) -> None:
        """Repeated calls return the same object."""
        assert get_metrics() is get_metrics()
