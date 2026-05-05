"""LangGraph integration seam.

Defines abstract node interfaces structurally compatible with LangGraph's
StateGraph API without importing LangGraph.  Concrete agents can subclass
these and be wired into a real StateGraph by an optional adapter layer.

Do not add LangGraph imports here.  This module must stay importable when
LangGraph is not installed.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class GraphNodeInput(dict):  # type: ignore[type-arg]
    """Typed alias for a LangGraph-compatible node input mapping."""


class GraphNodeOutput(dict):  # type: ignore[type-arg]
    """Typed alias for a LangGraph-compatible node output mapping."""


class AbstractGraphNode(ABC):
    """Base class for workflow nodes compatible with a LangGraph StateGraph.

    Subclasses implement ``__call__(state) -> dict`` (LangGraph convention)
    and expose a ``node_name`` for graph registration.
    """

    @property
    @abstractmethod
    def node_name(self) -> str:
        """Return the unique name used to register this node in the graph."""

    @abstractmethod
    def __call__(self, state: GraphNodeInput) -> GraphNodeOutput:
        """Process *state* and return the updated state delta.

        Only keys that changed need to be returned; LangGraph merges them.
        """


class AbstractEdgeCondition(ABC):
    """Base class for conditional edge functions in a LangGraph graph.

    LangGraph conditional edges are callables ``(state: dict) -> str``
    returning the name of the next node to route to.
    """

    @abstractmethod
    def __call__(self, state: GraphNodeInput) -> str:
        """Evaluate *state* and return the name of the next node."""


def build_node_registry(
    nodes: list[AbstractGraphNode],
) -> dict[str, AbstractGraphNode]:
    """Index *nodes* by ``node_name`` for use with a graph builder.

    Raises:
        ValueError: if two nodes share the same ``node_name``.
    """
    registry: dict[str, AbstractGraphNode] = {}
    for node in nodes:
        if node.node_name in registry:
            raise ValueError(f"Duplicate node name '{node.node_name}' in registry.")
        registry[node.node_name] = node
    return registry


def extract_state_key(state: object, key: str, default: object = None) -> object:
    """Safely extract *key* from a graph state mapping or object attribute."""
    if isinstance(state, dict):
        return state.get(key, default)
    return getattr(state, key, default)
