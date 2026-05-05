"""Sandbox runner base interfaces, config, and result models."""

from __future__ import annotations

import abc
import uuid
from typing import Any

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class CommandDeniedError(Exception):
    """Raised when a command is blocked by the sandbox policy."""


class SandboxTimeoutError(Exception):
    """Raised when a sandboxed command exceeds the configured timeout."""


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


class SandboxConfig(BaseModel):
    """Resource and permission boundaries for a sandbox runner.

    All fields are intentionally conservative by default so callers
    must explicitly relax limits rather than accidentally inheriting
    permissive behaviour.
    """

    timeout_seconds: int = Field(default=30, ge=1, le=3600)
    max_memory_mb: int = Field(default=256, ge=16, le=8192)
    max_cpu_percent: float = Field(default=50.0, ge=1.0, le=100.0)
    allowed_commands: list[str] = Field(default_factory=list)
    denied_commands: list[str] = Field(
        default_factory=lambda: [
            "rm",
            "dd",
            "mkfs",
            "shutdown",
            "reboot",
            "halt",
            "poweroff",
            "init",
            "kill",
            "pkill",
            "killall",
        ]
    )

    model_config = {"frozen": True}


class SandboxResult(BaseModel):
    """Normalized sandbox execution outcome."""

    runner: str
    status: str
    output: str
    sandbox_id: str = Field(default_factory=lambda: f"sbx-{uuid.uuid4().hex[:12]}")
    exit_code: int | None = None
    duration_ms: int | None = None
    timed_out: bool = False
    resource_limits: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Base runner
# ---------------------------------------------------------------------------


class BaseSandboxRunner(abc.ABC):
    """Abstract base for isolated execution backends.

    Subclasses must implement ``_execute``.  The public ``run`` method
    validates the command against the configured policy before delegating.
    """

    name: str = "sandbox.base"

    def __init__(self, config: SandboxConfig | None = None) -> None:
        """Initialise with an optional ``SandboxConfig``.

        Args:
            config: Resource and permission policy; defaults to
                    ``SandboxConfig()`` if not supplied.
        """
        self.config: SandboxConfig = config or SandboxConfig()

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def validate_command(self, command: str) -> None:
        """Check *command* against the configured allow/deny lists.

        The leading token (argv[0]) is extracted and matched
        case-insensitively.  Deny list is evaluated first; an empty
        allow list means every non-denied command is permitted.

        Args:
            command: Raw command string as would be passed to a shell.

        Raises:
            CommandDeniedError: If the command is explicitly denied or
                if an allow-list is configured and the command is absent.
            ValueError: If ``command`` is empty or whitespace-only.
        """
        stripped = command.strip()
        if not stripped:
            raise ValueError("command must not be empty")

        token = stripped.split()[0].lower()

        for denied in self.config.denied_commands:
            if token == denied.lower():
                raise CommandDeniedError(f"Command '{token}' is denied by sandbox policy")

        if self.config.allowed_commands:
            allowed_lower = [a.lower() for a in self.config.allowed_commands]
            if token not in allowed_lower:
                raise CommandDeniedError(f"Command '{token}' is not in the sandbox allow-list")

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(self, command: str) -> SandboxResult:
        """Validate *command* then delegate to ``_execute``.

        Args:
            command: Shell command to execute inside the sandbox.

        Returns:
            ``SandboxResult`` populated by the concrete backend.

        Raises:
            CommandDeniedError: Propagated from ``validate_command``.
            ValueError: If command is blank.
        """
        self.validate_command(command)
        return self._execute(command)

    # ------------------------------------------------------------------
    # Abstract hook
    # ------------------------------------------------------------------

    @abc.abstractmethod
    def _execute(self, command: str) -> SandboxResult:
        """Execute a pre-validated command in the concrete sandbox.

        Args:
            command: Validated shell command string.

        Returns:
            ``SandboxResult`` describing the outcome.
        """
