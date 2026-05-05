"""Evidence contracts."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from runbook_guard.utils.clock import utc_now


class EvidenceItem(BaseModel):
    """Normalized evidence item emitted by a read adapter or synthetic collector."""

    source: str
    kind: str
    summary: str
    detail: str | None = None
    tags: list[str] = Field(default_factory=list)
    collected_at: datetime = Field(default_factory=utc_now)
