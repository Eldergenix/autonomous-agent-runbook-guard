"""Unit tests for runbook_guard.utils.signing.

Covers:
- compute_content_hash: determinism and sensitivity
- sign_content: keyed vs. keyless behaviour
- verify_signature: valid, tampered, and wrong-key cases
- compute_chain_hash: determinism and linking
- sign_dict / verify_dict_signature: canonical ordering
- ExecutionReceipt: new signature fields and backward compat
- AuditBundle: new hash-chain fields and backward compat
"""

from __future__ import annotations

from runbook_guard.core.enums import ApprovalStatus, CapabilityMode, RiskLevel, WorkflowStatus
from runbook_guard.schemas.audit import AuditBundle
from runbook_guard.schemas.evidence import EvidenceItem
from runbook_guard.schemas.plan import ChangePlan, PlanAction
from runbook_guard.schemas.receipt import ApprovalReceipt, ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.utils.signing import (
    compute_chain_hash,
    compute_content_hash,
    sign_content,
    sign_dict,
    verify_dict_signature,
    verify_signature,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_KEY = "test-signing-key-abc123"
_ALT_KEY = "different-signing-key-xyz"


def _minimal_request() -> RunbookRequest:
    return RunbookRequest(
        request_id="req-sign-test",
        title="Signing test request",
        objective="Exercise signing utilities",
        requested_read_capabilities=["github.read"],
    )


def _minimal_plan() -> ChangePlan:
    return ChangePlan(
        plan_id="plan-sign-test",
        summary="minimal signing plan",
        risk_level=RiskLevel.low,
        actions=[
            PlanAction(
                action_id="plan-sign-test-action-1",
                title="Read step",
                description="Read-only",
                capability="github.read",
                mode=CapabilityMode.read,
                tool="github.read",
            )
        ],
    )


def _minimal_approval() -> ApprovalReceipt:
    return ApprovalReceipt(status=ApprovalStatus.not_required)


def _minimal_bundle(workflow_id: str = "wf-sign") -> AuditBundle:
    return AuditBundle(
        audit_id=f"audit-{workflow_id}",
        workflow_id=workflow_id,
        status=WorkflowStatus.verified,
        request=_minimal_request(),
        plan=_minimal_plan(),
        approval=_minimal_approval(),
        summary="Signing test bundle.",
        evidence=[
            EvidenceItem(
                kind="request-summary",
                source="intake.synthetic",
                summary="Test evidence",
                detail="Detail",
                tags=["signing"],
            )
        ],
    )


# ---------------------------------------------------------------------------
# compute_content_hash
# ---------------------------------------------------------------------------


class TestComputeContentHash:
    def test_deterministic(self) -> None:
        """Same input always produces the same hash."""
        data = "the quick brown fox"
        assert compute_content_hash(data) == compute_content_hash(data)

    def test_different_inputs_produce_different_hashes(self) -> None:
        """Distinct inputs produce distinct hashes."""
        assert compute_content_hash("hello") != compute_content_hash("world")

    def test_returns_64_char_hex_string(self) -> None:
        """SHA-256 output is always 64 lowercase hex characters."""
        result = compute_content_hash("any string")
        assert len(result) == 64
        assert all(c in "0123456789abcdef" for c in result)


# ---------------------------------------------------------------------------
# sign_content
# ---------------------------------------------------------------------------


class TestSignContent:
    def test_sign_with_key_returns_nonempty_string(self) -> None:
        """Signing with an explicit key yields a non-empty hex digest."""
        sig = sign_content("payload", key=_KEY)
        assert sig != ""
        assert len(sig) == 64

    def test_sign_without_key_returns_empty_string(self) -> None:
        """When no key is configured and none provided, return empty string."""
        # Force empty key by passing key="" which falls through to _SIGNING_KEY="".
        # We patch by passing an empty string explicitly.
        sig = sign_content("payload", key="")
        assert sig == ""

    def test_sign_is_deterministic(self) -> None:
        """Signing the same data with the same key twice yields the same result."""
        assert sign_content("data", key=_KEY) == sign_content("data", key=_KEY)

    def test_sign_differs_for_different_data(self) -> None:
        """Different data produces different signatures with the same key."""
        assert sign_content("aaa", key=_KEY) != sign_content("bbb", key=_KEY)


# ---------------------------------------------------------------------------
# verify_signature
# ---------------------------------------------------------------------------


class TestVerifySignature:
    def test_valid_signature_returns_true(self) -> None:
        """Sign then verify with the same key returns True."""
        data = "important payload"
        sig = sign_content(data, key=_KEY)
        assert verify_signature(data, sig, key=_KEY) is True

    def test_tampered_data_returns_false(self) -> None:
        """Verification fails when the data has been altered after signing."""
        data = "original data"
        sig = sign_content(data, key=_KEY)
        assert verify_signature("tampered data", sig, key=_KEY) is False

    def test_wrong_key_returns_false(self) -> None:
        """Verification fails when a different key is used."""
        data = "sensitive content"
        sig = sign_content(data, key=_KEY)
        assert verify_signature(data, sig, key=_ALT_KEY) is False

    def test_empty_signature_returns_false(self) -> None:
        """An empty signature string always returns False."""
        assert verify_signature("data", "", key=_KEY) is False

    def test_no_key_returns_false(self) -> None:
        """Without a key, verification always returns False."""
        sig = sign_content("payload", key=_KEY)
        assert verify_signature("payload", sig, key="") is False


# ---------------------------------------------------------------------------
# compute_chain_hash
# ---------------------------------------------------------------------------


class TestComputeChainHash:
    def test_deterministic(self) -> None:
        """Same inputs always produce the same chain hash."""
        h1 = compute_chain_hash("current-hash", "previous-hash")
        h2 = compute_chain_hash("current-hash", "previous-hash")
        assert h1 == h2

    def test_links_two_bundles(self) -> None:
        """Chain hash differs when current or previous hash changes."""
        h_a = compute_chain_hash("hash-A", "hash-0")
        h_b = compute_chain_hash("hash-B", "hash-0")
        assert h_a != h_b

    def test_order_matters(self) -> None:
        """Swapping current and previous yields a different chain hash."""
        h1 = compute_chain_hash("current", "previous")
        h2 = compute_chain_hash("previous", "current")
        assert h1 != h2

    def test_empty_previous_hash_works(self) -> None:
        """A chain starting from an empty previous hash is well-defined."""
        result = compute_chain_hash("first-bundle-hash", "")
        assert result != "" and len(result) == 64


# ---------------------------------------------------------------------------
# sign_dict / verify_dict_signature
# ---------------------------------------------------------------------------


class TestSignDict:
    def test_sign_dict_returns_nonempty_for_keyed(self) -> None:
        """sign_dict with a key returns a non-empty signature."""
        data = {"action": "deploy", "env": "prod"}
        sig = sign_dict(data, key=_KEY)
        assert sig != ""

    def test_canonical_order_independence(self) -> None:
        """Dicts with the same keys in different insertion orders produce the same sig."""
        d1 = {"b": 2, "a": 1}
        d2 = {"a": 1, "b": 2}
        assert sign_dict(d1, key=_KEY) == sign_dict(d2, key=_KEY)

    def test_verify_dict_signature_valid(self) -> None:
        """Sign a dict then verify it returns True."""
        data = {"step": "plan", "risk": "low"}
        sig = sign_dict(data, key=_KEY)
        assert verify_dict_signature(data, sig, key=_KEY) is True

    def test_verify_dict_signature_tampered(self) -> None:
        """Verification fails after the dict is mutated."""
        data = {"step": "plan", "risk": "low"}
        sig = sign_dict(data, key=_KEY)
        tampered = {**data, "risk": "critical"}
        assert verify_dict_signature(tampered, sig, key=_KEY) is False

    def test_sign_dict_no_key_returns_empty(self) -> None:
        """sign_dict with no key configured returns empty string."""
        assert sign_dict({"x": 1}, key="") == ""


# ---------------------------------------------------------------------------
# ExecutionReceipt — new signature fields
# ---------------------------------------------------------------------------


class TestExecutionReceiptSignatureFields:
    def test_receipt_accepts_content_hash_and_signature(self) -> None:
        """ExecutionReceipt can be created with explicit content_hash and signature."""
        receipt = ExecutionReceipt(
            receipt_id="receipt-sig-1",
            action_id="action-sig-1",
            tool="github.read",
            mode=CapabilityMode.read,
            status="ok",
            dry_run=True,
            message="Read OK.",
            content_hash="abc123",
            signature="defsig",
        )
        assert receipt.content_hash == "abc123"
        assert receipt.signature == "defsig"

    def test_backward_compat_receipt_defaults_to_empty_strings(self) -> None:
        """Creating ExecutionReceipt without new fields produces empty-string defaults."""
        receipt = ExecutionReceipt(
            receipt_id="receipt-compat-1",
            action_id="action-compat-1",
            tool="github.read",
            mode=CapabilityMode.read,
            status="ok",
            dry_run=True,
            message="Compat check.",
        )
        assert receipt.content_hash == ""
        assert receipt.signature == ""

    def test_receipt_roundtrips_new_fields(self) -> None:
        """New fields survive model_dump / model_validate round-trip."""
        receipt = ExecutionReceipt(
            receipt_id="receipt-rt-1",
            action_id="action-rt-1",
            tool="github.read",
            mode=CapabilityMode.read,
            status="ok",
            dry_run=False,
            message="Roundtrip.",
            content_hash="aabbcc",
            signature="xxyyzz",
        )
        data = receipt.model_dump(mode="json")
        reloaded = ExecutionReceipt.model_validate(data)
        assert reloaded.content_hash == "aabbcc"
        assert reloaded.signature == "xxyyzz"


# ---------------------------------------------------------------------------
# AuditBundle — new hash chain fields
# ---------------------------------------------------------------------------


class TestAuditBundleChainFields:
    def test_bundle_accepts_all_chain_fields(self) -> None:
        """AuditBundle can be created with all four new hash/sig fields."""
        bundle = _minimal_bundle("wf-chain-1")
        bundle = bundle.model_copy(
            update={
                "content_hash": "hash-of-content",
                "signature": "hmac-of-bundle",
                "previous_audit_hash": "hash-of-prev",
                "chain_hash": "chained-hash",
            }
        )
        assert bundle.content_hash == "hash-of-content"
        assert bundle.signature == "hmac-of-bundle"
        assert bundle.previous_audit_hash == "hash-of-prev"
        assert bundle.chain_hash == "chained-hash"

    def test_backward_compat_audit_defaults_to_empty_strings(self) -> None:
        """Creating AuditBundle without new fields yields empty-string defaults."""
        bundle = _minimal_bundle("wf-compat")
        assert bundle.content_hash == ""
        assert bundle.signature == ""
        assert bundle.previous_audit_hash == ""
        assert bundle.chain_hash == ""

    def test_bundle_roundtrips_chain_fields(self) -> None:
        """Hash-chain fields survive model_dump / model_validate round-trip."""
        bundle = _minimal_bundle("wf-rt")
        bundle = bundle.model_copy(
            update={
                "content_hash": "ch-abc",
                "signature": "sig-abc",
                "previous_audit_hash": "prev-abc",
                "chain_hash": "chain-abc",
            }
        )
        data = bundle.model_dump(mode="json")
        reloaded = AuditBundle.model_validate(data)
        assert reloaded.content_hash == "ch-abc"
        assert reloaded.signature == "sig-abc"
        assert reloaded.previous_audit_hash == "prev-abc"
        assert reloaded.chain_hash == "chain-abc"
