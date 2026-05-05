"""MCP integration seam.

Defines the abstract interface that bridges runbook-guard read adapters with
the Model Context Protocol (MCP) tool contract.

fastmcp is an optional dependency; this module intentionally avoids importing
it so the seam can be loaded in environments without fastmcp installed.  A
concrete MCP server would import from this module and call
``build_mcp_tool_spec`` to produce tool descriptors for registration.

Usage example (in a separate mcp_server.py, not committed here)::

    from fastmcp import FastMCP
    from runbook_guard.tools.mcp_seam import build_mcp_tool_spec
    from runbook_guard.tools.read.registry import default_registry

    mcp = FastMCP("runbook-guard")
    registry = default_registry()

    for spec in build_mcp_tool_spec(registry):
        @mcp.tool(name=spec["name"], description=spec["description"])
        def _tool(capability: str, objective: str, requester: str = "mcp") -> dict:
            return spec["handler"](capability, objective, requester)
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.tools.read.registry import ReadAdapterRegistry


class MCPToolSpec:
    """Descriptor for one MCP tool derived from a read adapter capability."""

    def __init__(
        self,
        name: str,
        description: str,
        capability: str,
        handler: Callable[[str, str, str], list[dict[str, Any]]],
    ) -> None:
        """Initialise an MCP tool descriptor."""
        self.name = name
        self.description = description
        self.capability = capability
        self.handler = handler

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable descriptor for registration with an MCP server."""
        return {
            "name": self.name,
            "description": self.description,
            "capability": self.capability,
        }


def _make_handler(
    registry: ReadAdapterRegistry, capability: str
) -> Callable[[str, str, str], list[dict[str, Any]]]:
    """Return a closure that collects evidence for the capability.

    The closure signature matches the pattern expected by fastmcp tool
    registration but does not import fastmcp.
    """

    def handler(
        objective: str, title: str = "MCP request", requester: str = "mcp"
    ) -> list[dict[str, Any]]:
        request = RunbookRequest(
            title=title,
            objective=objective,
            requester=requester,
            requested_read_capabilities=[capability],
        )
        adapter = registry.get_adapter(capability)
        if adapter is None:
            return [{"error": f"No adapter registered for capability: {capability}"}]
        items: list[EvidenceItem] = adapter.collect_evidence(request, capability)
        return [item.model_dump(mode="json") for item in items]

    return handler


def build_mcp_tool_spec(registry: ReadAdapterRegistry) -> list[MCPToolSpec]:
    """Build MCP tool specs for all capabilities in the registry.

    Each capability maps to one MCP tool.  The tool name is derived from the
    capability string with dots replaced by underscores for MCP compatibility.
    """
    specs: list[MCPToolSpec] = []
    for capability in registry.list_capabilities():
        tool_name = capability.replace(".", "_")
        specs.append(
            MCPToolSpec(
                name=tool_name,
                description=(
                    f"Collect read-only evidence for the '{capability}' "
                    f"capability from the registered adapter."
                ),
                capability=capability,
                handler=_make_handler(registry, capability),
            )
        )
    return specs
