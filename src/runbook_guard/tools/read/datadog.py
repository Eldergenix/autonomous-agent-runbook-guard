"""Datadog read adapter.

In production this adapter would query the Datadog API to surface:
- active monitors and their alert states for target services
- recent error rate and latency metrics from APM
- triggered incidents linked to affected services
- SLO status and error budget consumption
"""

from __future__ import annotations

import json
import os

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.request import RunbookRequest

from ..base import BaseReadToolAdapter

_REQUIRED_CONFIG_KEYS = ("api_key", "app_key")
_API_KEY_VAR = "DATADOG_API_KEY"
_APP_KEY_VAR = "DATADOG_APP_KEY"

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


class DatadogReadAdapter(BaseReadToolAdapter):
    """Collect telemetry evidence from Datadog.

    Config keys:
        api_key (required in production): Datadog API key.
        app_key (required in production): Datadog application key.
        site: Datadog site (default: datadoghq.com).
    """

    name = "datadog.read.adapter"
    supported_capabilities = ("datadog.read",)

    def _validate_config(self) -> None:
        """Warn in config dict if required production keys are absent."""
        missing = [k for k in _REQUIRED_CONFIG_KEYS if k not in self.config]
        if missing:
            self.config.setdefault("_synthetic_mode", True)

    def _build_live_items(
        self,
        request: RunbookRequest,
        capability: str,
        api_key: str,
        app_key: str,
    ) -> list[EvidenceItem]:
        """Call the Datadog API and return evidence items.

        Args:
            request: The originating runbook request.
            capability: The capability string being served.
            api_key: Datadog API key.
            app_key: Datadog application key.

        Returns:
            List of EvidenceItem populated from API response.
        """
        site = self.config.get("site", "datadoghq.com")
        target = ", ".join(request.target_systems) or "unknown"
        headers = {
            "DD-API-KEY": api_key,
            "DD-APPLICATION-KEY": app_key,
            "Accept": "application/json",
        }
        url = f"https://api.{site}/api/v1/monitor?with_downtimes=false"
        data = _fetch_live(url, headers, _TIMEOUT)
        return [
            EvidenceItem(
                source="datadog.api",
                kind="telemetry-context",
                summary=f"Datadog monitor status for {target} (live)",
                detail=(
                    f"Site: {site}. "
                    f"Objective: {request.objective}. "
                    f"API response: {json.dumps(data)[:400]}"
                ),
                tags=[capability, "datadog", *request.target_systems],
            )
        ]

    def collect_evidence(self, request: RunbookRequest, capability: str) -> list[EvidenceItem]:
        """Return Datadog telemetry evidence.

        Attempts a live API call when DATADOG_API_KEY and DATADOG_APP_KEY are
        set; falls back to synthetic data when either credential is absent.

        Args:
            request: The originating runbook request.
            capability: The capability string being served.

        Returns:
            List of EvidenceItem instances.
        """
        api_key = os.environ.get(_API_KEY_VAR)
        app_key = os.environ.get(_APP_KEY_VAR)
        if api_key and app_key:
            try:
                return self._build_live_items(request, capability, api_key, app_key)
            except Exception as exc:
                return [
                    EvidenceItem(
                        source="datadog.api.error",
                        kind="api-error",
                        summary="Datadog API call failed",
                        detail=str(exc),
                        tags=[capability, "datadog", "error"],
                    )
                ]

        # --- synthetic fallback (unchanged) ---
        site = self.config.get("site", "datadoghq.com")
        synthetic = self.config.get("_synthetic_mode", False)
        target = ", ".join(request.target_systems) or "unknown"
        mode_note = " (synthetic)" if synthetic else ""

        items: list[EvidenceItem] = [
            EvidenceItem(
                source=self.name,
                kind="telemetry-context",
                summary=f"Datadog monitor status for {target}{mode_note}",
                detail=(f"Site: {site}. All monitors OK. Objective: {request.objective}."),
                tags=[capability, "datadog", *request.target_systems],
            ),
            EvidenceItem(
                source=self.name,
                kind="slo-status",
                summary="SLO budget: 99.2% availability — within threshold",
                detail="Measurement window: 30d. Error budget remaining: 57%.",
                tags=[capability, "slo"],
            ),
        ]
        return items
