"""Very small local secret-pattern scanner."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXCLUDE_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "dist",
    "build",
    "artifacts",
}
PATTERNS = {
    "aws-access-key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "github-token": re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}"),
    "generic-secret-assignment": re.compile(
        r"(?i)(secret|token|api[_-]?key|password)\s*[:=]\s*['\"][^'\"]{8,}['\"]"
    ),
}


def should_skip(path: Path) -> bool:
    return any(part in EXCLUDE_DIRS for part in path.parts)


def main() -> int:
    findings: list[str] = []

    for file_path in sorted(item for item in ROOT.rglob("*") if item.is_file()):
        rel = file_path.relative_to(ROOT)
        if should_skip(rel):
            continue
        try:
            content = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        for name, pattern in PATTERNS.items():
            if pattern.search(content):
                findings.append(f"{rel.as_posix()} -> {name}")

    if findings:
        print("Potential secrets found:")
        for item in findings:
            print(f"  - {item}")
        return 1

    print("Secret scan passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
