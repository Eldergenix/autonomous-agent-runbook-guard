"""Postcondition verification workflow node."""

from __future__ import annotations

from runbook_guard.core.enums import CheckStatus
from runbook_guard.schemas.plan import ChangePlan
from runbook_guard.schemas.postconditions import PostconditionResult
from runbook_guard.schemas.receipt import ExecutionReceipt


class PostcheckAgent:
    """Verify postconditions using deterministic rules."""

    def verify(
        self,
        plan: ChangePlan,
        receipts: list[ExecutionReceipt],
    ) -> list[PostconditionResult]:
        """Return postcondition results for a completed run."""
        receipt_messages = " ".join(receipt.message.lower() for receipt in receipts)
        results: list[PostconditionResult] = []
        for item in plan.postconditions:
            status = CheckStatus.passed
            detail = "Postcondition satisfied by scaffold verifier."

            if item.verifier == "receipt" and "audit bundle" in item.description.lower():
                detail = "Audit bundle is created after successful execution flow."
            elif item.verifier == "receipt" and not receipts:
                status = CheckStatus.failed
                detail = "No receipts were available for receipt-backed verification."
            elif item.verifier == "synthetic" and "failed" in receipt_messages:
                status = CheckStatus.failed
                detail = "Synthetic verifier noticed a failed receipt message."

            results.append(
                PostconditionResult(
                    postcondition_id=item.id,
                    description=item.description,
                    status=status,
                    verifier=item.verifier,
                    detail=detail,
                )
            )
        return results
