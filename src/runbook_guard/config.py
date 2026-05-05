"""Runtime settings."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Settings(BaseModel):
    """Application settings loaded from environment variables."""

    app_name: str = "runbook-guard"
    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = 8080
    log_level: str = "INFO"
    default_dry_run: bool = True
    audit_dir: Path = Field(default_factory=lambda: Path("artifacts/audits"))
    policy_file: Path = Field(default_factory=lambda: Path("configs/policies/policy.example.toml"))
    capability_budgets_file: Path = Field(
        default_factory=lambda: Path("configs/policies/capability-budgets.example.toml")
    )
    approvals_file: Path = Field(
        default_factory=lambda: Path("configs/policies/approvals.example.toml")
    )
    enable_otel: bool = False

    @classmethod
    def from_env(cls) -> Settings:
        """Build settings from process environment."""
        return cls(
            environment=os.getenv("RUNBOOK_GUARD_ENV", "development"),
            host=os.getenv("RUNBOOK_GUARD_HOST", "127.0.0.1"),
            port=int(os.getenv("RUNBOOK_GUARD_PORT", "8080")),
            log_level=os.getenv("RUNBOOK_GUARD_LOG_LEVEL", "INFO"),
            default_dry_run=_as_bool(
                os.getenv("RUNBOOK_GUARD_DEFAULT_DRY_RUN"),
                True,
            ),
            audit_dir=Path(os.getenv("RUNBOOK_GUARD_AUDIT_DIR", "artifacts/audits")),
            policy_file=Path(
                os.getenv(
                    "RUNBOOK_GUARD_POLICY_FILE",
                    "configs/policies/policy.example.toml",
                )
            ),
            capability_budgets_file=Path(
                os.getenv(
                    "RUNBOOK_GUARD_CAPABILITY_BUDGETS_FILE",
                    "configs/policies/capability-budgets.example.toml",
                )
            ),
            approvals_file=Path(
                os.getenv(
                    "RUNBOOK_GUARD_APPROVALS_FILE",
                    "configs/policies/approvals.example.toml",
                )
            ),
            enable_otel=_as_bool(os.getenv("RUNBOOK_GUARD_ENABLE_OTEL"), False),
        )

    @property
    def project_root(self) -> Path:
        """Return the repository root path."""
        return Path(__file__).resolve().parents[2]

    def resolve_path(self, path: Path) -> Path:
        """Resolve repository-relative paths against the project root."""
        return path if path.is_absolute() else self.project_root / path
