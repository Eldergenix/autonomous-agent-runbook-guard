"""Unit tests for production credential branching in read adapters.

Covers:
- No-credential path returns synthetic EvidenceItem for each adapter.
- With-credential path calls the HTTP client and returns live EvidenceItem.
- API error path returns error EvidenceItem.
- Retry logic retries on transient failures and succeeds on third attempt.

No real network calls are made. All httpx interactions are mocked via
unittest.mock.patch.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx
import pytest

from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.tools.read.datadog import DatadogReadAdapter
from runbook_guard.tools.read.github import GitHubReadAdapter
from runbook_guard.tools.read.jira import JiraReadAdapter
from runbook_guard.tools.read.slack import SlackReadAdapter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _request(
    capability: str = "github.read",
    systems: list[str] | None = None,
) -> RunbookRequest:
    return RunbookRequest(
        title="Test runbook",
        objective="Validate live adapter branching",
        requester="test-user",
        target_systems=systems or ["svc-alpha"],
        requested_read_capabilities=[capability],
    )


def _mock_response(payload: object) -> MagicMock:
    """Return a mock httpx.Response that yields *payload* from .json()."""
    resp = MagicMock(spec=httpx.Response)
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def _assert_evidence(items: list[EvidenceItem], *, min_count: int = 1) -> None:
    assert len(items) >= min_count
    for item in items:
        assert isinstance(item, EvidenceItem)
        assert item.source
        assert item.kind
        assert item.summary


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------


class TestGitHubNoCredentials:
    def test_returns_synthetic(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        adapter = GitHubReadAdapter()
        items = adapter.collect_evidence(_request("github.read"), "github.read")
        _assert_evidence(items)
        assert all(item.source == "github.read.adapter" for item in items)
        assert any("synthetic" in item.summary for item in items)


class TestGitHubWithCredentials:
    def test_calls_api_and_returns_live_evidence(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "ghp_test_token")
        payload = {"id": 123, "full_name": "example-org/example-repo"}
        mock_resp = _mock_response(payload)

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value.__enter__.return_value = mock_client
            mock_client.get.return_value = mock_resp

            adapter = GitHubReadAdapter()
            items = adapter.collect_evidence(_request("github.read"), "github.read")

        _assert_evidence(items)
        assert items[0].source == "github.api"
        assert "live" in items[0].summary
        mock_client.get.assert_called_once()


class TestGitHubApiError:
    def test_returns_error_evidence(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "ghp_test_token")

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value.__enter__.return_value = mock_client
            mock_client.get.side_effect = httpx.ConnectError("connection refused")

            adapter = GitHubReadAdapter()
            items = adapter.collect_evidence(_request("github.read"), "github.read")

        _assert_evidence(items)
        assert items[0].source == "github.api.error"
        assert items[0].kind == "api-error"
        assert "error" in items[0].tags


# ---------------------------------------------------------------------------
# Jira
# ---------------------------------------------------------------------------


class TestJiraNoCredentials:
    def test_returns_synthetic(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("JIRA_TOKEN", raising=False)
        monkeypatch.delenv("JIRA_URL", raising=False)
        adapter = JiraReadAdapter()
        items = adapter.collect_evidence(_request("jira.read"), "jira.read")
        _assert_evidence(items, min_count=2)
        assert all(item.source == "jira.read.adapter" for item in items)
        assert any("synthetic" in item.summary for item in items)


class TestJiraWithCredentials:
    def test_calls_api_and_returns_live_evidence(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("JIRA_TOKEN", "jira_pat_test")
        monkeypatch.setenv("JIRA_URL", "https://example.atlassian.net")
        payload = {"total": 0, "issues": []}
        mock_resp = _mock_response(payload)

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value.__enter__.return_value = mock_client
            mock_client.get.return_value = mock_resp

            adapter = JiraReadAdapter()
            items = adapter.collect_evidence(_request("jira.read"), "jira.read")

        _assert_evidence(items)
        assert items[0].source == "jira.api"
        assert "live" in items[0].summary
        mock_client.get.assert_called_once()


# ---------------------------------------------------------------------------
# Slack
# ---------------------------------------------------------------------------


class TestSlackNoCredentials:
    def test_returns_synthetic(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("SLACK_TOKEN", raising=False)
        adapter = SlackReadAdapter()
        items = adapter.collect_evidence(_request("slack.read"), "slack.read")
        _assert_evidence(items, min_count=2)
        assert all(item.source == "slack.read.adapter" for item in items)
        assert any("synthetic" in item.summary for item in items)


class TestSlackWithCredentials:
    def test_calls_api_and_returns_live_evidence(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SLACK_TOKEN", "xoxb-test-token")
        payload = {"ok": True, "messages": []}
        mock_resp = _mock_response(payload)

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value.__enter__.return_value = mock_client
            mock_client.get.return_value = mock_resp

            adapter = SlackReadAdapter()
            items = adapter.collect_evidence(_request("slack.read"), "slack.read")

        _assert_evidence(items)
        assert items[0].source == "slack.api"
        assert "live" in items[0].summary
        mock_client.get.assert_called_once()


# ---------------------------------------------------------------------------
# Datadog
# ---------------------------------------------------------------------------


class TestDatadogNoCredentials:
    def test_returns_synthetic(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DATADOG_API_KEY", raising=False)
        monkeypatch.delenv("DATADOG_APP_KEY", raising=False)
        adapter = DatadogReadAdapter()
        items = adapter.collect_evidence(_request("datadog.read"), "datadog.read")
        _assert_evidence(items, min_count=2)
        assert all(item.source == "datadog.read.adapter" for item in items)
        assert any("synthetic" in item.summary for item in items)


class TestDatadogWithCredentials:
    def test_calls_api_and_returns_live_evidence(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DATADOG_API_KEY", "dd_api_key_test")
        monkeypatch.setenv("DATADOG_APP_KEY", "dd_app_key_test")
        payload = [{"id": 1, "name": "monitor-1", "overall_state": "OK"}]
        mock_resp = _mock_response(payload)

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value.__enter__.return_value = mock_client
            mock_client.get.return_value = mock_resp

            adapter = DatadogReadAdapter()
            items = adapter.collect_evidence(_request("datadog.read"), "datadog.read")

        _assert_evidence(items)
        assert items[0].source == "datadog.api"
        assert "live" in items[0].summary
        mock_client.get.assert_called_once()


# ---------------------------------------------------------------------------
# Retry behaviour
# ---------------------------------------------------------------------------


class TestRetryOnTransientFailure:
    def test_retries_twice_then_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Two transient timeouts followed by a successful response.

        Mocks httpx.Client so tenacity's @retry decorator on _fetch_live
        runs the real retry logic without hitting the network or sleeping.
        """
        monkeypatch.setenv("GITHUB_TOKEN", "ghp_retry_test")
        payload = {"id": 99, "full_name": "example-org/example-repo"}

        call_count = 0

        def _mock_get(*_args: object, **_kwargs: object) -> MagicMock:
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise httpx.TimeoutException("timeout")
            resp = MagicMock(spec=httpx.Response)
            resp.json.return_value = payload
            resp.raise_for_status.return_value = None
            return resp

        with patch("time.sleep"), patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value.__enter__.return_value = mock_client
            mock_client.get.side_effect = _mock_get

            adapter = GitHubReadAdapter()
            items = adapter.collect_evidence(_request("github.read"), "github.read")

        _assert_evidence(items)
        assert items[0].source == "github.api"
        assert call_count == 3
