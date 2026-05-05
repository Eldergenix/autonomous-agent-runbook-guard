"""Logging helpers with structured JSON formatting and correlation ID injection."""

from __future__ import annotations

import json
import logging
import logging.config
import threading
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Thread-local correlation context
# ---------------------------------------------------------------------------

_local = threading.local()


def set_correlation_ids(
    *,
    workflow_id: str | None = None,
    audit_id: str | None = None,
) -> None:
    """Set correlation IDs on the current thread for log injection.

    Args:
        workflow_id: Identifier of the active workflow run.
        audit_id: Identifier of the associated audit bundle.
    """
    _local.workflow_id = workflow_id
    _local.audit_id = audit_id


def clear_correlation_ids() -> None:
    """Remove correlation IDs from the current thread."""
    _local.workflow_id = None
    _local.audit_id = None


def get_correlation_ids() -> dict[str, str | None]:
    """Return current thread correlation IDs as a dict."""
    return {
        "workflow_id": getattr(_local, "workflow_id", None),
        "audit_id": getattr(_local, "audit_id", None),
    }


# ---------------------------------------------------------------------------
# Structured JSON formatter
# ---------------------------------------------------------------------------


class _StructuredJsonFormatter(logging.Formatter):
    """Emit each log record as a single JSON line with correlation fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        ids = get_correlation_ids()
        if ids["workflow_id"]:
            payload["workflow_id"] = ids["workflow_id"]
        if ids["audit_id"]:
            payload["audit_id"] = ids["audit_id"]
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def configure_logging(
    config_path: Path | None = None,
    level: str = "INFO",
    *,
    json_format: bool = False,
) -> None:
    """Configure root logging from JSON config or fall back to basicConfig.

    Args:
        config_path: Path to a ``logging.config.dictConfig``-compatible JSON
            file.  When *None* or the file does not exist, falls back to
            ``basicConfig``.
        level: Log level string used by the ``basicConfig`` fallback.
        json_format: When *True* and no ``config_path`` is provided, attach
            the structured JSON formatter instead of the plain-text one.
    """
    if config_path is not None and config_path.exists():
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        logging.config.dictConfig(payload)
        return

    effective_level = getattr(logging, level.upper(), logging.INFO)
    if json_format:
        handler = logging.StreamHandler()
        handler.setFormatter(_StructuredJsonFormatter())
        logging.basicConfig(level=effective_level, handlers=[handler])
    else:
        logging.basicConfig(
            level=effective_level,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )


def get_logger(name: str) -> logging.Logger:
    """Return a standard :class:`logging.Logger` by name.

    The returned logger emits records that are automatically enriched with
    ``workflow_id`` and ``audit_id`` when a structured JSON formatter is
    attached and correlation IDs have been set via :func:`set_correlation_ids`.

    Args:
        name: Dotted logger name; typically ``__name__`` of the calling module.
    """
    return logging.getLogger(name)
