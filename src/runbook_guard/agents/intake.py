"""Request intake and normalization."""

from __future__ import annotations

from runbook_guard.core.enums import RiskLevel
from runbook_guard.schemas.request import RunbookRequest


class IntakeAgent:
    """Normalize and classify incoming requests."""

    def classify(self, request: RunbookRequest) -> RunbookRequest:
        """Upgrade obviously risky requests to a minimum risk level."""
        if request.requested_write_capabilities and request.risk_level == RiskLevel.low:
            return request.model_copy(update={"risk_level": RiskLevel.medium})
        return request
