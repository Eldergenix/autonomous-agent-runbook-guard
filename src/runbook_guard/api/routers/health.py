"""Health and readiness routers."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from runbook_guard.api.deps import get_settings, get_workflow
from runbook_guard.config import Settings
from runbook_guard.core.workflow import RunbookGuardWorkflow
from runbook_guard.schemas.api import HealthResponse, ReadinessResponse
from runbook_guard.version import __version__

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    """Return service liveness status.

    Args:
        settings: Injected application settings.

    Returns:
        HealthResponse with service name and version.
    """
    return HealthResponse(status="ok", service=settings.app_name, version=__version__)


@router.get("/readiness", response_model=ReadinessResponse)
def readiness(
    workflow: Annotated[RunbookGuardWorkflow, Depends(get_workflow)],
) -> ReadinessResponse:
    """Return service readiness status.

    Checks that the workflow service and its store are available.

    Args:
        workflow: Injected workflow service.

    Returns:
        ReadinessResponse indicating whether the service is ready.
    """
    try:
        _ = workflow.store.list_workflows()
        return ReadinessResponse(ready=True)
    except Exception as exc:
        return ReadinessResponse(ready=False, detail=str(exc))
