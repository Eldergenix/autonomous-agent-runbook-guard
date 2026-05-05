"""Issue tracker write adapter."""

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
def _post_comment_live(
    owner: str,
    repo: str,
    issue_number: str,
    body: str,
    token: str,
) -> dict[str, Any]:
    """POST a comment to a GitHub issue.

    Retries up to 3 times on timeout or 5xx responses.
    """
    url = f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/issues/{issue_number}/comments"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    response = httpx.post(url, json={"body": body}, headers=headers, timeout=30.0)
    response.raise_for_status()
    return response.json()  # type: ignore[no-any-return]


class IssueCommentWriteAdapter(BaseWriteToolAdapter):
    """Stage or write issue tracker comments.

    Dry-run mode validates the action contract and returns a descriptive
    receipt without contacting an issue tracker.  Live mode calls the GitHub
    API when GITHUB_TOKEN is set; otherwise returns a ``not_configured`` receipt.

    Approval requirements depend on the configured risk level of the
    parent request.  Comments are lower-blast-radius than PR creation
    but still require a receipt for audit purposes.
    """

    name = "issue.write.comment.adapter"
    supported_capabilities = ("issue.comment.write",)

    def pre_execute_check(self, action: PlanAction, request: RunbookRequest) -> list[str]:
        """Validate fields required to post an issue comment."""
        errors = super().pre_execute_check(action, request)
        issue_id = request.metadata.get("issue_id")
        if not issue_id:
            errors.append(
                "metadata.issue_id is required for issue.comment.write (e.g. '42' or 'PROJ-123')"
            )
        tracker = request.metadata.get("tracker")
        if not tracker:
            errors.append(
                "metadata.tracker is required for issue.comment.write (e.g. 'github' or 'jira')"
            )
        return errors

    def blast_radius(self, action: PlanAction, request: RunbookRequest) -> str:
        """Return scope estimate: 1 comment on a single issue."""
        issue_id = request.metadata.get("issue_id", "<issue not specified>")
        tracker = request.metadata.get("tracker", "<tracker not specified>")
        return (
            f"1 comment on issue '{issue_id}' in tracker '{tracker}' "
            f"for action '{action.action_id}'"
        )

    def rollback_hint(self, action: PlanAction, request: RunbookRequest) -> str:
        """Describe how to undo a posted issue comment."""
        issue_id = request.metadata.get("issue_id", "<issue>")
        tracker = request.metadata.get("tracker", "<tracker>")
        return (
            f"Delete the comment added to issue '{issue_id}' in "
            f"tracker '{tracker}'. Most issue trackers provide a "
            f"'Delete comment' action directly on the comment."
        )

    def execute(
        self, action: PlanAction, request: RunbookRequest, dry_run: bool
    ) -> ExecutionReceipt:
        """Return a detailed comment receipt; dry-run skips all API calls."""
        issue_id = request.metadata.get("issue_id", "<issue not specified>")
        tracker = request.metadata.get("tracker", "<tracker not specified>")

        if dry_run:
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "comment"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="dry_run_completed",
                dry_run=True,
                message=(
                    f"[DRY-RUN] Would post a comment on issue '{issue_id}' "
                    f"in tracker '{tracker}' for action '{action.action_id}'. "
                    f"No API call was made. "
                    f"Blast radius: {self.blast_radius(action, request)}. "
                    f"To undo: {self.rollback_hint(action, request)}"
                ),
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "issue_id": issue_id,
                    "tracker": tracker,
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )

        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "comment"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="not_configured",
                dry_run=False,
                message=(
                    "GITHUB_TOKEN environment variable is not set. "
                    "Set GITHUB_TOKEN to enable live issue comment posting."
                ),
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "issue_id": issue_id,
                    "tracker": tracker,
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )

        # Parse owner/repo from metadata (format: "owner/repository")
        repo = str(request.metadata.get("repo", "owner/repo"))
        parts = repo.split("/", 1)
        owner = parts[0] if len(parts) == 2 else repo
        repo_name = parts[1] if len(parts) == 2 else repo
        comment_body = str(request.metadata.get("comment_body", action.description))

        try:
            result = _post_comment_live(owner, repo_name, str(issue_id), comment_body, token)
            comment_url = str(result.get("html_url", "<url unavailable>"))
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "comment"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="completed",
                dry_run=False,
                message=(
                    f"Comment posted on issue '{issue_id}' in '{tracker}': {comment_url}"
                ),
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "issue_id": issue_id,
                    "tracker": tracker,
                    "comment_url": comment_url,
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )
        except Exception as exc:
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "comment"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="failed",
                dry_run=False,
                message=f"Issue comment posting failed for '{issue_id}': {exc}",
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "issue_id": issue_id,
                    "tracker": tracker,
                    "error": str(exc),
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )
