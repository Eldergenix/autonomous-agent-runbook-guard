"""GitHub read adapter.

In production this adapter would query the GitHub REST/GraphQL API to surface:
- open pull requests touching changed files
- CI workflow run statuses for the target ref
- recent commit history and author information
- branch protection rules relevant to the requested change
"""

from __future__ import annotations

import json
import os

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.request import RunbookRequest

from ..base import BaseReadToolAdapter

_CRED_VAR = "GITHUB_TOKEN"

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


class GitHubReadAdapter(BaseReadToolAdapter):
    """Collect repository-facing evidence from GitHub.

    Config keys (all optional in synthetic mode):
        base_url: GitHub API base URL (default: https://api.github.com)
        org: GitHub organisation or user namespace
        repo: Repository name
    """

    name = "github.read.adapter"
    supported_capabilities = ("github.read", "docs.read", "ci.read")

    def _validate_config(self) -> None:
        """Config is optional; adapter runs in synthetic mode without credentials."""

    def _build_live_items(
        self,
        request: RunbookRequest,
        capability: str,
        token: str,
    ) -> list[EvidenceItem]:
        """Call the GitHub API and return evidence items.

        Args:
            request: The originating runbook request.
            capability: The capability string being served.
            token: GitHub personal access token.

        Returns:
            List of EvidenceItem populated from API response.
        """
        base_url = self.config.get("base_url", "https://api.github.com")
        org = self.config.get("org", "example-org")
        repo = self.config.get("repo", "example-repo")
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        url = f"{base_url}/repos/{org}/{repo}"
        data = _fetch_live(url, headers, _TIMEOUT)
        return [
            EvidenceItem(
                source="github.api",
                kind="repository-context",
                summary=f"GitHub repository state for {org}/{repo} (live)",
                detail=(
                    f"Capability: {capability}. "
                    f"Target systems: {', '.join(request.target_systems) or 'unknown'}. "
                    f"API response: {json.dumps(data)[:400]}"
                ),
                tags=[capability, "github", *request.target_systems],
            )
        ]

    def collect_evidence(self, request: RunbookRequest, capability: str) -> list[EvidenceItem]:
        """Return GitHub evidence for the given capability.

        Attempts a live API call when GITHUB_TOKEN is set; falls back to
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
                        source="github.api.error",
                        kind="api-error",
                        summary="GitHub API call failed",
                        detail=str(exc),
                        tags=[capability, "github", "error"],
                    )
                ]

        # --- synthetic fallback (unchanged) ---
        org = self.config.get("org", "example-org")
        repo = self.config.get("repo", "example-repo")
        target = ", ".join(request.target_systems) or "unknown"

        items: list[EvidenceItem] = [
            EvidenceItem(
                source=self.name,
                kind="repository-context",
                summary=f"GitHub repository state for {org}/{repo} (synthetic)",
                detail=(
                    f"Capability: {capability}. "
                    f"Target systems: {target}. "
                    f"Objective: {request.objective}."
                ),
                tags=[capability, "github", *request.target_systems],
            )
        ]

        if capability == "ci.read":
            items.append(
                EvidenceItem(
                    source=self.name,
                    kind="ci-status",
                    summary="CI workflow synthetic status: all checks passing",
                    detail="Workflow: build-and-test. Branch: main. Status: success.",
                    tags=["ci.read", "github-actions"],
                )
            )

        return items
