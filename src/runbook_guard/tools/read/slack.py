"""Slack read adapter.

In production this adapter would query the Slack Web API to surface:
- recent messages in incident channels mentioning affected services
- threads where on-call responders discussed remediation steps
- pinned messages containing runbook links or status updates
- user group membership for on-call rotation lookups
"""

from __future__ import annotations

import json
import os

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.request import RunbookRequest

from ..base import BaseReadToolAdapter

_REQUIRED_CONFIG_KEYS = ("bot_token",)
_CRED_VAR = "SLACK_TOKEN"

_TIMEOUT = httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)


def _is_retryable(exc: BaseException) -> bool:
    """Return True for transient errors worth retrying."""
    if isinstance(exc, httpx.TimeoutException):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (429, 500, 502, 503, 504)
    return False


@retry(
    retry=retry_if_exception(_is_retryable),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=10),
    reraise=True,
)
def _fetch_live(url: str, headers: dict[str, str], timeout: httpx.Timeout) -> object:
    """Fetch JSON from *url* with retry on transient failures.

    Args:
        url: Fully-qualified URL to GET.
        headers: HTTP request headers including auth.
        timeout: httpx.Timeout instance.

    Returns:
        Parsed JSON body as dict or list.

    Raises:
        httpx.HTTPStatusError: On non-retryable 4xx errors.
        httpx.TimeoutException: After all retry attempts are exhausted.
    """
    with httpx.Client(timeout=timeout) as client:
        response = client.get(url, headers=headers)
        response.raise_for_status()
        return response.json()


class SlackReadAdapter(BaseReadToolAdapter):
    """Collect chat-history evidence from Slack.

    Config keys:
        bot_token (required in production): Slack bot OAuth token.
        incident_channel: default channel to search (default: #incidents).
    """

    name = "slack.read.adapter"
    supported_capabilities = ("slack.read",)

    def _validate_config(self) -> None:
        """Mark synthetic mode when production credentials are absent."""
        missing = [k for k in _REQUIRED_CONFIG_KEYS if k not in self.config]
        if missing:
            self.config.setdefault("_synthetic_mode", True)

    def _build_live_items(
        self,
        request: RunbookRequest,
        capability: str,
        token: str,
    ) -> list[EvidenceItem]:
        """Call the Slack Web API and return evidence items.

        Args:
            request: The originating runbook request.
            capability: The capability string being served.
            token: Slack bot OAuth token.

        Returns:
            List of EvidenceItem populated from API response.
        """
        channel = self.config.get("incident_channel", "#incidents")
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        url = "https://slack.com/api/conversations.history?channel=incidents&limit=5"
        data = _fetch_live(url, headers, _TIMEOUT)
        return [
            EvidenceItem(
                source="slack.api",
                kind="chat-context",
                summary=f"Slack channel {channel} recent activity (live)",
                detail=(
                    f"Requester: {request.requester}. "
                    f"API response: {json.dumps(data)[:400]}"
                ),
                tags=[capability, "slack", channel],
            )
        ]

    def collect_evidence(self, request: RunbookRequest, capability: str) -> list[EvidenceItem]:
        """Return Slack chat evidence.

        Attempts a live API call when SLACK_TOKEN is set; falls back to
        synthetic data when the credential is absent.

        Args:
            request: The originating runbook request.
            capability: The capability string being served.

        Returns:
            List of EvidenceItem instances.
        """
        token = os.environ.get(_CRED_VAR)
        if token:
            try:
                return self._build_live_items(request, capability, token)
            except Exception as exc:
                return [
                    EvidenceItem(
                        source="slack.api.error",
                        kind="api-error",
                        summary="Slack API call failed",
                        detail=str(exc),
                        tags=[capability, "slack", "error"],
                    )
                ]

        # --- synthetic fallback (unchanged) ---
        channel = self.config.get("incident_channel", "#incidents")
        synthetic = self.config.get("_synthetic_mode", False)
        mode_note = " (synthetic)" if synthetic else ""

        items: list[EvidenceItem] = [
            EvidenceItem(
                source=self.name,
                kind="chat-context",
                summary=f"Slack channel {channel} recent activity{mode_note}",
                detail=(
                    f"Requester: {request.requester}. "
                    f"No active incident threads found. "
                    f"Last activity: 4h ago."
                ),
                tags=[capability, "slack", channel],
            ),
            EvidenceItem(
                source=self.name,
                kind="on-call-context",
                summary="On-call rotation: primary responder available",
                detail="Rotation schedule synthetic. Next handoff: 8h.",
                tags=[capability, "on-call"],
            ),
        ]
        return items
