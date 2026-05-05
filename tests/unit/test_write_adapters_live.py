"""Live-path tests for write adapters.

Covers:
- dry_run=True never reaches real APIs or subprocess
- live paths call the correct endpoint / command
- missing credentials return not_configured receipts
- API errors return failed receipts
- transient errors trigger tenacity retries
"""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

import httpx

from runbook_guard.core.enums import CapabilityMode
from runbook_guard.schemas.plan import PlanAction
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.tools.write.github_pr import GitHubPullRequestWriteAdapter
from runbook_guard.tools.write.issue_update import IssueCommentWriteAdapter
from runbook_guard.tools.write.kubectl_apply import KubectlApplyWriteAdapter

# ---------------------------------------------------------------------------
# Shared fixtures / helpers
# ---------------------------------------------------------------------------


def _pr_action() -> PlanAction:
    return PlanAction(
        action_id="action-pr-live-001",
        title="Create PR",
        description="Stage a pull request",
        capability="github.pull_request.create",
        mode=CapabilityMode.write,
        tool="github.write.pr.adapter",
        requires_approval=True,
    )


def _pr_request() -> RunbookRequest:
    return RunbookRequest(
        request_id="request-pr-live",
        title="Create a PR",
        objective="Stage a pull request",
        requested_write_capabilities=["github.pull_request.create"],
        metadata={
            "repo": "acme/backend",
            "pr_title": "Fix: memory leak",
            "pr_body": "Resolves the issue.",
            "head_branch": "fix/memory-leak",
            "base_branch": "main",
        },
    )


def _comment_action() -> PlanAction:
    return PlanAction(
        action_id="action-comment-live-001",
        title="Post comment",
        description="Add a status comment",
        capability="issue.comment.write",
        mode=CapabilityMode.write,
        tool="issue.write.comment.adapter",
    )


def _comment_request() -> RunbookRequest:
    return RunbookRequest(
        request_id="request-comment-live",
        title="Post an issue comment",
        objective="Add a status update",
        requested_write_capabilities=["issue.comment.write"],
        metadata={
            "issue_id": "42",
            "tracker": "github",
            "repo": "acme/backend",
            "comment_body": "Deployment complete.",
        },
    )


def _kubectl_action() -> PlanAction:
    return PlanAction(
        action_id="action-kubectl-live-001",
        title="Apply manifest",
        description="Apply Kubernetes deployment manifest",
        capability="kubectl.manifest.apply",
        mode=CapabilityMode.write,
        tool="kubectl.write.apply.adapter",
        requires_approval=True,
    )


def _kubectl_request() -> RunbookRequest:
    return RunbookRequest(
        request_id="request-kubectl-live",
        title="Apply Kubernetes manifest",
        objective="Deploy new version",
        requested_write_capabilities=["kubectl.manifest.apply"],
        metadata={
            "namespace": "production",
            "cluster": "us-east-1-prod",
            "manifest_path": "k8s/deployment.yaml",
            "resource_kind": "Deployment",
            "resource_name": "api-server",
        },
    )


def _make_httpx_response(status_code: int, json_body: dict[str, object]) -> MagicMock:
    """Build a minimal httpx.Response mock."""
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = status_code
    mock_resp.json.return_value = json_body
    if status_code >= 400:
        mock_resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            message=f"HTTP {status_code}",
            request=MagicMock(),
            response=mock_resp,
        )
    else:
        mock_resp.raise_for_status.return_value = None
    return mock_resp


# ---------------------------------------------------------------------------
# GitHubPullRequestWriteAdapter
# ---------------------------------------------------------------------------


class TestGitHubPRLive:
    def test_dry_run_never_calls_api(self) -> None:
        """dry_run=True must not invoke httpx even when GITHUB_TOKEN is present."""
        adapter = GitHubPullRequestWriteAdapter()
        with (
            patch.dict("os.environ", {"GITHUB_TOKEN": "tok-secret"}),
            patch("runbook_guard.tools.write.github_pr.httpx.post") as mock_post,
        ):
            receipt = adapter.execute(_pr_action(), _pr_request(), dry_run=True)

        mock_post.assert_not_called()
        assert receipt.dry_run is True
        assert receipt.status == "dry_run_completed"
        assert "[DRY-RUN]" in receipt.message

    def test_live_creates_pr(self) -> None:
        """dry_run=False with a valid token must POST to the GitHub pulls endpoint."""
        adapter = GitHubPullRequestWriteAdapter()
        fake_response = _make_httpx_response(
            201, {"html_url": "https://github.com/acme/backend/pull/7", "number": 7}
        )
        with patch.dict("os.environ", {"GITHUB_TOKEN": "tok-secret"}), patch(
            "runbook_guard.tools.write.github_pr.httpx.post",
            return_value=fake_response,
        ) as mock_post:
            receipt = adapter.execute(_pr_action(), _pr_request(), dry_run=False)

        mock_post.assert_called_once()
        call_args = mock_post.call_args
        assert "/repos/acme/backend/pulls" in call_args.args[0]
        assert receipt.status == "completed"
        assert "https://github.com/acme/backend/pull/7" in receipt.message
        assert receipt.metadata["pr_number"] == 7

    def test_no_credentials_returns_not_configured(self) -> None:
        """Missing GITHUB_TOKEN must return not_configured without any API call."""
        adapter = GitHubPullRequestWriteAdapter()
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("runbook_guard.tools.write.github_pr.httpx.post") as mock_post,
        ):
            receipt = adapter.execute(_pr_action(), _pr_request(), dry_run=False)

        mock_post.assert_not_called()
        assert receipt.status == "not_configured"
        assert "GITHUB_TOKEN" in receipt.message


# ---------------------------------------------------------------------------
# IssueCommentWriteAdapter
# ---------------------------------------------------------------------------


class TestIssueCommentLive:
    def test_dry_run_never_calls_api(self) -> None:
        """dry_run=True must not invoke httpx even when GITHUB_TOKEN is present."""
        adapter = IssueCommentWriteAdapter()
        with (
            patch.dict("os.environ", {"GITHUB_TOKEN": "tok-secret"}),
            patch("runbook_guard.tools.write.issue_update.httpx.post") as mock_post,
        ):
            receipt = adapter.execute(_comment_action(), _comment_request(), dry_run=True)

        mock_post.assert_not_called()
        assert receipt.dry_run is True
        assert receipt.status == "dry_run_completed"
        assert "[DRY-RUN]" in receipt.message

    def test_live_posts_comment(self) -> None:
        """dry_run=False with a valid token must POST to the issues comments endpoint."""
        adapter = IssueCommentWriteAdapter()
        fake_response = _make_httpx_response(
            201,
            {"html_url": "https://github.com/acme/backend/issues/42#issuecomment-9", "id": 9},
        )
        with patch.dict("os.environ", {"GITHUB_TOKEN": "tok-secret"}), patch(
            "runbook_guard.tools.write.issue_update.httpx.post",
            return_value=fake_response,
        ) as mock_post:
            receipt = adapter.execute(_comment_action(), _comment_request(), dry_run=False)

        mock_post.assert_called_once()
        call_args = mock_post.call_args
        assert "/repos/acme/backend/issues/42/comments" in call_args.args[0]
        assert receipt.status == "completed"
        assert "42" in receipt.message

    def test_no_credentials_returns_not_configured(self) -> None:
        """Missing GITHUB_TOKEN must return not_configured without any API call."""
        adapter = IssueCommentWriteAdapter()
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("runbook_guard.tools.write.issue_update.httpx.post") as mock_post,
        ):
            receipt = adapter.execute(_comment_action(), _comment_request(), dry_run=False)

        mock_post.assert_not_called()
        assert receipt.status == "not_configured"
        assert "GITHUB_TOKEN" in receipt.message


# ---------------------------------------------------------------------------
# KubectlApplyWriteAdapter
# ---------------------------------------------------------------------------


def _make_proc(returncode: int = 0, stdout: str = "configured", stderr: str = "") -> MagicMock:
    proc = MagicMock(spec=subprocess.CompletedProcess)
    proc.returncode = returncode
    proc.stdout = stdout
    proc.stderr = stderr
    return proc


class TestKubectlLive:
    def test_dry_run_uses_dry_run_flag(self) -> None:
        """dry_run=True with KUBECONFIG set must pass --dry-run=client to kubectl."""
        adapter = KubectlApplyWriteAdapter()
        with (
            patch.dict("os.environ", {"KUBECONFIG": "/home/user/.kube/config"}),
            patch("runbook_guard.tools.write.kubectl_apply.subprocess.run") as mock_run,
        ):
            mock_run.return_value = _make_proc()
            receipt = adapter.execute(_kubectl_action(), _kubectl_request(), dry_run=True)

        mock_run.assert_called_once()
        cmd_args = mock_run.call_args.args[0]
        assert "--dry-run=client" in cmd_args
        assert "apply" in cmd_args
        assert receipt.dry_run is True
        assert receipt.status == "dry_run_completed"

    def test_dry_run_without_kubeconfig_is_synthetic(self) -> None:
        """dry_run=True without KUBECONFIG must return synthetic receipt, no subprocess."""
        adapter = KubectlApplyWriteAdapter()
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("runbook_guard.tools.write.kubectl_apply.subprocess.run") as mock_run,
        ):
            receipt = adapter.execute(_kubectl_action(), _kubectl_request(), dry_run=True)

        mock_run.assert_not_called()
        assert receipt.dry_run is True
        assert receipt.status == "dry_run_completed"
        assert "--dry-run=client" in receipt.message
        assert "No cluster connection was made" in receipt.message

    def test_live_applies_manifest(self) -> None:
        """dry_run=False with KUBECONFIG set must call kubectl apply without --dry-run."""
        adapter = KubectlApplyWriteAdapter()
        with (
            patch.dict("os.environ", {"KUBECONFIG": "/home/user/.kube/config"}),
            patch("runbook_guard.tools.write.kubectl_apply.subprocess.run") as mock_run,
        ):
            mock_run.return_value = _make_proc(stdout="deployment.apps/api-server configured")
            receipt = adapter.execute(_kubectl_action(), _kubectl_request(), dry_run=False)

        mock_run.assert_called_once()
        cmd_args = mock_run.call_args.args[0]
        assert "--dry-run=client" not in cmd_args
        assert "apply" in cmd_args
        assert receipt.status == "completed"
        assert receipt.dry_run is False

    def test_no_kubeconfig_returns_not_configured(self) -> None:
        """Missing KUBECONFIG must return not_configured without any subprocess call."""
        adapter = KubectlApplyWriteAdapter()
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("runbook_guard.tools.write.kubectl_apply.subprocess.run") as mock_run,
        ):
            receipt = adapter.execute(_kubectl_action(), _kubectl_request(), dry_run=False)

        mock_run.assert_not_called()
        assert receipt.status == "not_configured"
        assert "KUBECONFIG" in receipt.message


# ---------------------------------------------------------------------------
# Error handling — both GitHub adapters
# ---------------------------------------------------------------------------


class TestWriteAdapterErrorHandling:
    def test_api_error_returns_failed_receipt_for_pr(self) -> None:
        """An httpx error during PR creation must yield a failed receipt, not an exception."""
        adapter = GitHubPullRequestWriteAdapter()
        with patch.dict("os.environ", {"GITHUB_TOKEN": "tok-secret"}), patch(
            "runbook_guard.tools.write.github_pr.httpx.post",
            side_effect=httpx.ConnectError("connection refused"),
        ):
            receipt = adapter.execute(_pr_action(), _pr_request(), dry_run=False)

        assert receipt.status == "failed"
        assert "failed" in receipt.message.lower()
        assert "error" in receipt.metadata

    def test_api_error_returns_failed_receipt_for_comment(self) -> None:
        """An httpx error during comment posting must yield a failed receipt."""
        adapter = IssueCommentWriteAdapter()
        with patch.dict("os.environ", {"GITHUB_TOKEN": "tok-secret"}), patch(
            "runbook_guard.tools.write.issue_update.httpx.post",
            side_effect=httpx.ConnectError("connection refused"),
        ):
            receipt = adapter.execute(_comment_action(), _comment_request(), dry_run=False)

        assert receipt.status == "failed"
        assert "error" in receipt.metadata

    def test_retry_on_transient_then_success_for_pr(self) -> None:
        """Two 503 responses followed by a 201 must succeed after retries.

        Tenacity sleep is patched to zero to avoid real wall-clock waits.
        """
        adapter = GitHubPullRequestWriteAdapter()

        resp_503 = _make_httpx_response(503, {})
        resp_200 = _make_httpx_response(
            201, {"html_url": "https://github.com/acme/backend/pull/8", "number": 8}
        )

        with (
            patch.dict("os.environ", {"GITHUB_TOKEN": "tok-secret"}),
            patch(
                "runbook_guard.tools.write.github_pr.httpx.post",
                side_effect=[resp_503, resp_503, resp_200],
            ) as mock_post,
            patch("tenacity.nap.time.sleep"),
        ):
            receipt = adapter.execute(_pr_action(), _pr_request(), dry_run=False)

        assert mock_post.call_count == 3
        assert receipt.status == "completed"
        assert receipt.metadata["pr_number"] == 8
