"""Evidence collection workflow node."""

from __future__ import annotations

from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.tools.base import BaseReadToolAdapter


class EvidenceAgent:
    """Collect evidence from read adapters and synthetic sources."""

    def __init__(self, adapters: list[BaseReadToolAdapter]) -> None:
        self.adapters = adapters

    def collect(self, request: RunbookRequest) -> list[EvidenceItem]:
        """Collect evidence for the request."""
        evidence: list[EvidenceItem] = [
            EvidenceItem(
                source="intake.synthetic",
                kind="request-summary",
                summary=request.title,
                detail=request.objective,
                tags=["request", request.risk_level],
            )
        ]
        for capability in request.requested_read_capabilities:
            for adapter in self.adapters:
                if adapter.supports(capability):
                    evidence.extend(adapter.collect(request, capability))
                    break
            else:
                evidence.append(
                    EvidenceItem(
                        source="intake.synthetic",
                        kind="unhandled-capability",
                        summary=f"No adapter registered for {capability}",
                        detail=(
                            "Synthetic evidence inserted so the planner can reason over the gap."
                        ),
                        tags=[capability, "missing-adapter"],
                    )
                )
        return evidence
