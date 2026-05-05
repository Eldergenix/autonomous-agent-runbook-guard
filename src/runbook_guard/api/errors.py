"""Custom exception handlers for the FastAPI application."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from runbook_guard.core.errors import (
    ApprovalRejectedError,
    PolicyViolationError,
    WorkflowNotFoundError,
    WorkflowStateError,
)
from runbook_guard.schemas.api import ErrorResponse

logger = logging.getLogger(__name__)


def _make_response(error: str, detail: str, code: str, status_code: int) -> JSONResponse:
    """Build a standardized JSON error response.

    Args:
        error: Short error class name.
        detail: Human-readable description.
        code: Machine-readable error code.
        status_code: HTTP status code to return.

    Returns:
        A JSONResponse with the standardized error envelope.
    """
    body = ErrorResponse(error=error, detail=detail, code=code)
    return JSONResponse(status_code=status_code, content=body.model_dump())


def register_error_handlers(app: FastAPI) -> None:
    """Attach domain exception handlers to *app*.

    Args:
        app: The FastAPI application to configure.
    """

    @app.exception_handler(WorkflowNotFoundError)
    async def handle_not_found(request: Request, exc: WorkflowNotFoundError) -> JSONResponse:
        """Map WorkflowNotFoundError to HTTP 404."""
        logger.warning("workflow_not_found path=%s detail=%s", request.url.path, exc)
        return _make_response("WorkflowNotFoundError", str(exc), "workflow_not_found", 404)

    @app.exception_handler(PolicyViolationError)
    async def handle_policy_violation(request: Request, exc: PolicyViolationError) -> JSONResponse:
        """Map PolicyViolationError to HTTP 409."""
        logger.warning("policy_violation path=%s detail=%s", request.url.path, exc)
        return _make_response("PolicyViolationError", str(exc), "policy_violation", 409)

    @app.exception_handler(WorkflowStateError)
    async def handle_state_error(request: Request, exc: WorkflowStateError) -> JSONResponse:
        """Map WorkflowStateError to HTTP 409."""
        logger.warning("workflow_state_error path=%s detail=%s", request.url.path, exc)
        return _make_response("WorkflowStateError", str(exc), "workflow_state_error", 409)

    @app.exception_handler(ApprovalRejectedError)
    async def handle_approval_rejected(
        request: Request, exc: ApprovalRejectedError
    ) -> JSONResponse:
        """Map ApprovalRejectedError to HTTP 409."""
        logger.warning("approval_rejected path=%s detail=%s", request.url.path, exc)
        return _make_response("ApprovalRejectedError", str(exc), "approval_rejected", 409)
