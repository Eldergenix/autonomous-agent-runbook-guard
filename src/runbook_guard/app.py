"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from runbook_guard.api.errors import register_error_handlers
from runbook_guard.api.routers.health import router as health_router
from runbook_guard.api.routers.runbooks import router as runbooks_router
from runbook_guard.config import Settings
from runbook_guard.dependencies import get_settings
from runbook_guard.logging_utils import configure_logging
from runbook_guard.version import __version__

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application.

    Registers routers, CORS middleware, request logging middleware, and
    domain exception handlers.

    Args:
        settings: Optional settings override; defaults to environment-derived
            settings via :func:`~runbook_guard.dependencies.get_settings`.

    Returns:
        A fully configured FastAPI application instance.
    """
    settings = settings or get_settings()
    configure_logging(
        settings.resolve_path(settings.project_root / "configs/observability/logging.json"),
        level=settings.log_level,
    )

    application = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="Evidence-gated workflow scaffold for safe operational changes.",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def log_requests(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Log method, path, status, and latency for every request."""
        start = time.perf_counter()
        response: Response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        logger.info(
            "http_request method=%s path=%s status=%d latency_ms=%.1f",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
        )
        return response

    register_error_handlers(application)

    application.include_router(health_router)
    application.include_router(runbooks_router)
    return application


app = create_app()
