"""Dependency wiring."""

from __future__ import annotations

from functools import lru_cache

from runbook_guard.agents.evidence import EvidenceAgent
from runbook_guard.agents.executor import ExecutorAgent
from runbook_guard.agents.intake import IntakeAgent
from runbook_guard.agents.planner import PlannerAgent
from runbook_guard.agents.postcheck import PostcheckAgent
from runbook_guard.agents.verifier import VerifierAgent
from runbook_guard.config import Settings
from runbook_guard.core.workflow import RunbookGuardWorkflow
from runbook_guard.policies.approvals import ApprovalPolicy
from runbook_guard.policies.budgets import load_budget
from runbook_guard.policies.engine import PolicyEngine
from runbook_guard.storage.audit_store import FileAuditStore
from runbook_guard.storage.memory import InMemoryWorkflowStore
from runbook_guard.tools.read.datadog import DatadogReadAdapter
from runbook_guard.tools.read.github import GitHubReadAdapter
from runbook_guard.tools.read.jira import JiraReadAdapter
from runbook_guard.tools.read.slack import SlackReadAdapter
from runbook_guard.tools.write.github_pr import GitHubPullRequestWriteAdapter
from runbook_guard.tools.write.issue_update import IssueCommentWriteAdapter


@lru_cache
def get_settings() -> Settings:
    """Return singleton settings."""
    return Settings.from_env()


@lru_cache
def get_workflow_store() -> InMemoryWorkflowStore:
    """Return singleton workflow store."""
    return InMemoryWorkflowStore()


@lru_cache
def get_audit_store() -> FileAuditStore:
    """Return singleton audit store."""
    settings = get_settings()
    return FileAuditStore(settings.resolve_path(settings.audit_dir))


@lru_cache
def get_policy_engine() -> PolicyEngine:
    """Return configured policy engine."""
    settings = get_settings()
    budget = load_budget(settings.resolve_path(settings.policy_file))
    return PolicyEngine(budget)


@lru_cache
def get_approval_policy() -> ApprovalPolicy:
    """Return approval policy."""
    budget = get_policy_engine().budget
    return ApprovalPolicy(
        threshold=budget.approval_risk_threshold,
        require_for_writes=budget.require_approval_for_writes,
    )


@lru_cache
def get_workflow() -> RunbookGuardWorkflow:
    """Wire and return the main workflow service."""
    read_adapters = [
        GitHubReadAdapter(),
        JiraReadAdapter(),
        SlackReadAdapter(),
        DatadogReadAdapter(),
    ]
    write_adapters = [
        GitHubPullRequestWriteAdapter(),
        IssueCommentWriteAdapter(),
    ]
    return RunbookGuardWorkflow(
        intake=IntakeAgent(),
        evidence=EvidenceAgent(read_adapters),
        planner=PlannerAgent(),
        verifier=VerifierAgent(),
        executor=ExecutorAgent(write_adapters),
        postcheck=PostcheckAgent(),
        policy_engine=get_policy_engine(),
        approval_policy=get_approval_policy(),
        store=get_workflow_store(),
        audit_store=get_audit_store(),
    )
