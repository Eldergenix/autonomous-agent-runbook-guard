"""Read adapter registry.

Maps capability strings to concrete BaseReadToolAdapter instances so that the
evidence agent can look up which adapter handles a given capability without
depending on concrete import paths.
"""

from __future__ import annotations

from typing import Any

from runbook_guard.tools.base import BaseReadToolAdapter


class ReadAdapterRegistry:
    """Registry that maps capability strings to adapter instances."""

    def __init__(self) -> None:
        """Initialise an empty registry."""
        self._adapters: list[BaseReadToolAdapter] = []

    def register(self, adapter: BaseReadToolAdapter) -> None:
        """Register an adapter.

        An adapter that already appears in the registry is silently skipped to
        allow safe idempotent registration during application startup.
        """
        if adapter not in self._adapters:
            self._adapters.append(adapter)

    def get_adapter(self, capability: str) -> BaseReadToolAdapter | None:
        """Return the first registered adapter that supports capability.

        Returns None if no adapter supports the given capability.
        """
        for adapter in self._adapters:
            if adapter.supports(capability):
                return adapter
        return None

    def list_capabilities(self) -> list[str]:
        """Return a sorted list of all capabilities covered by registered adapters."""
        caps: set[str] = set()
        for adapter in self._adapters:
            caps.update(adapter.supported_capabilities)
        return sorted(caps)

    def adapters(self) -> list[BaseReadToolAdapter]:
        """Return a copy of the registered adapter list."""
        return list(self._adapters)


def default_registry(config: dict[str, Any] | None = None) -> ReadAdapterRegistry:
    """Build and return a registry pre-populated with all built-in read adapters.

    Pass a config dict to forward credentials to each adapter.  In production
    each adapter should receive its own scoped config; here we pass the same
    dict for simplicity and let each adapter extract its own keys.
    """
    from runbook_guard.tools.read.datadog import DatadogReadAdapter
    from runbook_guard.tools.read.github import GitHubReadAdapter
    from runbook_guard.tools.read.jira import JiraReadAdapter
    from runbook_guard.tools.read.slack import SlackReadAdapter

    cfg = config or {}
    registry = ReadAdapterRegistry()
    for adapter_cls in (
        GitHubReadAdapter,
        DatadogReadAdapter,
        SlackReadAdapter,
        JiraReadAdapter,
    ):
        registry.register(adapter_cls(config=cfg))
    return registry
