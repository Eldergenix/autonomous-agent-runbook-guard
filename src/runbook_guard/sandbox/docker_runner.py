"""Docker sandbox runner.

This module provides a Docker-backed sandbox runner.  In non-dry-run mode
the runner does **not** make real Docker API calls; it returns a synthetic
result that describes what *would* execute.  This preserves the dry-run
contract until a production Docker integration is wired in.
"""

from __future__ import annotations

import time

from .base import BaseSandboxRunner, CommandDeniedError, SandboxConfig, SandboxResult

# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

_DEFAULT_IMAGE = "python:3.12-slim"
_DEFAULT_NETWORK = "none"


class DockerSandboxRunner(BaseSandboxRunner):
    """Sandbox runner backed by Docker containers.

    Applies Docker-specific checks on top of the base allow/deny policy:
    commands that attempt to launch nested containers (``docker``,
    ``podman``) are always denied to prevent container-in-container
    scenarios.

    Args:
        config: Resource and permission policy.
        image: Docker image to use when constructing run arguments.
        network_mode: Docker ``--network`` value (default ``none`` for
            full network isolation).
        dry_run: When ``True`` the runner returns a detailed description
            of the Docker command that *would* run without executing it.
            Defaults to ``True`` so callers must explicitly opt into
            execution.
    """

    name = "sandbox.docker"

    _CONTAINER_TOOLS = frozenset({"docker", "podman", "nerdctl", "containerd"})

    def __init__(
        self,
        config: SandboxConfig | None = None,
        *,
        image: str = _DEFAULT_IMAGE,
        network_mode: str = _DEFAULT_NETWORK,
        dry_run: bool = True,
    ) -> None:
        """Initialise the Docker runner."""
        super().__init__(config)
        self.image = image
        self.network_mode = network_mode
        self.dry_run = dry_run

    # ------------------------------------------------------------------
    # Validation (Docker-specific overlay)
    # ------------------------------------------------------------------

    def validate_command(self, command: str) -> None:
        """Extend base validation with Docker-specific deny rules.

        Blocks container-in-container tool invocations regardless of the
        configured deny list, then delegates to the parent validator.

        Args:
            command: Raw command string.

        Raises:
            CommandDeniedError: For container tools or base-policy violations.
            ValueError: If command is empty.
        """
        stripped = command.strip()
        if not stripped:
            raise ValueError("command must not be empty")
        token = stripped.split()[0].lower()
        if token in self._CONTAINER_TOOLS:
            raise CommandDeniedError(f"Nested container invocation via '{token}' is always denied")
        super().validate_command(command)

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def _execute(self, command: str) -> SandboxResult:
        """Return a synthetic Docker execution result.

        Builds the docker-run argument string and returns a ``SandboxResult``
        that either describes what *would* run (dry-run) or simulates a
        successful execution (non-dry-run scaffold).

        Args:
            command: Pre-validated command string.

        Returns:
            ``SandboxResult`` with resource limits populated from config.
        """
        docker_args = (
            f"docker run --rm"
            f" --network {self.network_mode}"
            f" --memory {self.config.max_memory_mb}m"
            f" --cpus {self.config.max_cpu_percent / 100:.2f}"
            f" {self.image}"
            f" sh -c '{command}'"
        )
        resource_limits = {
            "cpu": self.config.max_cpu_percent,
            "memory_mb": self.config.max_memory_mb,
            "timeout_seconds": self.config.timeout_seconds,
        }
        start = time.monotonic()
        if self.dry_run:
            status = "dry_run"
            output = f"[dry-run] Would execute: {docker_args}"
            exit_code = None
        else:
            status = "synthetic_ok"
            output = f"[synthetic] Executed via Docker: {docker_args}"
            exit_code = 0
        duration_ms = int((time.monotonic() - start) * 1000)
        return SandboxResult(
            runner=self.name,
            status=status,
            output=output,
            exit_code=exit_code,
            duration_ms=duration_ms,
            resource_limits=resource_limits,
        )
