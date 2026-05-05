"""Planner workflow node."""

from __future__ import annotations

from runbook_guard.core.enums import CapabilityMode
from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.request import PostconditionSpec, RunbookRequest
from runbook_guard.utils.ids import make_child_id, make_prefixed_id


class PlannerAgent:
    """Build a typed plan from a request and evidence."""

    def build(self, request: RunbookRequest, evidence: list[EvidenceItem]) -> ChangePlan:
        """Construct a plan using deterministic rules for the scaffold."""
        actions: list[PlanAction] = []

        for index, capability in enumerate(request.requested_read_capabilities, start=1):
            action_id = make_child_id("action", request.request_id, f"read-{index}-{capability}")
            actions.append(
                PlanAction(
                    action_id=action_id,
                    title=f"Collect evidence via {capability}",
                    description=f"Read-only evidence gathering for {capability}",
                    capability=capability,
                    mode=CapabilityMode.read,
                    tool=capability,
                )
            )

        for index, capability in enumerate(request.requested_write_capabilities, start=1):
            action_id = make_child_id("action", request.request_id, f"write-{index}-{capability}")
            actions.append(
                PlanAction(
                    action_id=action_id,
                    title=f"Stage mutation via {capability}",
                    description=f"Prepare a dry-run or real execution step for {capability}",
                    capability=capability,
                    mode=CapabilityMode.write,
                    tool=capability,
                    requires_approval=True,
                    expected_receipt_type="write-receipt",
                )
            )

        postconditions = list(request.postconditions)
        if not postconditions:
            postconditions = [
                PostconditionSpec(
                    id="audit-bundle-generated",
                    description="An audit bundle is written for the workflow.",
                    verifier="receipt",
                )
            ]

        summary = f"Plan generated from {len(evidence)} evidence items with {len(actions)} actions."

        return ChangePlan(
            plan_id=make_prefixed_id("plan", request.request_id),
            summary=summary,
            risk_level=request.risk_level,
            required_capabilities=[
                *request.requested_read_capabilities,
                *request.requested_write_capabilities,
            ],
            actions=actions,
            rollback_strategy="If a write fails validation, stop and revert to advisory mode.",
            approval_required=bool(request.requested_write_capabilities),
            postconditions=postconditions,
        )
