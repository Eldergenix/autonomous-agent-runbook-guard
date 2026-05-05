"""Approval authentication: verify approver identity before accepting approval."""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass, field
from typing import Protocol

from runbook_guard.core.errors import PolicyViolationError

_UNVERIFIED_HASH = ""


class ApproverIdentity(Protocol):
    """Protocol for verifiable approver identity."""

    @property
    def username(self) -> str:
        """Return the approver's username."""
        ...

    @property
    def is_verified(self) -> bool:
        """Return True when the approver's identity has been cryptographically verified."""
        ...


@dataclass(frozen=True)
class TokenApproverIdentity:
    """Approver identity verified via API token."""

    username: str
    token_hash: str
    is_verified: bool = False

    @classmethod
    def from_token(
        cls, username: str, token: str, expected_hash: str
    ) -> TokenApproverIdentity:
        """Construct identity by comparing the token's SHA-256 hash against expected_hash.

        Uses a constant-time comparison to mitigate timing attacks.
        """
        actual_hash = hashlib.sha256(token.encode()).hexdigest()
        verified = hmac.compare_digest(actual_hash, expected_hash)
        return cls(username=username, token_hash=actual_hash, is_verified=verified)


@dataclass
class ApprovalAuthenticator:
    """Authenticates approvers against a configured token registry.

    When ``require_authentication`` is False (the default), callers are trusted
    on their username alone and authentication becomes advisory.  When it is
    True, every ``authenticate`` call must succeed against the token registry or
    a ``PolicyViolationError`` is raised.
    """

    # Map of username -> SHA-256 hex digest of their approval token.
    _token_registry: dict[str, str] = field(default_factory=dict)
    require_authentication: bool = False

    @classmethod
    def from_env(cls) -> ApprovalAuthenticator:
        """Load configuration from environment variables.

        ``RUNBOOK_GUARD_APPROVAL_TOKENS`` must be a comma-separated list of
        ``user:sha256-hex`` pairs, e.g.::

            alice:abc123...,bob:def456...

        ``RUNBOOK_GUARD_REQUIRE_APPROVAL_AUTH`` must be the string ``"true"``
        (case-insensitive) to enable enforcement.
        """
        raw = os.environ.get("RUNBOOK_GUARD_APPROVAL_TOKENS", "")
        registry: dict[str, str] = {}
        for pair in raw.split(","):
            pair = pair.strip()
            if ":" in pair:
                user, token_hash = pair.split(":", 1)
                registry[user.strip()] = token_hash.strip()
        require = (
            os.environ.get("RUNBOOK_GUARD_REQUIRE_APPROVAL_AUTH", "").lower() == "true"
        )
        return cls(_token_registry=registry, require_authentication=require)

    def authenticate(self, username: str, token: str) -> TokenApproverIdentity:
        """Authenticate an approver by verifying their token.

        When no registry is configured or ``require_authentication`` is False,
        the call succeeds without token verification and returns an identity
        with ``is_verified`` reflecting whether auth was actually required.

        Raises:
            PolicyViolationError: If ``require_authentication`` is True and
                the token is invalid or the user is not in the registry.
        """
        if not self._token_registry:
            # No registry configured — trust the username.
            return TokenApproverIdentity(
                username=username,
                token_hash=_UNVERIFIED_HASH,
                is_verified=not self.require_authentication,
            )

        expected_hash = self._token_registry.get(username)
        if expected_hash is None:
            if self.require_authentication:
                raise PolicyViolationError(
                    f"approver '{username}' is not in the approval registry"
                )
            return TokenApproverIdentity(
                username=username, token_hash=_UNVERIFIED_HASH, is_verified=False
            )

        identity = TokenApproverIdentity.from_token(username, token, expected_hash)
        if not identity.is_verified and self.require_authentication:
            raise PolicyViolationError(
                f"invalid approval token for '{username}'"
            )
        return identity

    def register_approver(self, username: str, token: str) -> str:
        """Register a new approver and return the SHA-256 hex digest for storage.

        The raw token is never stored; only its hash is retained.
        """
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        self._token_registry[username] = token_hash
        return token_hash
