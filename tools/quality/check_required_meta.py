"""Ensure every repository directory has local governance files."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_config() -> tuple[list[str], list[str]]:
    config_path = ROOT / "configs/rules/repo-governance.toml"
    payload = tomllib.loads(config_path.read_text(encoding="utf-8"))
    governance = payload.get("governance", {})
    return list(governance.get("required_files", [])), list(governance.get("exclude_dirs", []))


def should_skip(path: Path, exclude_names: list[str]) -> bool:
    return any(part in exclude_names for part in path.parts)


def main() -> int:
    required_files, exclude_names = load_config()
    missing: list[str] = []

    for directory in sorted(path for path in ROOT.rglob("*") if path.is_dir()):
        if directory == ROOT:
            continue
        if should_skip(directory.relative_to(ROOT), exclude_names):
            continue
        for filename in required_files:
            if not (directory / filename).exists():
                missing.append(f"{directory.relative_to(ROOT)} -> {filename}")

    if missing:
        print("Missing governance files:")
        for item in missing:
            print(f"  - {item}")
        return 1

    print("Repository governance check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
