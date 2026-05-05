"""File-backed audit bundle store."""

from __future__ import annotations

import json
import logging
import os
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from runbook_guard.schemas.audit import AuditBundle

_REQUIRED_FIELDS = {"audit_id", "workflow_id", "status"}
_log = logging.getLogger(__name__)


def _validate_bundle(bundle: AuditBundle) -> None:
    """Raise ValueError if required top-level fields are missing or empty.

    Args:
        bundle: The audit bundle to validate.

    Raises:
        ValueError: listing all missing fields found in *bundle*.
    """
    missing = [f for f in _REQUIRED_FIELDS if not getattr(bundle, f, None)]
    if missing:
        raise ValueError(f"AuditBundle missing required fields: {missing}")


class FileAuditStore:
    """Persist audit bundles as JSON files under a configurable directory.

    Each bundle is stored as ``<workflow_id>.json``.  The store never
    silently overwrites corrupt data; a validation step runs before every
    write.  Writes use an atomic temp-file + rename pattern so concurrent
    writers cannot leave a partially-written file at the target path.
    """

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def write(self, bundle: AuditBundle) -> Path:
        """Validate then atomically write *bundle* to disk.

        The method writes to a temporary file first and then renames it
        to the final target path.  ``os.replace`` is atomic on POSIX
        so readers never observe a partial file.  If the write fails the
        temporary file is removed.  After a successful rename,
        ``_validate_written`` is called to confirm the persisted content
        round-trips correctly; a warning is logged if validation fails.

        Args:
            bundle: The audit bundle to persist.

        Returns:
            Absolute path to the written JSON file.

        Raises:
            ValueError: if required fields are missing.
            IOError: if the underlying write or rename fails.
        """
        _validate_bundle(bundle)
        target = self.base_dir / f"{bundle.workflow_id}.json"
        tmp_path = target.with_suffix(f".tmp.{uuid4().hex[:8]}")
        payload = bundle.model_dump(mode="json")
        serialised = json.dumps(payload, indent=2, sort_keys=True)
        try:
            tmp_path.write_text(serialised, encoding="utf-8")
            os.replace(tmp_path, target)
        finally:
            if tmp_path.exists():
                with suppress(OSError):
                    tmp_path.unlink()
        if not self._validate_written(target, bundle):
            _log.warning(
                "Post-write validation failed for workflow_id=%r at %s",
                bundle.workflow_id,
                target,
            )
        return target

    def verify(self, workflow_id: str) -> bool:
        """Return True if the stored bundle for *workflow_id* parses correctly.

        Args:
            workflow_id: Identifier used as the file stem.

        Returns:
            True when the file exists and its JSON parses without error,
            False otherwise.
        """
        target = self.base_dir / f"{workflow_id}.json"
        if not target.exists():
            return False
        try:
            json.loads(target.read_text(encoding="utf-8"))
            return True
        except (json.JSONDecodeError, OSError):
            return False

    def _validate_written(self, path: Path, bundle: AuditBundle) -> bool:
        """Read *path*, parse JSON, and confirm ``audit_id`` matches *bundle*.

        Args:
            path: Absolute path to the just-written JSON file.
            bundle: The source bundle whose ``audit_id`` is the expected value.

        Returns:
            True when the file is readable, parses as JSON, and the stored
            ``audit_id`` matches ``bundle.audit_id``.  False otherwise.
        """
        try:
            raw: object = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return False
            return str(raw.get("audit_id", "")) == bundle.audit_id
        except (json.JSONDecodeError, OSError):
            return False

    def read(self, workflow_id: str) -> AuditBundle:
        """Reload and return the bundle for *workflow_id*.

        Args:
            workflow_id: Identifier used as the file stem.

        Returns:
            Parsed :class:`~runbook_guard.schemas.audit.AuditBundle`.

        Raises:
            FileNotFoundError: if no bundle file exists for *workflow_id*.
        """
        target = self.base_dir / f"{workflow_id}.json"
        if not target.exists():
            raise FileNotFoundError(
                f"No audit bundle found for workflow_id={workflow_id!r} in {self.base_dir}"
            )
        raw = json.loads(target.read_text(encoding="utf-8"))
        return AuditBundle.model_validate(raw)

    def list_bundles(self) -> list[str]:
        """Return workflow ids for all stored bundles.

        Returns:
            Sorted list of workflow id strings (file stems).
        """
        return sorted(p.stem for p in self.base_dir.glob("*.json"))
