"""Kubernetes manifest write adapter."""

from __future__ import annotations

import os
import subprocess  # nosec B404

from runbook_guard.schemas.plan import PlanAction
from runbook_guard.schemas.receipt import ExecutionReceipt
from runbook_guard.schemas.request import RunbookRequest
from runbook_guard.utils.ids import make_child_id

from ..base import BaseWriteToolAdapter


def _kubectl_apply_live(
    manifest_path: str,
    namespace: str,
    kubeconfig: str,
) -> subprocess.CompletedProcess[str]:
    """Run kubectl apply against a real cluster.

    Uses a 60-second timeout to prevent indefinite hangs.
    """
    cmd = [
        "kubectl",
        "apply",
        "-f",
        manifest_path,
        "--namespace",
        namespace,
        f"--kubeconfig={kubeconfig}",
    ]
    return subprocess.run(  # noqa: S603  # nosec B603
        cmd,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _kubectl_dry_run(
    manifest_path: str,
    namespace: str,
    kubeconfig: str,
) -> subprocess.CompletedProcess[str]:
    """Run kubectl apply --dry-run=client.

    Never applies changes to the cluster.
    """
    cmd = [
        "kubectl",
        "apply",
        "-f",
        manifest_path,
        "--namespace",
        namespace,
        "--dry-run=client",
        f"--kubeconfig={kubeconfig}",
    ]
    return subprocess.run(  # noqa: S603  # nosec B603
        cmd,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


class KubectlApplyWriteAdapter(BaseWriteToolAdapter):
    """Apply Kubernetes manifests via kubectl.

    Dry-run mode uses ``kubectl apply --dry-run=client`` semantics and
    returns a receipt without touching the cluster state.  Live mode calls
    ``kubectl apply`` when KUBECONFIG is set; otherwise returns a
    ``not_configured`` receipt.

    Approval is required because manifest application may restart
    workloads, change resource quotas, or alter RBAC rules.
    """

    name = "kubectl.write.apply.adapter"
    supported_capabilities = ("kubectl.manifest.apply",)

    def pre_execute_check(self, action: PlanAction, request: RunbookRequest) -> list[str]:
        """Validate fields required to apply a Kubernetes manifest."""
        errors = super().pre_execute_check(action, request)
        namespace = request.metadata.get("namespace")
        if not namespace:
            errors.append(
                "metadata.namespace is required for kubectl.manifest.apply "
                "(e.g. 'default' or 'production')"
            )
        manifest = request.metadata.get("manifest_path") or request.metadata.get("manifest_inline")
        if not manifest:
            errors.append(
                "metadata.manifest_path or metadata.manifest_inline is required "
                "for kubectl.manifest.apply"
            )
        return errors

    def blast_radius(self, action: PlanAction, request: RunbookRequest) -> str:
        """Return scope estimate: affected namespace and resource kind."""
        namespace = request.metadata.get("namespace", "<namespace not specified>")
        resource_kind = request.metadata.get("resource_kind", "resource(s)")
        cluster = request.metadata.get("cluster", "<cluster not specified>")
        return (
            f"1 or more {resource_kind} in namespace '{namespace}' "
            f"on cluster '{cluster}' for action '{action.action_id}'"
        )

    def rollback_hint(self, action: PlanAction, request: RunbookRequest) -> str:
        """Describe how to roll back an applied manifest."""
        namespace = request.metadata.get("namespace", "<namespace>")
        resource_kind = request.metadata.get("resource_kind", "deployment")
        resource_name = request.metadata.get("resource_name", "<name>")
        return (
            f"Roll back with: kubectl rollout undo {resource_kind}/{resource_name} "
            f"-n {namespace}. "
            f"Or restore from the previous manifest version in version control and "
            f"re-apply: kubectl apply -f <previous-manifest> -n {namespace}"
        )

    def execute(
        self, action: PlanAction, request: RunbookRequest, dry_run: bool
    ) -> ExecutionReceipt:
        """Return a kubectl receipt; dry-run uses --dry-run=client flag."""
        namespace = request.metadata.get("namespace", "<namespace not specified>")
        cluster = request.metadata.get("cluster", "<cluster not specified>")
        manifest_path = request.metadata.get("manifest_path", "<inline manifest>")
        kubeconfig = os.environ.get("KUBECONFIG", "")

        if dry_run:
            if not kubeconfig:
                # No kubeconfig: return synthetic dry-run receipt (no subprocess)
                return ExecutionReceipt(
                    receipt_id=make_child_id("receipt", action.action_id, "kubectl-apply"),
                    action_id=action.action_id,
                    tool=self.name,
                    mode=self.mode,
                    status="dry_run_completed",
                    dry_run=True,
                    message=(
                        f"[DRY-RUN] Would execute: kubectl apply -f {manifest_path} "
                        f"-n {namespace} --dry-run=client (cluster: {cluster}). "
                        f"No cluster connection was made. "
                        f"Blast radius: {self.blast_radius(action, request)}. "
                        f"To undo: {self.rollback_hint(action, request)}"
                    ),
                    metadata={
                        "capability": action.capability,
                        "request_id": request.request_id,
                        "namespace": namespace,
                        "cluster": cluster,
                        "manifest_path": manifest_path,
                        "blast_radius": self.blast_radius(action, request),
                        "rollback_hint": self.rollback_hint(action, request),
                    },
                )
            try:
                proc = _kubectl_dry_run(str(manifest_path), str(namespace), kubeconfig)
                output = proc.stdout or proc.stderr or ""
                return ExecutionReceipt(
                    receipt_id=make_child_id("receipt", action.action_id, "kubectl-apply"),
                    action_id=action.action_id,
                    tool=self.name,
                    mode=self.mode,
                    status="dry_run_completed",
                    dry_run=True,
                    message=(
                        f"[DRY-RUN] kubectl apply --dry-run=client for {manifest_path} "
                        f"-n {namespace} (cluster: {cluster}). "
                        f"No cluster connection was made. Output: {output.strip()}. "
                        f"Blast radius: {self.blast_radius(action, request)}. "
                        f"To undo: {self.rollback_hint(action, request)}"
                    ),
                    metadata={
                        "capability": action.capability,
                        "request_id": request.request_id,
                        "namespace": namespace,
                        "cluster": cluster,
                        "manifest_path": manifest_path,
                        "kubectl_output": output.strip(),
                        "return_code": proc.returncode,
                        "blast_radius": self.blast_radius(action, request),
                        "rollback_hint": self.rollback_hint(action, request),
                    },
                )
            except Exception as exc:
                return ExecutionReceipt(
                    receipt_id=make_child_id("receipt", action.action_id, "kubectl-apply"),
                    action_id=action.action_id,
                    tool=self.name,
                    mode=self.mode,
                    status="failed",
                    dry_run=True,
                    message=f"kubectl dry-run failed for '{manifest_path}': {exc}",
                    metadata={
                        "capability": action.capability,
                        "request_id": request.request_id,
                        "namespace": namespace,
                        "cluster": cluster,
                        "manifest_path": manifest_path,
                        "error": str(exc),
                        "blast_radius": self.blast_radius(action, request),
                        "rollback_hint": self.rollback_hint(action, request),
                    },
                )

        # Live execution path
        if not kubeconfig:
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "kubectl-apply"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="not_configured",
                dry_run=False,
                message=(
                    "KUBECONFIG environment variable is not set. "
                    "Set KUBECONFIG to enable live kubectl apply."
                ),
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "namespace": namespace,
                    "cluster": cluster,
                    "manifest_path": manifest_path,
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )

        try:
            proc = _kubectl_apply_live(str(manifest_path), str(namespace), kubeconfig)
            output = proc.stdout or proc.stderr or ""
            status = "completed" if proc.returncode == 0 else "failed"
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "kubectl-apply"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status=status,
                dry_run=False,
                message=(
                    f"kubectl apply for '{manifest_path}' in namespace '{namespace}' "
                    f"(cluster: {cluster}) exited {proc.returncode}. Output: {output.strip()}"
                ),
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "namespace": namespace,
                    "cluster": cluster,
                    "manifest_path": manifest_path,
                    "kubectl_output": output.strip(),
                    "return_code": proc.returncode,
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )
        except Exception as exc:
            return ExecutionReceipt(
                receipt_id=make_child_id("receipt", action.action_id, "kubectl-apply"),
                action_id=action.action_id,
                tool=self.name,
                mode=self.mode,
                status="failed",
                dry_run=False,
                message=f"kubectl apply failed for '{manifest_path}': {exc}",
                metadata={
                    "capability": action.capability,
                    "request_id": request.request_id,
                    "namespace": namespace,
                    "cluster": cluster,
                    "manifest_path": manifest_path,
                    "error": str(exc),
                    "blast_radius": self.blast_radius(action, request),
                    "rollback_hint": self.rollback_hint(action, request),
                },
            )
