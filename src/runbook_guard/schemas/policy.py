"""Policy validation result contracts."""

from __future__ import annotations

from pydantic import BaseModel, Field

from runbook_guard.core.enums import RiskLevel


class ValidationResult(BaseModel):
    """Typed result returned by RequestValidator.validate()."""

    passed: bool
    """True when all policy checks succeeded."""

    violations: list[str] = Field(default_factory=list)
    """Human-readable descriptions of every policy violation found."""

    requires_approval: bool = False
    """True when the associated plan must be approved before execution."""

    required_approver: str | None = None
    """Approver role required; None when approval is not needed."""

    risk_level: RiskLevel = RiskLevel.medium
    """Risk level carried from the validated plan."""

    @property
    def is_blocked(self) -> bool:
        """Return True when the request cannot proceed without remediation."""
        return not self.passed
