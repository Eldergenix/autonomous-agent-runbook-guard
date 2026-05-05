"""Text helpers."""

from __future__ import annotations

import re

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def slugify(value: str) -> str:
    """Convert arbitrary text into a stable lowercase slug."""
    lowered = value.strip().lower()
    normalized = _NON_ALNUM.sub("-", lowered).strip("-")
    return normalized or "item"
