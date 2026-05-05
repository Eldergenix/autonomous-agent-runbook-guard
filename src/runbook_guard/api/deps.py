"""FastAPI dependency wrappers."""

from __future__ import annotations

from runbook_guard.config import Settings
from runbook_guard.core.workflow import RunbookGuardWorkflow
from runbook_guard.dependencies import get_settings as _get_settings
from runbook_guard.dependencies import get_workflow as _get_workflow


def get_settings() -> Settings:
    """Return shared settings."""
    return _get_settings()


def get_workflow() -> RunbookGuardWorkflow:
    """Return shared workflow service."""
    return _get_workflow()
