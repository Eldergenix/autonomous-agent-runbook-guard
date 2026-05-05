"""E2B sandbox runner.

This module provides an E2B-backed sandbox runner.  In all modes the runner
returns synthetic results; no real E2B API calls are made.  This preserves
the dry-run contract until a production E2B integration is wired in via
the official ``e2b`` SDK.
"""

from __future__ import annotations

import time

from .base import BaseSandboxRunner, SandboxConfig, SandboxResult

# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

_DEFAULT_TEMPLATE = "base"


class E2BSandboxRunner(BaseSandboxRunner):
    """Sandbox runner backed by the E2B cloud execution environment.

    E2B provides microVM-based sandboxes for safe code execution.  The
    runner validates commands using the base policy and then returns a
    synthetic result that documents the API call that *would* be made.

    Args:
        config: Resource and permission policy.
        template: E2B sandbox template identifier (default ``"base"``).
        sandbox_id: Optional pre-existing E2B sandbox ID to reuse; when
            ``None`` a new sandbox would be created per execution.
        dry_run: When ``True`` the runner returns a description of what
            *would* be sent to E2B.  Defaults to ``True``.
    """

    name = "sandbox.e2b"

    def __init__(
        self,
        config: SandboxConfig | None = None,
        *,
        template: str = _DEFAULT_TEMPLATE,
        sandbox_id: str | None = None,
        dry_run: bool = True,
    ) -> None:
        """Initialise the E2B runner."""
        super().__init__(config)
        self.template = template
        self.sandbox_id = sandbox_id
        self.dry_run = dry_run

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def _execute(self, command: str) -> SandboxResult:
        """Return a synthetic E2B execution result.

        Describes the E2B API call that would be issued: sandbox creation
        (or reuse), command execution with timeout, and teardown.

        Args:
            command: Pre-validated command string.

        Returns:
            ``SandboxResult`` with resource limits populated from config.
        """
        sandbox_ref = self.sandbox_id or "<new-sandbox>"
        api_description = (
            f"E2B sandbox template='{self.template}'"
            f" id={sandbox_ref}"
            f" timeout={self.config.timeout_seconds}s"
            f" memory={self.config.max_memory_mb}mb"
            f" cmd='{command}'"
        )
        resource_limits = {
            "cpu": self.config.max_cpu_percent,
            "memory_mb": self.config.max_memory_mb,
            "timeout_seconds": self.config.timeout_seconds,
        }
        start = time.monotonic()
        if self.dry_run:
            status = "dry_run"
            output = f"[dry-run] Would call: {api_description}"
            exit_code = None
        else:
            status = "synthetic_ok"
            output = f"[synthetic] Executed via E2B: {api_description}"
            exit_code = 0
        duration_ms = int((time.monotonic() - start) * 1000)
        return SandboxResult(
            runner=self.name,
            status=status,
            output=output,
            sandbox_id=self.sandbox_id or "",
            exit_code=exit_code,
            duration_ms=duration_ms,
            resource_limits=resource_limits,
        )
