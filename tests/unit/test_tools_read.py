"""Unit tests for the tools-read deliverable.

Covers:
- Each adapter returns valid EvidenceItem instances.
- Each adapter health_check passes.
- ReadAdapterRegistry lookup and capability listing.
- default_registry factory populates expected capabilities.
- MCP seam builds specs and handlers return serialisable data.
- Config validation leaves adapters in synthetic mode when keys are absent.
- collect() delegates to collect_evidence().
"""

from __future__ import annotations

import pytest

from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.tools.base import HealthStatus, RetryConfig
from runbook_guard.tools.mcp_seam import MCPToolSpec, build_mcp_tool_spec
from runbook_guard.tools.read.datadog import DatadogReadAdapter
from runbook_guard.tools.read.github import GitHubReadAdapter
from runbook_guard.tools.read.jira import JiraReadAdapter
from runbook_guard.tools.read.registry import ReadAdapterRegistry, default_registry
from runbook_guard.tools.read.slack import SlackReadAdapter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _request(
    capability: str,
    systems: list[str] | None = None,
    requester: str = "test-user",
) -> RunbookRequest:
    return RunbookRequest(
        title="Test runbook",
        objective="Validate evidence collection",
        requester=requester,
        target_systems=systems or ["svc-alpha"],
        requested_read_capabilities=[capability],
    )


def _assert_evidence_items(items: list[EvidenceItem], source: str) -> None:
    assert len(items) >= 1, "Expected at least one EvidenceItem"
    for item in items:
        assert isinstance(item, EvidenceItem)
        assert item.source == source
        assert item.kind
        assert item.summary


# ---------------------------------------------------------------------------
# GitHub adapter
# ---------------------------------------------------------------------------


class TestGitHubReadAdapter:
    @pytest.fixture(autouse=True)
    def _clear_github_token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def test_returns_evidence_items(self) -> None:
        adapter = GitHubReadAdapter()
        items = adapter.collect_evidence(_request("github.read"), "github.read")
        _assert_evidence_items(items, "github.read.adapter")

    def test_ci_read_returns_extra_item(self) -> None:
        adapter = GitHubReadAdapter()
        items = adapter.collect_evidence(_request("ci.read"), "ci.read")
        kinds = [i.kind for i in items]
        assert "ci-status" in kinds

    def test_tags_include_capability(self) -> None:
        adapter = GitHubReadAdapter()
        items = adapter.collect_evidence(_request("docs.read"), "docs.read")
        assert any("docs.read" in (i.tags or []) for i in items)

    def test_supports_declared_capabilities(self) -> None:
        adapter = GitHubReadAdapter()
        for cap in ("github.read", "docs.read", "ci.read"):
            assert adapter.supports(cap)

    def test_does_not_support_unknown_capability(self) -> None:
        assert not GitHubReadAdapter().supports("slack.read")

    def test_health_check_returns_healthy(self) -> None:
        status = GitHubReadAdapter().health_check()
        assert isinstance(status, HealthStatus)
        assert status.healthy is True
        assert status.adapter == "github.read.adapter"

    def test_collect_delegates_to_collect_evidence(self) -> None:
        adapter = GitHubReadAdapter()
        req = _request("github.read")
        result = adapter.collect(req, "github.read")
        assert len(result) > 0
        assert result[0].source == "github.read.adapter"

    def test_config_org_reflected_in_summary(self) -> None:
        adapter = GitHubReadAdapter(config={"org": "myorg", "repo": "myrepo"})
        items = adapter.collect_evidence(_request("github.read"), "github.read")
        assert any("myorg" in i.summary for i in items)


# ---------------------------------------------------------------------------
# Datadog adapter
# ---------------------------------------------------------------------------


class TestDatadogReadAdapter:
    def test_returns_evidence_items(self) -> None:
        adapter = DatadogReadAdapter()
        items = adapter.collect_evidence(_request("datadog.read"), "datadog.read")
        _assert_evidence_items(items, "datadog.read.adapter")

    def test_synthetic_mode_set_without_credentials(self) -> None:
        adapter = DatadogReadAdapter()
        assert adapter.config.get("_synthetic_mode") is True

    def test_no_synthetic_mode_when_credentials_present(self) -> None:
        adapter = DatadogReadAdapter(config={"api_key": "k", "app_key": "a"})
        assert "_synthetic_mode" not in adapter.config

    def test_slo_status_item_present(self) -> None:
        adapter = DatadogReadAdapter()
        items = adapter.collect_evidence(_request("datadog.read"), "datadog.read")
        kinds = [i.kind for i in items]
        assert "slo-status" in kinds

    def test_tags_include_target_systems(self) -> None:
        adapter = DatadogReadAdapter()
        items = adapter.collect_evidence(_request("datadog.read", ["payment-svc"]), "datadog.read")
        tags = {t for i in items for t in i.tags}
        assert "payment-svc" in tags

    def test_health_check_returns_healthy(self) -> None:
        assert DatadogReadAdapter().health_check().healthy is True


# ---------------------------------------------------------------------------
# Slack adapter
# ---------------------------------------------------------------------------


class TestSlackReadAdapter:
    def test_returns_evidence_items(self) -> None:
        adapter = SlackReadAdapter()
        items = adapter.collect_evidence(_request("slack.read"), "slack.read")
        _assert_evidence_items(items, "slack.read.adapter")

    def test_synthetic_mode_set_without_token(self) -> None:
        assert SlackReadAdapter().config.get("_synthetic_mode") is True

    def test_on_call_context_item_present(self) -> None:
        adapter = SlackReadAdapter()
        items = adapter.collect_evidence(_request("slack.read"), "slack.read")
        assert any(i.kind == "on-call-context" for i in items)

    def test_channel_config_reflected_in_summary(self) -> None:
        adapter = SlackReadAdapter(config={"incident_channel": "#p1-incidents"})
        items = adapter.collect_evidence(_request("slack.read"), "slack.read")
        assert any("#p1-incidents" in i.summary for i in items)

    def test_health_check_returns_healthy(self) -> None:
        assert SlackReadAdapter().health_check().healthy is True


# ---------------------------------------------------------------------------
# Jira adapter
# ---------------------------------------------------------------------------


class TestJiraReadAdapter:
    def test_returns_evidence_items(self) -> None:
        adapter = JiraReadAdapter()
        items = adapter.collect_evidence(_request("jira.read"), "jira.read")
        _assert_evidence_items(items, "jira.read.adapter")

    def test_synthetic_mode_set_without_credentials(self) -> None:
        assert JiraReadAdapter().config.get("_synthetic_mode") is True

    def test_change_request_item_present(self) -> None:
        adapter = JiraReadAdapter()
        items = adapter.collect_evidence(_request("jira.read"), "jira.read")
        assert any(i.kind == "change-request" for i in items)

    def test_project_key_config_reflected(self) -> None:
        adapter = JiraReadAdapter(config={"project_key": "PLAT"})
        items = adapter.collect_evidence(_request("jira.read"), "jira.read")
        assert any("PLAT" in i.summary for i in items)

    def test_health_check_returns_healthy(self) -> None:
        assert JiraReadAdapter().health_check().healthy is True


# ---------------------------------------------------------------------------
# RetryConfig
# ---------------------------------------------------------------------------


class TestRetryConfig:
    def test_defaults(self) -> None:
        rc = RetryConfig()
        assert rc.max_retries == 3
        assert rc.timeout == 30.0

    def test_custom_values(self) -> None:
        rc = RetryConfig(max_retries=5, timeout=10.0)
        assert rc.max_retries == 5
        assert rc.timeout == 10.0

    def test_adapter_stores_retry_config(self) -> None:
        rc = RetryConfig(max_retries=1)
        adapter = GitHubReadAdapter(retry_config=rc)
        assert adapter.retry_config.max_retries == 1


# ---------------------------------------------------------------------------
# ReadAdapterRegistry
# ---------------------------------------------------------------------------


class TestReadAdapterRegistry:
    def test_register_and_get_adapter(self) -> None:
        reg = ReadAdapterRegistry()
        adapter = GitHubReadAdapter()
        reg.register(adapter)
        assert reg.get_adapter("github.read") is adapter

    def test_get_adapter_returns_none_for_unknown(self) -> None:
        reg = ReadAdapterRegistry()
        assert reg.get_adapter("unknown.capability") is None

    def test_idempotent_registration(self) -> None:
        reg = ReadAdapterRegistry()
        adapter = GitHubReadAdapter()
        reg.register(adapter)
        reg.register(adapter)
        assert len(reg.adapters()) == 1

    def test_list_capabilities_sorted(self) -> None:
        reg = ReadAdapterRegistry()
        reg.register(GitHubReadAdapter())
        reg.register(DatadogReadAdapter())
        caps = reg.list_capabilities()
        assert caps == sorted(caps)
        assert "github.read" in caps
        assert "datadog.read" in caps

    def test_adapters_returns_copy(self) -> None:
        reg = ReadAdapterRegistry()
        reg.register(GitHubReadAdapter())
        copy = reg.adapters()
        copy.clear()
        assert len(reg.adapters()) == 1


class TestDefaultRegistry:
    def test_default_registry_covers_expected_capabilities(self) -> None:
        reg = default_registry()
        for cap in (
            "github.read",
            "ci.read",
            "docs.read",
            "datadog.read",
            "slack.read",
            "jira.read",
        ):
            assert reg.get_adapter(cap) is not None, f"No adapter for {cap}"

    def test_default_registry_config_forwarded(self) -> None:
        reg = default_registry(config={"org": "testorg"})
        adapter = reg.get_adapter("github.read")
        assert adapter is not None
        assert adapter.config.get("org") == "testorg"


# ---------------------------------------------------------------------------
# MCP seam
# ---------------------------------------------------------------------------


class TestMCPSeam:
    def test_build_mcp_tool_spec_returns_list(self) -> None:
        reg = default_registry()
        specs = build_mcp_tool_spec(reg)
        assert len(specs) >= 1
        assert all(isinstance(s, MCPToolSpec) for s in specs)

    def test_spec_names_use_underscores(self) -> None:
        reg = default_registry()
        specs = build_mcp_tool_spec(reg)
        for spec in specs:
            assert "." not in spec.name

    def test_spec_as_dict_is_serialisable(self) -> None:
        reg = default_registry()
        for spec in build_mcp_tool_spec(reg):
            d = spec.as_dict()
            assert "name" in d and "description" in d and "capability" in d

    def test_handler_returns_evidence_dicts(self) -> None:
        reg = default_registry()
        specs = build_mcp_tool_spec(reg)
        github_spec = next(s for s in specs if s.capability == "github.read")
        result = github_spec.handler("Validate deploy gate", "MCP request", "mcp")
        assert isinstance(result, list)
        assert len(result) >= 1
        assert "source" in result[0]

    def test_handler_unknown_capability_returns_error(self) -> None:
        empty_reg = ReadAdapterRegistry()
        from runbook_guard.tools.mcp_seam import _make_handler

        handler = _make_handler(empty_reg, "nonexistent.cap")
        result = handler("some objective", "MCP request", "mcp")
        assert result[0].get("error") is not None
