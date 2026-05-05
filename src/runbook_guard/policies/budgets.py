"""Capability budget loading, defaults, and runtime tracking."""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import BaseModel, Field

from runbook_guard.core.enums import RiskLevel
from runbook_guard.core.errors import PolicyViolationError


class RiskLimitConfig(BaseModel):
    """Per-risk-level action limits."""

    low: int = 10
    medium: int = 5
    high: int = 2
    critical: int = 1

    def limit_for(self, risk: RiskLevel) -> int:
        """Return the max write-action count for the given risk level."""
        return {
            RiskLevel.low: self.low,
            RiskLevel.medium: self.medium,
            RiskLevel.high: self.high,
            RiskLevel.critical: self.critical,
        }[risk]


class CapabilityBudget(BaseModel):
    """Static policy budget configuration."""

    allowed_read_capabilities: list[str] = Field(default_factory=list)
    allowed_write_capabilities: list[str] = Field(default_factory=list)
    denied_capabilities: list[str] = Field(default_factory=list)
    approval_risk_threshold: RiskLevel = RiskLevel.medium
    require_approval_for_writes: bool = True
    max_write_actions: int = 2
    max_read_actions: int = 10
    risk_limits: RiskLimitConfig = Field(default_factory=RiskLimitConfig)
    # per-capability hard rate limits (None = unlimited)
    capability_rate_limits: dict[str, int] = Field(default_factory=dict)


class BudgetTracker:
    """Mutable runtime tracker that counts capability usage against a budget."""

    def __init__(self, budget: CapabilityBudget) -> None:
        """Initialise a fresh tracker bound to the given budget."""
        self.budget = budget
        self._read_count: int = 0
        self._write_count: int = 0
        self._capability_counts: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Accessors
    # ------------------------------------------------------------------

    @property
    def read_count(self) -> int:
        """Current number of read actions consumed."""
        return self._read_count

    @property
    def write_count(self) -> int:
        """Current number of write actions consumed."""
        return self._write_count

    def capability_count(self, capability: str) -> int:
        """Return how many times a specific capability has been consumed."""
        return self._capability_counts.get(capability, 0)

    # ------------------------------------------------------------------
    # Consumption
    # ------------------------------------------------------------------

    def consume_read(self, capability: str) -> None:
        """Record a single read-capability use, raising on budget exhaustion."""
        self._check_capability_rate_limit(capability)
        if self._read_count >= self.budget.max_read_actions:
            raise PolicyViolationError(
                f"read budget exhausted: {self._read_count} of "
                f"{self.budget.max_read_actions} read actions used"
            )
        self._read_count += 1
        self._increment_capability(capability)

    def consume_write(self, capability: str) -> None:
        """Record a single write-capability use, raising on budget exhaustion."""
        self._check_capability_rate_limit(capability)
        if self._write_count >= self.budget.max_write_actions:
            raise PolicyViolationError(
                f"write budget exhausted: {self._write_count} of "
                f"{self.budget.max_write_actions} write actions used"
            )
        self._write_count += 1
        self._increment_capability(capability)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _increment_capability(self, capability: str) -> None:
        self._capability_counts[capability] = self._capability_counts.get(capability, 0) + 1

    def _check_capability_rate_limit(self, capability: str) -> None:
        limit = self.budget.capability_rate_limits.get(capability)
        if limit is None:
            return
        current = self.capability_count(capability)
        if current >= limit:
            raise PolicyViolationError(
                f"capability rate limit reached for '{capability}': "
                f"{current} of {limit} uses consumed"
            )


def default_budget() -> CapabilityBudget:
    """Return the repository default budget."""
    return CapabilityBudget(
        allowed_read_capabilities=[
            "github.read",
            "ci.read",
            "docs.read",
            "jira.read",
            "slack.read",
            "datadog.read",
        ],
        allowed_write_capabilities=[
            "github.pull_request.create",
            "issue.comment.write",
        ],
        denied_capabilities=[
            "shell.exec.raw",
            "kubectl.apply.raw",
            "terraform.apply.raw",
        ],
        approval_risk_threshold=RiskLevel.medium,
        require_approval_for_writes=True,
        max_write_actions=2,
        max_read_actions=10,
        risk_limits=RiskLimitConfig(low=10, medium=5, high=2, critical=1),
    )


def load_budget(policy_file: Path | None) -> CapabilityBudget:
    """Load a budget from a TOML policy file, falling back to defaults."""
    if policy_file is None or not policy_file.exists():
        return default_budget()

    data = tomllib.loads(policy_file.read_text(encoding="utf-8"))
    policy = data.get("policy", {})
    allowlists = data.get("allowlists", {})
    denylists = data.get("denylists", {})
    budgets_section = data.get("budgets", {})
    risk_limits_section = data.get("risk_limits", {})
    rate_limits_section = data.get("capability_rate_limits", {})

    risk_limits = RiskLimitConfig(
        low=int(risk_limits_section.get("low", 10)),
        medium=int(risk_limits_section.get("medium", 5)),
        high=int(risk_limits_section.get("high", 2)),
        critical=int(risk_limits_section.get("critical", 1)),
    )

    return CapabilityBudget(
        allowed_read_capabilities=list(allowlists.get("read", [])),
        allowed_write_capabilities=list(allowlists.get("write", [])),
        denied_capabilities=list(denylists.get("capabilities", [])),
        approval_risk_threshold=RiskLevel(policy.get("approval_risk_threshold", "medium")),
        require_approval_for_writes=bool(policy.get("require_approval_for_writes", True)),
        max_write_actions=int(
            policy.get("max_write_actions", budgets_section.get("max_write_actions", 2))
        ),
        max_read_actions=int(
            policy.get("max_read_actions", budgets_section.get("max_read_actions", 10))
        ),
        risk_limits=risk_limits,
        capability_rate_limits={k: int(v) for k, v in rate_limits_section.items()},
    )
