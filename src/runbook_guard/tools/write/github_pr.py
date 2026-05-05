"""GitHub PR write adapter."""

from __future__ import annotations

import os
from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from runbook_guard.schemas.plan import PlanAction
from runbook_guard.schemas.receipt import ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.utils.ids import make_child_id

from ..base import BaseWriteToolAdapter

_GITHUB_API_BASE = "https://api.github.com"


def _is_transient(exc: BaseException) -> bool:
    """Return True for exceptions that warrant a retry."""
    return isinstance(exc, httpx.TimeoutException) or (
        isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500
    )


@retry(
    retry=retry_if_exception(_is_transient),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=10),
    reraise=True,
)
def _create_pr_live(
    owner: str,
    repo: str,
    title: str,
    body: str,
    head: str,
    base: str,
    token: str,
) -> dict[str, Any]:
    """POST to GitHub API to create a pull request.

    Retries up to 3 times on timeout or 5xx responses.
    """
    url = f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/pulls"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    payload = {"title": title, "body": body, "head": head, "base": base}
    response = httpx.post(url, json=payload, headers=headers, timeout=30.0)
    response.raise_for_status()
    return response.json()  # type: ignore[no-any-return]


class GitHubPullRequestWriteAdapter(BaseWriteToolAdapter):
    """Stage or create pull-request style changes.

    Dry-run mode validates the action contract and returns a descriptive
    receipt without contacting GitHub.  Live mode calls the GitHub API when
    GITHUB_TOKEN is set; otherwise returns a ``not_configured`` receipt.

    Approval is required for all PR creation actions because they affect
    a shared repository branch and trigger CI pipelines.
    """

    name = "github.write.pr.adapter"
    supported_capabilities = ("github.pull_request.create",)

    def pre_execute_check(self, action: PlanAction, request: RunbookRequest) -> list[str]:
        """Validate fields required to create a GitHub pull request."""
        errors = super().pre_execute_check(action, request)
        repo = request.metadata.get("repo")
        if not repo:
            errors.append(
                "metadata.repo is required for github.pull_request.create (e.g. 'owner/repository')"
            )
        return errors

    def blast_radius(self, action: PlanAction, request: RunbookRequest) -> str:
        """Return scope estimate: 1 pull request in the target repository."""
        repo = request.metadata.get("repo", "<repo not specified>")
        return f"1 pull request in repository '{repo}' for action '{action.action_id}'"

    def rollback_hint(self, action: PlanAction, request: RunbookRequest) -> str:
        """Describe how to undo a created pull request."""
        repo = request.metadata.get("repo", "<repo>")
        return (
            f"Close and delete the pull request created in '{repo}'. "
            f"If a branch was pushed, delete it with: "
            f"git push origin --delete <branch-name>"
        )

    def execute(
        self, action: PlanAction, request: RunbookRequest, dry_run: bool
    ) -> ExecutionReceipt:
        """Return a detailed PR receipt; dry-run skips all GitHub calls."""
        repo = request.metadata.get("repo", "<repo not specified>")

        if dry_run:
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "pr"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="dry_run_completed",
                dry_run=True,
                message=(
                    f"[DRY-RUN] Would create a pull request in '{repo}' for "
                    f"action '{action.action_id}'. No GitHub API call was made. "
                    f"Blast radius: {self.blast_radius(action, request)}. "
                    f"To undo: {self.rollback_hint(action, request)}"
                ),
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "repo": repo,
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )

        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "pr"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="not_configured",
                dry_run=False,
                message=(
                    "GITHUB_TOKEN environment variable is not set. "
                    "Set GITHUB_TOKEN to enable live PR creation."
                ),
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "repo": repo,
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )

        # Parse owner/repo from metadata (format: "owner/repository")
        parts = str(repo).split("/", 1)
        owner = parts[0] if len(parts) == 2 else repo
        repo_name = parts[1] if len(parts) == 2 else repo
        title = str(request.metadata.get("pr_title", action.title))
        body = str(request.metadata.get("pr_body", action.description))
        head = str(request.metadata.get("head_branch", "feature-branch"))
        base = str(request.metadata.get("base_branch", "main"))

        try:
            result = _create_pr_live(owner, repo_name, title, body, head, base, token)
            pr_url = str(result.get("html_url", "<url unavailable>"))
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "pr"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="completed",
                dry_run=False,
                message=f"Pull request created in '{repo}': {pr_url}",
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "repo": repo,
                    "pr_url": pr_url,
                    "pr_number": result.get("number"),
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )
        except Exception as exc:
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "pr"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="failed",
                dry_run=False,
                message=f"GitHub PR creation failed for '{repo}': {exc}",
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "repo": repo,
                    "error": str(exc),
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )
