"""Write adapter registry."""

from __future__ import annotations

from runbook_guard.core.errors import RunbookGuardError

from ..base import BaseWriteToolAdapter


class AdapterNotFoundError(RunbookGuardError):
    """Raised when a requested write adapter is not registered."""


class WriteAdapterRegistry:
    """Registry for write tool adapters.

    Adapters are registered by name and looked up by capability or name.
    The registry is not a singleton; callers are responsible for sharing
    instances where appropriate.

    Usage::

        registry = WriteAdapterRegistry()
        registry.register(GitHubPullRequestWriteAdapter())
        adapter = registry.get_adapter("github.pull_request.create")
    """

    def __init__(self) -> None:
        """Initialise an empty registry."""
        self._adapters: dict[str, BaseWriteToolAdapter] = {}

    def register(self, adapter: BaseWriteToolAdapter) -> None:
        """Register an adapter by its name.

        Re-registering the same name overwrites the previous entry.
        """
        self._adapters[adapter.name] = adapter

    def get_adapter(self, capability: str) -> BaseWriteToolAdapter:
        """Return the first registered adapter that supports ``capability``.

        Raises ``AdapterNotFoundError`` if no adapter matches.
        """
        for adapter in self._adapters.values():
            if adapter.supports(capability):
                return adapter
        raise AdapterNotFoundError(f"No write adapter registered for capability '{capability}'")

    def list_adapters(self) -> list[BaseWriteToolAdapter]:
        """Return all registered adapters in registration order."""
        return list(self._adapters.values())
