"""Offline eval runner for smoke cases.

Usage: python evals/tasks/eval_runner.py
Exit: 0 all pass, 1 any failure. No network calls.
"""

from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from runbook_guard.agents.evidence import EvidenceAgent  # noqa: E402
from runbook_guard.agents.executor import ExecutorAgent  # noqa: E402
from runbook_guard.agents.intake import IntakeAgent  # noqa: E402
from runbook_guard.agents.planner import PlannerAgent  # noqa: E402
from runbook_guard.agents.postcheck import PostcheckAgent  # noqa: E402
from runbook_guard.agents.verifier import VerifierAgent  # noqa: E402
from runbook_guard.core.errors import PolicyViolationError  # noqa: E402
from runbook_guard.core.workflow import RunbookGuardWorkflow  # noqa: E402
from runbook_guard.policies.approvals import ApprovalPolicy  # noqa: E402
from runbook_guard.policies.budgets import default_budget  # noqa: E402
from runbook_guard.policies.engine import PolicyEngine  # noqa: E402
from runbook_guard.schemas.request import RunbookRequest  # noqa: E402
from runbook_guard.storage.audit_store import FileAuditStore  # noqa: E402
from runbook_guard.storage.memory import InMemoryWorkflowStore  # noqa: E402
from runbook_guard.tools.read.datadog import DatadogReadAdapter  # noqa: E402
from runbook_guard.tools.read.github import GitHubReadAdapter  # noqa: E402
from runbook_guard.tools.read.jira import JiraReadAdapter  # noqa: E402
from runbook_guard.tools.read.slack import SlackReadAdapter  # noqa: E402
from runbook_guard.tools.write.github_pr import GitHubPullRequestWriteAdapter  # noqa: E402
from runbook_guard.tools.write.issue_update import IssueCommentWriteAdapter  # noqa: E402

SMOKE_CASES = ROOT / "evals" / "datasets" / "smoke_cases.jsonl"
_VIOLATION = "policy_violation"


@dataclass
class CaseResult:
    """Outcome for one eval case."""

    case_id: str
    description: str
    passed: bool
    actual: str
    expected: str
    notes: list[str] = field(default_factory=list)


def _workflow(audit_dir: Path) -> RunbookGuardWorkflow:
    budget = default_budget()
    return RunbookGuardWorkflow(
        intake=IntakeAgent(),
        evidence=EvidenceAgent(
            [GitHubReadAdapter(), JiraReadAdapter(), SlackReadAdapter(), DatadogReadAdapter()]
        ),
        planner=PlannerAgent(),
        verifier=VerifierAgent(),
        executor=ExecutorAgent([GitHubPullRequestWriteAdapter(), IssueCommentWriteAdapter()]),
        postcheck=PostcheckAgent(),
        policy_engine=PolicyEngine(budget),
        approval_policy=ApprovalPolicy(
            threshold=budget.approval_risk_threshold,
            require_for_writes=budget.require_approval_for_writes,
        ),
        store=InMemoryWorkflowStore(),
        audit_store=FileAuditStore(audit_dir),
    )


def _run(case: dict[str, Any], audit_dir: Path) -> CaseResult:
    cid = case["case_id"]
    desc = case.get("description", "")
    expected = case["expected_status"]
    data = {**case["input"], "request_id": f"{case['input']['request_id']}-eval"}
    notes: list[str] = []

    try:
        req = RunbookRequest(**data)
    except Exception as exc:  # broad catch intentional: any parse failure is a case error
        return CaseResult(cid, desc, False, "parse_error", expected, [str(exc)])

    wf = _workflow(audit_dir)

    if expected == _VIOLATION:
        try:
            wf.plan_request(req)
            return CaseResult(
                cid,
                desc,
                False,
                "planned",
                expected,
                ["Expected PolicyViolationError but planning succeeded."],
            )
        except PolicyViolationError as exc:
            return CaseResult(cid, desc, True, _VIOLATION, expected, [str(exc)])

    if expected in ("approval_required", "planned"):
        state = wf.plan_request(req)
        actual = state.status.value
        ok = actual == expected
        if not ok:
            notes.append(f"Got {actual!r}.")
        return CaseResult(cid, desc, ok, actual, expected, notes)

    # verified path: plan + execute with approval
    state, bundle = wf.execute_request(req, approved=True, approver="eval-runner")
    actual = state.status.value
    ok = actual == expected
    if not ok:
        notes.append(f"Got {actual!r}.")
    if case.get("expected_receipts_dry_run"):
        bad = [r for r in state.execution_receipts if r.mode == "write" and not r.dry_run]
        if bad:
            ok = False
            notes.append(f"{len(bad)} write receipt(s) missing dry_run=True.")
    if bundle is None:
        ok = False
        notes.append("No audit bundle written.")
    return CaseResult(cid, desc, ok, actual, expected, notes)


def _report(results: list[CaseResult]) -> bool:
    passed = sum(1 for r in results if r.passed)
    total = len(results)
    print(f"\n{'=' * 56}")
    print(f"Eval Runner — {total} cases, {passed} passed, {total - passed} failed")
    print(f"{'=' * 56}")
    for r in results:
        icon = "PASS" if r.passed else "FAIL"
        print(f"  [{icon}] {r.case_id}  expected={r.expected!r} actual={r.actual!r}")
        for note in r.notes:
            print(f"         note: {note}")
    print(f"{'=' * 56}\n")
    return passed == total


def main() -> None:
    """Entry point."""
    if not SMOKE_CASES.exists():
        print(f"ERROR: {SMOKE_CASES} not found", file=sys.stderr)
        sys.exit(1)
    cases = [
        json.loads(line)
        for line in SMOKE_CASES.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    with tempfile.TemporaryDirectory() as tmp:
        audit_dir = Path(tmp) / "audits"
        audit_dir.mkdir()
        results = [_run(c, audit_dir) for c in cases]
    sys.exit(0 if _report(results) else 1)


if __name__ == "__main__":
    main()
