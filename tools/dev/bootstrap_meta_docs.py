"""Create local governance files for a new directory."""

from __future__ import annotations

import argparse
from pathlib import Path

TEMPLATE = {
    "AGENTS.md": "# AGENTS\n\nDescribe how automation should work in this directory.\n",
    "TASKS.md": "# TASKS\n\nList pending work for this directory.\n",
    "RULES.md": "# RULES\n\nList local invariants and constraints.\n",
    "CHANGELOG.md": (
        "# CHANGELOG\n\n## Unreleased\n\n### Added\n\n- Initialized governance files.\n"
    ),
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    args = parser.parse_args()

    args.path.mkdir(parents=True, exist_ok=True)
    for filename, content in TEMPLATE.items():
        target = args.path / filename
        if not target.exists():
            target.write_text(content, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
