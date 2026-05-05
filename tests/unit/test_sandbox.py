"""Unit tests for the sandbox runner package.

Covers:
- SandboxConfig field validation and defaults
- SandboxResult field presence and defaults
- BaseSandboxRunner.validate_command allow/deny logic
- DockerSandboxRunner dry-run and synthetic-ok results
- DockerSandboxRunner nested-container denial
- E2BSandboxRunner dry-run and synthetic-ok results
- LocalSandboxRunner dry-run (no real subprocess)
- Resource limit propagation into SandboxResult
- Blank-command rejection

No Docker API calls, no E2B API calls, and no real subprocesses are
spawned in any test (LocalSandboxRunner is only tested in dry_run=True
mode or via a controllable stub).
"""

from __future__ import annotations

import pytest

from runbook_guard.sandbox import (
    CommandDeniedError,
    DockerSandboxRunner,
    E2BSandboxRunner,
    LocalSandboxRunner,
    SandboxConfig,
    SandboxResult,
)
from runbook_guard.sandbox.base import BaseSandboxRunner

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _MinimalRunner(BaseSandboxRunner):
    """Concrete subclass used to exercise base-class logic."""

    name = "sandbox.minimal"

    def _execute(self, command: str) -> SandboxResult:
        return SandboxResult(
            runner=self.name,
            status="ok",
            output=f"ran: {command}",
            exit_code=0,
            duration_ms=1,
        )


# ---------------------------------------------------------------------------
# SandboxConfig
# ---------------------------------------------------------------------------


class TestSandboxConfig:
    def test_default_values(self) -> None:
        cfg = SandboxConfig()
        assert cfg.timeout_seconds == 30
        assert cfg.max_memory_mb == 256
        assert cfg.max_cpu_percent == 50.0
        assert cfg.allowed_commands == []

    def test_default_denied_contains_rm(self) -> None:
        cfg = SandboxConfig()
        assert "rm" in cfg.denied_commands

    def test_custom_timeout(self) -> None:
        cfg = SandboxConfig(timeout_seconds=120)
        assert cfg.timeout_seconds == 120

    def test_timeout_lower_bound(self) -> None:
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            SandboxConfig(timeout_seconds=0)

    def test_timeout_upper_bound(self) -> None:
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            SandboxConfig(timeout_seconds=9999)

    def test_memory_lower_bound(self) -> None:
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            SandboxConfig(max_memory_mb=8)

    def test_config_is_immutable(self) -> None:
        from pydantic import ValidationError

        cfg = SandboxConfig()
        with pytest.raises(ValidationError):
            cfg.timeout_seconds = 99

    def test_allowed_commands_list(self) -> None:
        cfg = SandboxConfig(allowed_commands=["echo", "ls"])
        assert "echo" in cfg.allowed_commands

    def test_custom_denied_commands(self) -> None:
        cfg = SandboxConfig(denied_commands=["curl"])
        assert "curl" in cfg.denied_commands


# ---------------------------------------------------------------------------
# SandboxResult
# ---------------------------------------------------------------------------


class TestSandboxResult:
    def test_required_fields(self) -> None:
        r = SandboxResult(runner="x", status="ok", output="")
        assert r.runner == "x"
        assert r.status == "ok"

    def test_defaults(self) -> None:
        r = SandboxResult(runner="x", status="ok", output="out")
        assert r.exit_code is None
        assert r.duration_ms is None
        assert r.timed_out is False
        assert r.resource_limits == {}

    def test_sandbox_id_generated(self) -> None:
        r = SandboxResult(runner="x", status="ok", output="")
        assert r.sandbox_id.startswith("sbx-")
        assert len(r.sandbox_id) > 4

    def test_sandbox_id_unique(self) -> None:
        r1 = SandboxResult(runner="x", status="ok", output="")
        r2 = SandboxResult(runner="x", status="ok", output="")
        assert r1.sandbox_id != r2.sandbox_id

    def test_resource_limits_field(self) -> None:
        limits = {"cpu": 50.0, "memory_mb": 256}
        r = SandboxResult(runner="x", status="ok", output="", resource_limits=limits)
        assert r.resource_limits["cpu"] == 50.0


# ---------------------------------------------------------------------------
# BaseSandboxRunner (via _MinimalRunner)
# ---------------------------------------------------------------------------


class TestValidateCommand:
    def test_denied_command_raises(self) -> None:
        runner = _MinimalRunner()
        with pytest.raises(CommandDeniedError, match="rm"):
            runner.validate_command("rm -rf /")

    def test_allowed_command_passes(self) -> None:
        runner = _MinimalRunner()
        runner.validate_command("echo hello")  # should not raise

    def test_empty_command_raises_value_error(self) -> None:
        runner = _MinimalRunner()
        with pytest.raises(ValueError):
            runner.validate_command("   ")

    def test_allow_list_blocks_unlisted(self) -> None:
        cfg = SandboxConfig(allowed_commands=["echo"])
        runner = _MinimalRunner(config=cfg)
        with pytest.raises(CommandDeniedError, match="curl"):
            runner.validate_command("curl https://example.com")

    def test_allow_list_permits_listed(self) -> None:
        cfg = SandboxConfig(allowed_commands=["echo"])
        runner = _MinimalRunner(config=cfg)
        runner.validate_command("echo hi")  # should not raise

    def test_allow_list_case_insensitive(self) -> None:
        cfg = SandboxConfig(allowed_commands=["ECHO"])
        runner = _MinimalRunner(config=cfg)
        runner.validate_command("echo hi")  # lower-case token matches

    def test_deny_list_case_insensitive(self) -> None:
        cfg = SandboxConfig(denied_commands=["RM"])
        runner = _MinimalRunner(config=cfg)
        with pytest.raises(CommandDeniedError):
            runner.validate_command("rm -rf /")

    def test_deny_list_does_not_match_prefix(self) -> None:
        """'rmdir' should not be caught by a deny entry for 'rm'."""
        runner = _MinimalRunner()
        # rmdir is not in the default deny list; should pass
        runner.validate_command("rmdir /tmp/testdir")

    def test_custom_denied_command(self) -> None:
        cfg = SandboxConfig(denied_commands=["curl"])
        runner = _MinimalRunner(config=cfg)
        with pytest.raises(CommandDeniedError, match="curl"):
            runner.validate_command("curl http://evil.example")

    def test_run_delegates_to_execute(self) -> None:
        runner = _MinimalRunner()
        result = runner.run("echo hello")
        assert result.status == "ok"
        assert "echo hello" in result.output

    def test_run_raises_on_denied(self) -> None:
        runner = _MinimalRunner()
        with pytest.raises(CommandDeniedError):
            runner.run("rm -rf /")


# ---------------------------------------------------------------------------
# DockerSandboxRunner
# ---------------------------------------------------------------------------


class TestDockerSandboxRunner:
    def test_default_is_dry_run(self) -> None:
        runner = DockerSandboxRunner()
        assert runner.dry_run is True

    def test_dry_run_result_status(self) -> None:
        runner = DockerSandboxRunner()
        result = runner.run("echo hello")
        assert result.status == "dry_run"

    def test_dry_run_output_contains_docker(self) -> None:
        runner = DockerSandboxRunner()
        result = runner.run("echo hello")
        assert "docker run" in result.output
        assert "echo hello" in result.output

    def test_dry_run_exit_code_is_none(self) -> None:
        runner = DockerSandboxRunner()
        result = runner.run("echo hello")
        assert result.exit_code is None

    def test_non_dry_run_synthetic_ok(self) -> None:
        runner = DockerSandboxRunner(dry_run=False)
        result = runner.run("echo hello")
        assert result.status == "synthetic_ok"
        assert result.exit_code == 0

    def test_resource_limits_present(self) -> None:
        cfg = SandboxConfig(max_memory_mb=512, max_cpu_percent=25.0, timeout_seconds=60)
        runner = DockerSandboxRunner(config=cfg)
        result = runner.run("echo hello")
        assert result.resource_limits["memory_mb"] == 512
        assert result.resource_limits["cpu"] == 25.0
        assert result.resource_limits["timeout_seconds"] == 60

    def test_custom_image_in_output(self) -> None:
        runner = DockerSandboxRunner(image="ubuntu:22.04")
        result = runner.run("echo hello")
        assert "ubuntu:22.04" in result.output

    def test_network_mode_in_output(self) -> None:
        runner = DockerSandboxRunner(network_mode="host")
        result = runner.run("echo hello")
        assert "host" in result.output

    def test_nested_docker_denied(self) -> None:
        runner = DockerSandboxRunner()
        with pytest.raises(CommandDeniedError, match="docker"):
            runner.run("docker run alpine")

    def test_nested_podman_denied(self) -> None:
        runner = DockerSandboxRunner()
        with pytest.raises(CommandDeniedError, match="podman"):
            runner.run("podman run alpine")

    def test_denied_command_still_blocked(self) -> None:
        runner = DockerSandboxRunner()
        with pytest.raises(CommandDeniedError):
            runner.run("rm -rf /")

    def test_duration_ms_present(self) -> None:
        runner = DockerSandboxRunner()
        result = runner.run("echo hi")
        assert result.duration_ms is not None
        assert result.duration_ms >= 0

    def test_runner_name(self) -> None:
        runner = DockerSandboxRunner()
        result = runner.run("echo hi")
        assert result.runner == "sandbox.docker"


# ---------------------------------------------------------------------------
# E2BSandboxRunner
# ---------------------------------------------------------------------------


class TestE2BSandboxRunner:
    def test_default_is_dry_run(self) -> None:
        runner = E2BSandboxRunner()
        assert runner.dry_run is True

    def test_dry_run_result_status(self) -> None:
        runner = E2BSandboxRunner()
        result = runner.run("echo hello")
        assert result.status == "dry_run"

    def test_dry_run_output_contains_e2b(self) -> None:
        runner = E2BSandboxRunner()
        result = runner.run("echo hello")
        assert "E2B" in result.output
        assert "echo hello" in result.output

    def test_dry_run_exit_code_is_none(self) -> None:
        runner = E2BSandboxRunner()
        result = runner.run("echo hello")
        assert result.exit_code is None

    def test_non_dry_run_synthetic_ok(self) -> None:
        runner = E2BSandboxRunner(dry_run=False)
        result = runner.run("echo hello")
        assert result.status == "synthetic_ok"
        assert result.exit_code == 0

    def test_custom_template_in_output(self) -> None:
        runner = E2BSandboxRunner(template="python3")
        result = runner.run("echo hello")
        assert "python3" in result.output

    def test_sandbox_id_in_output_when_provided(self) -> None:
        runner = E2BSandboxRunner(sandbox_id="sbx-abc123")
        result = runner.run("echo hello")
        assert "sbx-abc123" in result.output

    def test_resource_limits_present(self) -> None:
        cfg = SandboxConfig(max_memory_mb=128, timeout_seconds=45)
        runner = E2BSandboxRunner(config=cfg)
        result = runner.run("echo hello")
        assert result.resource_limits["memory_mb"] == 128
        assert result.resource_limits["timeout_seconds"] == 45

    def test_denied_command_blocked(self) -> None:
        runner = E2BSandboxRunner()
        with pytest.raises(CommandDeniedError):
            runner.run("rm -rf /")

    def test_runner_name(self) -> None:
        runner = E2BSandboxRunner()
        result = runner.run("echo hi")
        assert result.runner == "sandbox.e2b"

    def test_duration_ms_present(self) -> None:
        runner = E2BSandboxRunner()
        result = runner.run("echo hi")
        assert result.duration_ms is not None
        assert result.duration_ms >= 0


# ---------------------------------------------------------------------------
# LocalSandboxRunner (dry-run mode only - no real subprocess)
# ---------------------------------------------------------------------------


class TestLocalSandboxRunner:
    def test_default_is_dry_run(self) -> None:
        runner = LocalSandboxRunner()
        assert runner.dry_run is True

    def test_dry_run_status(self) -> None:
        runner = LocalSandboxRunner()
        result = runner.run("echo hello")
        assert result.status == "dry_run"

    def test_dry_run_output_mentions_command(self) -> None:
        runner = LocalSandboxRunner()
        result = runner.run("echo hello")
        assert "echo hello" in result.output

    def test_dry_run_exit_code_is_none(self) -> None:
        runner = LocalSandboxRunner()
        result = runner.run("echo hello")
        assert result.exit_code is None

    def test_dry_run_duration_ms_is_zero(self) -> None:
        runner = LocalSandboxRunner()
        result = runner.run("echo hello")
        assert result.duration_ms == 0

    def test_resource_limits_in_dry_run(self) -> None:
        cfg = SandboxConfig(max_memory_mb=64, timeout_seconds=10)
        runner = LocalSandboxRunner(config=cfg)
        result = runner.run("echo hello")
        assert result.resource_limits["memory_mb"] == 64
        assert result.resource_limits["timeout_seconds"] == 10

    def test_denied_command_blocked_in_dry_run(self) -> None:
        runner = LocalSandboxRunner()
        with pytest.raises(CommandDeniedError):
            runner.run("rm -rf /")

    def test_allow_list_respected_in_dry_run(self) -> None:
        cfg = SandboxConfig(allowed_commands=["echo"])
        runner = LocalSandboxRunner(config=cfg)
        with pytest.raises(CommandDeniedError):
            runner.run("curl http://example.com")

    def test_runner_name(self) -> None:
        runner = LocalSandboxRunner()
        result = runner.run("echo hi")
        assert result.runner == "sandbox.local"

    def test_empty_command_raises_value_error(self) -> None:
        runner = LocalSandboxRunner()
        with pytest.raises(ValueError):
            runner.run("  ")
