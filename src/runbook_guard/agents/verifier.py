"""Plan verification workflow node."""

from __future__ import annotations

from runbook_guard.core.enums import CapabilityMode, RiskLevel
from runbook_guard.schemas.plan import ChangePlan
from runbook_guard.schemas.request import RunbookRequest

# Capability substrings considered inherently dangerous.
_DANGEROUS_CAPABILITY_PATTERNS: tuple[str, ...] = (
    "shell.exec",
    "kubectl.apply",
    "terraform.apply",
    "raw",
    "unrestricted",
)

# Risk levels that always require explicit approval regardless of write actions.
_HIGH_RISK_LEVELS: frozenset[RiskLevel] = frozenset({RiskLevel.high, RiskLevel.critical})


def _is_dangerous(capability: str) -> bool:
    """Return True if *capability* matches a known dangerous pattern."""
    lower = capability.lower()
    return any(pattern in lower for pattern in _DANGEROUS_CAPABILITY_PATTERNS)


class VerifierAgent:
    """Perform deterministic plan sanity checks before execution.

    Checks performed:

    - All required capabilities are present in the plan's action list.
    - Write capabilities without approval markers are flagged.
    - Capabilities matching dangerous patterns produce warnings.
    - High/critical risk plans without approval_required are flagged.
    - Plans with no actions produce a warning.
    """

    def verify(self, request: RunbookRequest, plan: ChangePlan) -> list[str]:
        """Return human-readable verification findings.

        A non-empty findings list does **not** itself block execution;
        findings are advisory unless a downstream policy rule acts on them.
        The plan verifier never raises — it always returns a list so that
        the workflow can record the findings in the audit bundle.

        Args:
            request: The normalized runbook request.
            plan: The change plan produced by the planner.

        Returns:
            A list of human-readable finding strings (may be empty).
        """
        findings: list[str] = [f"Plan {plan.plan_id} verified for request {request.request_id}."]

        # --- No-action guard ------------------------------------------------
        if not plan.actions:
            findings.append("Warning: plan produced no actions.")
            return findings

        # --- Dangerous capability check -------------------------------------
        for action in plan.actions:
            if _is_dangerous(action.capability):
                findings.append(
                    f"Warning: action '{action.action_id}' uses a potentially "
                    f"dangerous capability '{action.capability}'."
                )

        # --- Write without approval marker ----------------------------------
        write_actions = [a for a in plan.actions if a.mode == CapabilityMode.write]
        unapproved_writes = [a for a in write_actions if not a.requires_approval]
        if unapproved_writes:
            ids = ", ".join(a.action_id for a in unapproved_writes)
            findings.append(f"Warning: write action(s) missing requires_approval flag: {ids}.")

        # --- Plan-level approval_required flag consistency ------------------
        if write_actions and not plan.approval_required:
            findings.append("Warning: plan contains write actions but approval_required=False.")

        # --- High/critical risk without approval ----------------------------
        if plan.risk_level in _HIGH_RISK_LEVELS and not plan.approval_required:
            findings.append(
                f"Warning: risk level '{plan.risk_level}' typically requires "
                "approval but approval_required=False."
            )

        # --- Capability budget cross-check ---------------------------------
        action_capabilities = {a.capability for a in plan.actions}
        declared = set(plan.required_capabilities)
        undeclared = action_capabilities - declared
        if undeclared:
            findings.append(
                f"Warning: action capabilities not listed in required_capabilities: "
                f"{sorted(undeclared)}."
            )

        return findings
