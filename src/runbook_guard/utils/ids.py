"""Identifier helpers."""

from __future__ import annotations

import uuid

from .text import slugify


def make_prefixed_id(prefix: str, seed: str | None = None) -> str:
    """Create a predictable or random identifier with a prefix."""
    if seed:
        return f"{prefix}-{slugify(seed)}"
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def make_child_id(prefix: str, parent_id: str, suffix: str) -> str:
    """Create a stable child identifier under a parent id."""
    return f"{prefix}-{slugify(parent_id)}-{slugify(suffix)}"
