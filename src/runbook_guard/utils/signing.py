"""HMAC-SHA256 signing for receipts and audit bundles.

Provides lightweight, stdlib-only signing primitives.  All functions are pure
and side-effect-free.  A signing key is read from the environment variable
``RUNBOOK_GUARD_SIGNING_KEY`` at import time; callers may also supply a key
directly to override the environment value.

When no key is configured the sign functions return an empty string and the
verify functions return ``False``, so unsigned deployments continue to work
without raising errors.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from typing import Any

_SIGNING_KEY: str = os.environ.get("RUNBOOK_GUARD_SIGNING_KEY", "")


def compute_content_hash(data: str) -> str:
    """Return the SHA-256 hex digest of *data*.

    The hash is computed over the UTF-8 encoded bytes of the string.  The
    result is a 64-character lowercase hex string and is deterministic for
    identical inputs.

    Args:
        data: Arbitrary text to hash.

    Returns:
        Hex-encoded SHA-256 digest.
    """
    return hashlib.sha256(data.encode()).hexdigest()


def sign_content(data: str, key: str | None = None) -> str:
    """Return an HMAC-SHA256 signature of *data*.

    Uses *key* when provided; otherwise falls back to the module-level
    ``_SIGNING_KEY`` sourced from the environment.  Returns an empty string
    when no key is available so that callers can treat an empty signature as
    "unsigned" without raising.

    Args:
        data: The plaintext string to sign.
        key: Optional explicit signing key.  Overrides the environment value.

    Returns:
        Hex-encoded HMAC-SHA256 digest, or ``""`` if no key is configured.
    """
    signing_key = key or _SIGNING_KEY
    if not signing_key:
        return ""
    return hmac.new(signing_key.encode(), data.encode(), hashlib.sha256).hexdigest()


def verify_signature(data: str, signature: str, key: str | None = None) -> bool:
    """Verify an HMAC-SHA256 *signature* against *data*.

    Returns ``False`` when no key is configured or the signature is empty,
    rather than raising.  Uses :func:`hmac.compare_digest` to avoid
    timing-based side-channel attacks.

    Args:
        data: The original plaintext that was signed.
        signature: The hex-encoded HMAC digest to check.
        key: Optional explicit signing key.  Overrides the environment value.

    Returns:
        ``True`` if the signature is valid; ``False`` otherwise.
    """
    signing_key = key or _SIGNING_KEY
    if not signing_key or not signature:
        return False
    expected = hmac.new(signing_key.encode(), data.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def compute_chain_hash(current_hash: str, previous_hash: str) -> str:
    """Return SHA-256(previous_hash + current_hash).

    Produces a tamper-evident link between consecutive audit bundles.  The
    result changes whenever either input changes, so altering any bundle in
    the chain invalidates all subsequent chain hashes.

    Args:
        current_hash: Content hash of the bundle being linked.
        previous_hash: Chain hash (or content hash) of the preceding bundle.
            Pass an empty string for the first bundle in a chain.

    Returns:
        Hex-encoded SHA-256 digest of the concatenated hashes.
    """
    return hashlib.sha256((previous_hash + current_hash).encode()).hexdigest()


def sign_dict(data: dict[str, Any], key: str | None = None) -> str:
    """Sign a dict by serializing it to canonical JSON and then signing.

    Produces a stable signature regardless of the insertion order of keys in
    *data* by always sorting keys before serialization.  Non-JSON-serializable
    values are converted via :func:`str`.

    Args:
        data: The mapping to sign.
        key: Optional explicit signing key.  Overrides the environment value.

    Returns:
        Hex-encoded HMAC-SHA256 digest, or ``""`` if no key is configured.
    """
    canonical = json.dumps(data, sort_keys=True, default=str)
    return sign_content(canonical, key)


def verify_dict_signature(
    data: dict[str, Any], signature: str, key: str | None = None
) -> bool:
    """Verify the HMAC-SHA256 *signature* of a dict.

    Reconstructs the canonical JSON representation of *data* and delegates to
    :func:`verify_signature`.

    Args:
        data: The mapping whose signature should be verified.
        signature: The hex-encoded HMAC digest to check.
        key: Optional explicit signing key.  Overrides the environment value.

    Returns:
        ``True`` if the signature is valid; ``False`` otherwise.
    """
    canonical = json.dumps(data, sort_keys=True, default=str)
    return verify_signature(canonical, signature, key)
