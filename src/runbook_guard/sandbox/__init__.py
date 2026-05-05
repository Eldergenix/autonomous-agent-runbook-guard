"""Sandbox runner package.

Public exports
--------------
- ``SandboxConfig`` - resource and permission policy model
- ``SandboxResult`` - normalized execution outcome model
- ``BaseSandboxRunner`` - abstract base class for all runners
- ``DockerSandboxRunner`` - Docker-backed runner
- ``E2BSandboxRunner`` - E2B-backed runner
- ``LocalSandboxRunner`` - subprocess-backed runner for development
- ``CommandDeniedError`` - raised when a command is blocked by policy
- ``SandboxTimeoutError`` - raised when a command exceeds its timeout
"""

from .base import (
    BaseSandboxRunner,
    CommandDeniedError,
    SandboxConfig,
    SandboxResult,
    SandboxTimeoutError,
)
from .docker_runner import DockerSandboxRunner
from .e2b_runner import E2BSandboxRunner
from .local_runner import LocalSandboxRunner

__all__ = [
    "BaseSandboxRunner",
    "CommandDeniedError",
    "DockerSandboxRunner",
    "E2BSandboxRunner",
    "LocalSandboxRunner",
    "SandboxConfig",
    "SandboxResult",
    "SandboxTimeoutError",
]
