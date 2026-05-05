"""Postcondition result contracts."""

from __future__ import annotations

from pydantic import BaseModel

from runbook_guard.core.enums import CheckStatus


class PostconditionResult(BaseModel):
    """Outcome of a postcondition verification step."""

    postcondition_id: str
    description: str
    status: CheckStatus
    verifier: str
    detail: str
