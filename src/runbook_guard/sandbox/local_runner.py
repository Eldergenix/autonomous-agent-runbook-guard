"""Local subprocess sandbox runner.

Intended for development and unit-testing only.  By default the runner
operates in dry-run mode; ``dry_run=False`` must be set explicitly to
allow real subprocess execution.

Security notes:
- Commands are executed via ``subprocess`` with ``shell=False`` using
  ``shlex.split`` to avoid shell injection.
- A ``timeout`` derived from ``SandboxConfig.timeout_seconds`` is always
  enforced; ``SandboxTimeoutError`` is raised on breach.
- No privilege escalation is performed; the process inherits the caller's
  user context.  Production deployments should run inside an OCI container
  or VM rather than relying on this runner.
"""

from __future__ import annotations

import shlex
import subprocess  # nosec B404
import time

from .base import BaseSandboxRunner, SandboxConfig, SandboxResult, SandboxTimeoutError

# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


class LocalSandboxRunner(BaseSandboxRunner):
    """Subprocess-backed runner for local development and testing.

    This runner is **not** suitable for multi-tenant or production use.
    It executes commands in the host process's environment without
    additional isolation beyond the command allow/deny policy and a
    hard timeout.

    Args:
        config: Resource and permission policy.
        dry_run: When ``True`` (default) no subprocess is spawned; a
            description of what *would* run is returned instead.
    """

    name = "sandbox.local"

    def __init__(
        self,
        config: SandboxConfig | None = None,
        *,
        dry_run: bool = True,
    ) -> None:
        """Initialise the local runner."""
        super().__init__(config)
        self.dry_run = dry_run

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def _execute(self, command: str) -> SandboxResult:
        """Execute *command* via ``subprocess`` or return a dry-run description.

        Args:
            command: Pre-validated command string.

        Returns:
            ``SandboxResult`` with stdout/stderr captured as output.

        Raises:
            SandboxTimeoutError: If the process exceeds
                ``config.timeout_seconds``.
        """
        resource_limits = {
            "cpu": self.config.max_cpu_percent,
            "memory_mb": self.config.max_memory_mb,
            "timeout_seconds": self.config.timeout_seconds,
        }
        if self.dry_run:
            return SandboxResult(
                runner=self.name,
                status="dry_run",
                output=f"[dry-run] Would execute locally: {command}",
                exit_code=None,
                duration_ms=0,
                resource_limits=resource_limits,
            )

        args = shlex.split(command)
        start = time.monotonic()
        try:
            proc = subprocess.run(  # noqa: S603  # nosec B603
                args,
                capture_output=True,
                text=True,
                timeout=self.config.timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            duration_ms = int((time.monotonic() - start) * 1000)
            raise SandboxTimeoutError(
                f"Command timed out after {self.config.timeout_seconds}s: {command}"
            ) from exc
        duration_ms = int((time.monotonic() - start) * 1000)
        combined = proc.stdout
        if proc.stderr:
            combined = combined + proc.stderr if combined else proc.stderr
        return SandboxResult(
            runner=self.name,
            status="ok" if proc.returncode == 0 else "error",
            output=combined or "",
            exit_code=proc.returncode,
            duration_ms=duration_ms,
            resource_limits=resource_limits,
        )
