"""Write adapter tests.

Covers:
- dry-run receipts for all write adapters
- blast_radius() returns a non-empty string
- rollback_hint() returns a non-empty string
- pre_execute_check() catches missing required fields
- WriteAdapterRegistry register / get_adapter / list_adapters
- No network calls; all adapters operate in synthetic scaffold mode
"""

from __future__ import annotations

import pytest

from runbook_guard.core.enums import CapabilityMode
from runbook_guard.schemas.plan import PlanAction
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.tools.base import BaseWriteToolAdapter
from runbook_guard.tools.write.github_pr import GitHubPullRequestWriteAdapter
from runbook_guard.tools.write.issue_update import IssueCommentWriteAdapter
from runbook_guard.tools.write.kubectl_apply import KubectlApplyWriteAdapter
from runbook_guard.tools.write.registry import AdapterNotFoundError, WriteAdapterRegistry

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pr_action() -> PlanAction:
    return PlanAction(
        action_id="action-pr-001",
        title="Create PR",
        description="Stage a pull request for code review",
        capability="github.pull_request.create",
        mode=CapabilityMode.write,
        tool="github.write.pr.adapter",
        requires_approval=True,
    )


def _pr_request(*, with_repo: bool = True) -> RunbookRequest:
    meta = {"repo": "acme/backend"} if with_repo else {}
    return RunbookRequest(
        request_id="request-pr-test",
        title="Create a PR",
        objective="Stage a pull request",
        requested_write_capabilities=["github.pull_request.create"],
        metadata=meta,
    )


def _comment_action() -> PlanAction:
    return PlanAction(
        action_id="action-comment-001",
        title="Post comment",
        description="Add a status comment to an issue",
        capability="issue.comment.write",
        mode=CapabilityMode.write,
        tool="issue.write.comment.adapter",
    )


def _comment_request(*, with_fields: bool = True) -> RunbookRequest:
    meta = {"issue_id": "42", "tracker": "github"} if with_fields else {}
    return RunbookRequest(
        request_id="request-comment-test",
        title="Post an issue comment",
        objective="Add a status update comment",
        requested_write_capabilities=["issue.comment.write"],
        metadata=meta,
    )


def _kubectl_action() -> PlanAction:
    return PlanAction(
        action_id="action-kubectl-001",
        title="Apply manifest",
        description="Apply Kubernetes deployment manifest",
        capability="kubectl.manifest.apply",
        mode=CapabilityMode.write,
        tool="kubectl.write.apply.adapter",
        requires_approval=True,
    )


def _kubectl_request(*, with_fields: bool = True) -> RunbookRequest:
    meta = (
        {
            "namespace": "production",
            "cluster": "us-east-1-prod",
            "manifest_path": "k8s/deployment.yaml",
            "resource_kind": "Deployment",
            "resource_name": "api-server",
        }
        if with_fields
        else {}
    )
    return RunbookRequest(
        request_id="request-kubectl-test",
        title="Apply Kubernetes manifest",
        objective="Deploy new version to production cluster",
        requested_write_capabilities=["kubectl.manifest.apply"],
        metadata=meta,
    )


# ---------------------------------------------------------------------------
# BaseWriteToolAdapter
# ---------------------------------------------------------------------------


class TestBaseWriteToolAdapter:
    def test_supports_returns_false_for_unknown_capability(self) -> None:
        adapter = BaseWriteToolAdapter()
        assert adapter.supports("unknown.capability") is False

    def test_pre_execute_check_passes_with_valid_inputs(self) -> None:
        adapter = BaseWriteToolAdapter()
        errors = adapter.pre_execute_check(_pr_action(), _pr_request())
        assert errors == []

    def test_blast_radius_returns_string(self) -> None:
        adapter = BaseWriteToolAdapter()
        result = adapter.blast_radius(_pr_action(), _pr_request())
        assert isinstance(result, str)
        assert len(result) > 0

    def test_rollback_hint_returns_string(self) -> None:
        adapter = BaseWriteToolAdapter()
        result = adapter.rollback_hint(_pr_action(), _pr_request())
        assert isinstance(result, str)
        assert len(result) > 0

    def test_execute_dry_run_returns_receipt(self) -> None:
        adapter = BaseWriteToolAdapter()
        receipt = adapter.execute(_pr_action(), _pr_request(), dry_run=True)
        assert receipt.dry_run is True
        assert receipt.status == "dry_run_completed"
        assert receipt.mode == CapabilityMode.write
        assert "blast_radius" in receipt.metadata
        assert "rollback_hint" in receipt.metadata

    def test_execute_live_returns_receipt(self) -> None:
        adapter = BaseWriteToolAdapter()
        receipt = adapter.execute(_pr_action(), _pr_request(), dry_run=False)
        assert receipt.dry_run is False
        assert receipt.status == "completed"


# ---------------------------------------------------------------------------
# GitHubPullRequestWriteAdapter
# ---------------------------------------------------------------------------


class TestGitHubPullRequestWriteAdapter:
    def setup_method(self) -> None:
        self.adapter = GitHubPullRequestWriteAdapter()

    def test_supports_correct_capability(self) -> None:
        assert self.adapter.supports("github.pull_request.create") is True
        assert self.adapter.supports("issue.comment.write") is False

    def test_pre_execute_check_passes_with_repo(self) -> None:
        errors = self.adapter.pre_execute_check(_pr_action(), _pr_request())
        assert errors == []

    def test_pre_execute_check_fails_without_repo(self) -> None:
        errors = self.adapter.pre_execute_check(_pr_action(), _pr_request(with_repo=False))
        assert any("metadata.repo" in e for e in errors)

    def test_blast_radius_mentions_repo(self) -> None:
        result = self.adapter.blast_radius(_pr_action(), _pr_request())
        assert "acme/backend" in result
        assert "pull request" in result

    def test_rollback_hint_mentions_repo_and_branch(self) -> None:
        result = self.adapter.rollback_hint(_pr_action(), _pr_request())
        assert "acme/backend" in result
        assert "Close" in result or "delete" in result.lower()

    def test_dry_run_receipt_has_no_github_call(self) -> None:
        receipt = self.adapter.execute(_pr_action(), _pr_request(), dry_run=True)
        assert receipt.dry_run is True
        assert receipt.status == "dry_run_completed"
        assert "[DRY-RUN]" in receipt.message
        assert receipt.metadata["repo"] == "acme/backend"

    def test_dry_run_receipt_includes_blast_radius(self) -> None:
        receipt = self.adapter.execute(_pr_action(), _pr_request(), dry_run=True)
        assert "blast_radius" in receipt.metadata
        assert "acme/backend" in receipt.metadata["blast_radius"]

    def test_dry_run_receipt_includes_rollback_hint(self) -> None:
        receipt = self.adapter.execute(_pr_action(), _pr_request(), dry_run=True)
        assert "rollback_hint" in receipt.metadata
        assert len(receipt.metadata["rollback_hint"]) > 0

    def test_live_receipt_without_token_returns_not_configured(self) -> None:
        """Without GITHUB_TOKEN the adapter returns not_configured, never a scaffold 'completed'."""
        from unittest.mock import patch
        with patch.dict("os.environ", {}, clear=True):
            receipt = self.adapter.execute(_pr_action(), _pr_request(), dry_run=False)
        assert receipt.status == "not_configured"
        assert receipt.dry_run is False

    def test_receipt_mode_is_write(self) -> None:
        receipt = self.adapter.execute(_pr_action(), _pr_request(), dry_run=True)
        assert receipt.mode == CapabilityMode.write


# ---------------------------------------------------------------------------
# IssueCommentWriteAdapter
# ---------------------------------------------------------------------------


class TestIssueCommentWriteAdapter:
    def setup_method(self) -> None:
        self.adapter = IssueCommentWriteAdapter()

    def test_supports_correct_capability(self) -> None:
        assert self.adapter.supports("issue.comment.write") is True
        assert self.adapter.supports("github.pull_request.create") is False

    def test_pre_execute_check_passes_with_all_fields(self) -> None:
        errors = self.adapter.pre_execute_check(_comment_action(), _comment_request())
        assert errors == []

    def test_pre_execute_check_fails_without_issue_id(self) -> None:
        req = RunbookRequest(
            request_id="request-bad",
            title="Bad",
            objective="Missing issue_id",
            metadata={"tracker": "github"},
        )
        errors = self.adapter.pre_execute_check(_comment_action(), req)
        assert any("metadata.issue_id" in e for e in errors)

    def test_pre_execute_check_fails_without_tracker(self) -> None:
        req = RunbookRequest(
            request_id="request-bad",
            title="Bad",
            objective="Missing tracker",
            metadata={"issue_id": "99"},
        )
        errors = self.adapter.pre_execute_check(_comment_action(), req)
        assert any("metadata.tracker" in e for e in errors)

    def test_blast_radius_mentions_issue_and_tracker(self) -> None:
        result = self.adapter.blast_radius(_comment_action(), _comment_request())
        assert "42" in result
        assert "github" in result

    def test_rollback_hint_mentions_delete(self) -> None:
        result = self.adapter.rollback_hint(_comment_action(), _comment_request())
        assert "Delete" in result or "delete" in result.lower()
        assert "42" in result

    def test_dry_run_receipt_contains_dry_run_marker(self) -> None:
        receipt = self.adapter.execute(_comment_action(), _comment_request(), dry_run=True)
        assert receipt.dry_run is True
        assert "[DRY-RUN]" in receipt.message
        assert receipt.metadata["issue_id"] == "42"

    def test_live_receipt_without_token_returns_not_configured(self) -> None:
        """Without GITHUB_TOKEN the adapter returns not_configured, never a scaffold 'completed'."""
        from unittest.mock import patch
        with patch.dict("os.environ", {}, clear=True):
            receipt = self.adapter.execute(_comment_action(), _comment_request(), dry_run=False)
        assert receipt.status == "not_configured"

    def test_receipt_mode_is_write(self) -> None:
        receipt = self.adapter.execute(_comment_action(), _comment_request(), dry_run=True)
        assert receipt.mode == CapabilityMode.write


# ---------------------------------------------------------------------------
# KubectlApplyWriteAdapter
# ---------------------------------------------------------------------------


class TestKubectlApplyWriteAdapter:
    def setup_method(self) -> None:
        self.adapter = KubectlApplyWriteAdapter()

    def test_supports_correct_capability(self) -> None:
        assert self.adapter.supports("kubectl.manifest.apply") is True
        assert self.adapter.supports("github.pull_request.create") is False

    def test_pre_execute_check_passes_with_all_fields(self) -> None:
        errors = self.adapter.pre_execute_check(_kubectl_action(), _kubectl_request())
        assert errors == []

    def test_pre_execute_check_fails_without_namespace(self) -> None:
        req = RunbookRequest(
            request_id="request-bad",
            title="Bad",
            objective="Missing namespace",
            metadata={"manifest_path": "k8s/deploy.yaml"},
        )
        errors = self.adapter.pre_execute_check(_kubectl_action(), req)
        assert any("metadata.namespace" in e for e in errors)

    def test_pre_execute_check_fails_without_manifest(self) -> None:
        req = RunbookRequest(
            request_id="request-bad",
            title="Bad",
            objective="Missing manifest",
            metadata={"namespace": "default"},
        )
        errors = self.adapter.pre_execute_check(_kubectl_action(), req)
        assert any("manifest" in e.lower() for e in errors)

    def test_blast_radius_mentions_namespace_and_cluster(self) -> None:
        result = self.adapter.blast_radius(_kubectl_action(), _kubectl_request())
        assert "production" in result
        assert "us-east-1-prod" in result

    def test_rollback_hint_mentions_kubectl_rollout(self) -> None:
        result = self.adapter.rollback_hint(_kubectl_action(), _kubectl_request())
        assert "kubectl rollout undo" in result
        assert "production" in result

    def test_dry_run_receipt_simulates_dry_run_flag(self) -> None:
        receipt = self.adapter.execute(_kubectl_action(), _kubectl_request(), dry_run=True)
        assert receipt.dry_run is True
        assert "[DRY-RUN]" in receipt.message
        assert "--dry-run=client" in receipt.message
        assert receipt.metadata["namespace"] == "production"

    def test_dry_run_receipt_no_cluster_connection(self) -> None:
        receipt = self.adapter.execute(_kubectl_action(), _kubectl_request(), dry_run=True)
        assert "No cluster connection was made" in receipt.message

    def test_live_receipt_without_kubeconfig_returns_not_configured(self) -> None:
        """Without KUBECONFIG the adapter returns not_configured, never a scaffold 'completed'."""
        from unittest.mock import patch
        with patch.dict("os.environ", {}, clear=True):
            receipt = self.adapter.execute(_kubectl_action(), _kubectl_request(), dry_run=False)
        assert receipt.status == "not_configured"
        assert receipt.dry_run is False

    def test_receipt_mode_is_write(self) -> None:
        receipt = self.adapter.execute(_kubectl_action(), _kubectl_request(), dry_run=True)
        assert receipt.mode == CapabilityMode.write

    def test_receipt_includes_blast_radius_and_rollback_hint(self) -> None:
        receipt = self.adapter.execute(_kubectl_action(), _kubectl_request(), dry_run=True)
        assert "blast_radius" in receipt.metadata
        assert "rollback_hint" in receipt.metadata


# ---------------------------------------------------------------------------
# WriteAdapterRegistry
# ---------------------------------------------------------------------------


class TestWriteAdapterRegistry:
    def setup_method(self) -> None:
        self.registry = WriteAdapterRegistry()

    def test_register_and_list(self) -> None:
        pr = GitHubPullRequestWriteAdapter()
        self.registry.register(pr)
        adapters = self.registry.list_adapters()
        assert len(adapters) == 1
        assert adapters[0].name == pr.name

    def test_get_adapter_by_capability(self) -> None:
        self.registry.register(GitHubPullRequestWriteAdapter())
        adapter = self.registry.get_adapter("github.pull_request.create")
        assert adapter.name == "github.write.pr.adapter"

    def test_get_adapter_raises_when_not_found(self) -> None:
        with pytest.raises(AdapterNotFoundError, match=r"unsupported\.capability"):
            self.registry.get_adapter("unsupported.capability")

    def test_register_multiple_adapters(self) -> None:
        self.registry.register(GitHubPullRequestWriteAdapter())
        self.registry.register(IssueCommentWriteAdapter())
        self.registry.register(KubectlApplyWriteAdapter())
        assert len(self.registry.list_adapters()) == 3

    def test_each_adapter_resolves_by_capability(self) -> None:
        self.registry.register(GitHubPullRequestWriteAdapter())
        self.registry.register(IssueCommentWriteAdapter())
        self.registry.register(KubectlApplyWriteAdapter())
        assert (
            self.registry.get_adapter("github.pull_request.create").name
            == "github.write.pr.adapter"
        )
        assert (
            self.registry.get_adapter("issue.comment.write").name == "issue.write.comment.adapter"
        )
        assert (
            self.registry.get_adapter("kubectl.manifest.apply").name
            == "kubectl.write.apply.adapter"
        )

    def test_reregister_overwrites_adapter(self) -> None:
        adapter_a = GitHubPullRequestWriteAdapter()
        adapter_b = GitHubPullRequestWriteAdapter()
        self.registry.register(adapter_a)
        self.registry.register(adapter_b)
        assert len(self.registry.list_adapters()) == 1

    def test_list_returns_empty_when_no_adapters_registered(self) -> None:
        assert self.registry.list_adapters() == []
