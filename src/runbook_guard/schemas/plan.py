"""Plan contracts."""

from __future__ import annotations

from pydantic import BaseModel, Field

from runbook_guard.core.enums import CapabilityMode, RiskLevel
from runbook_guard.schemas.request import PostconditionSpec


class PlanAction(BaseModel):
    """A single step in a typed change plan."""

    action_id: str
    title: str
    description: str
    capability: str
    mode: CapabilityMode
    tool: str
    requires_approval: bool = False
    dry_run_supported: bool = True
    expected_receipt_type: str = "generic"


class ChangePlan(BaseModel):
    """Plan generated from a request and evidence set."""

    plan_id: str
    summary: str
    risk_level: RiskLevel
    required_capabilities: list[str] = Field(default_factory=list)
    actions: list[PlanAction] = Field(default_factory=list)
    rollback_strategy: str = "manual review and revert"
    approval_required: bool = False
    postconditions: list[PostconditionSpec] = Field(default_factory=list)
