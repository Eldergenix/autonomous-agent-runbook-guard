"""Request contracts."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

from runbook_guard.core.enums import RiskLevel
from runbook_guard.utils.ids import make_prefixed_id


class PostconditionSpec(BaseModel):
    """A required or optional postcondition to validate after execution."""

    id: str
    description: str
    required: bool = True
    verifier: str = "manual"


class RunbookRequest(BaseModel):
    """Top-level operator request."""

    request_id: str = Field(default_factory=lambda: make_prefixed_id("request"))
    title: str
    objective: str
    summary: str | None = None
    target_systems: list[str] = Field(default_factory=list)
    requested_read_capabilities: list[str] = Field(default_factory=list)
    requested_write_capabilities: list[str] = Field(default_factory=list)
    risk_level: RiskLevel = RiskLevel.medium
    requester: str = "unknown"
    dry_run: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)
    postconditions: list[PostconditionSpec] = Field(default_factory=list)

    @field_validator("title", "objective")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Reject blank strings for critical fields."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("value may not be blank")
        return stripped
