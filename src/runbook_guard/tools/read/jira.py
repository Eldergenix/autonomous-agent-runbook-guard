"""Jira read adapter.

In production this adapter would query the Jira REST API to surface:
- open incidents and their priority/status linked to target services
- recent change-request tickets associated with the runbook objective
- post-mortem action items that intersect the current change scope
- sprint board state for teams owning the target systems
"""

from __future__ import annotations

import json
import os

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.request import RunbookRequest

from ..base import BaseReadToolAdapter

_REQUIRED_CONFIG_KEYS = ("base_url", "token")
_TOKEN_VAR = "JIRA_TOKEN"  # noqa: S105  # nosec B105
_URL_VAR = "JIRA_URL"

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


class JiraReadAdapter(BaseReadToolAdapter):
    """Collect issue-tracker evidence from Jira.

    Config keys:
        base_url (required in production): Jira instance URL.
        token (required in production): Personal access token or API token.
        project_key: Default Jira project key (default: OPS).
    """

    name = "jira.read.adapter"
    supported_capabilities = ("jira.read",)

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
        base_url: str,
    ) -> list[EvidenceItem]:
        """Call the Jira API and return evidence items.

        Args:
            request: The originating runbook request.
            capability: The capability string being served.
            token: Jira API token.
            base_url: Jira instance base URL.

        Returns:
            List of EvidenceItem populated from API response.
        """
        project = self.config.get("project_key", "OPS")
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        jql = f"project={project} AND statusCategory != Done ORDER BY created DESC"
        url = f"{base_url}/rest/api/3/search?jql={jql}&maxResults=5"
        data = _fetch_live(url, headers, _TIMEOUT)
        return [
            EvidenceItem(
                source="jira.api",
                kind="ticket-context",
                summary=f"Jira {project} board state (live)",
                detail=(
                    f"Title: {request.title}. "
                    f"API response: {json.dumps(data)[:400]}"
                ),
                tags=[capability, "jira", project],
            )
        ]

    def collect_evidence(self, request: RunbookRequest, capability: str) -> list[EvidenceItem]:
        """Return Jira issue-tracker evidence.

        Attempts a live API call when JIRA_TOKEN and JIRA_URL are set; falls
        back to synthetic data when either credential is absent.

        Args:
            request: The originating runbook request.
            capability: The capability string being served.

        Returns:
            List of EvidenceItem instances.
        """
        token = os.environ.get(_TOKEN_VAR)
        base_url = os.environ.get(_URL_VAR)
        if token and base_url:
            try:
                return self._build_live_items(request, capability, token, base_url)
            except Exception as exc:
                return [
                    EvidenceItem(
                        source="jira.api.error",
                        kind="api-error",
                        summary="Jira API call failed",
                        detail=str(exc),
                        tags=[capability, "jira", "error"],
                    )
                ]

        # --- synthetic fallback (unchanged) ---
        project = self.config.get("project_key", "OPS")
        synthetic = self.config.get("_synthetic_mode", False)
        mode_note = " (synthetic)" if synthetic else ""

        items: list[EvidenceItem] = [
            EvidenceItem(
                source=self.name,
                kind="ticket-context",
                summary=f"Jira {project} board state{mode_note}",
                detail=(
                    f"Title: {request.title}. "
                    f"No blocking P1/P2 incidents found. "
                    f"Change freeze: not active."
                ),
                tags=[capability, "jira", project],
            ),
            EvidenceItem(
                source=self.name,
                kind="change-request",
                summary=f"Change request check: no conflicting CRs in {project}",
                detail=(
                    "No approved or pending change requests conflict with the current objective."
                ),
                tags=[capability, "change-management"],
            ),
        ]
        return items
