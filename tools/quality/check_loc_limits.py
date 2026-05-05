"""Enforce file-size limits from TOML config."""

from __future__ import annotations

import fnmatch
import tomllib
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def expand_braces(pattern: str) -> list[str]:
    """Expand a single {...} group in a glob-like pattern."""
    if "{" not in pattern:
        return [pattern]
    start = pattern.index("{")
    end = pattern.index("}", start)
    prefix = pattern[:start]
    suffix = pattern[end + 1 :]
    options = pattern[start + 1 : end].split(",")
    expanded: list[str] = []
    for option in options:
        expanded.extend(expand_braces(f"{prefix}{option}{suffix}"))
    return expanded


def load_config() -> tuple[list[str], list[dict[str, int | str]]]:
    config_path = ROOT / "configs/rules/loc-limits.toml"
    payload = tomllib.loads(config_path.read_text(encoding="utf-8"))
    defaults = payload.get("defaults", {})
    rules = payload.get("rules", [])
    return list(defaults.get("exclude_dirs", [])), list(rules)


def should_skip(path: Path, exclude_names: list[str]) -> bool:
    return any(part in exclude_names for part in path.parts)


def line_count(path: Path) -> int:
    """Return line count, or -1 for binary files."""
    try:
        return len(path.read_text(encoding="utf-8").splitlines())
    except (UnicodeDecodeError, ValueError):
        return -1


def matching_rules(
    relative_path: str, rules: Iterable[dict[str, int | str]]
) -> list[dict[str, int | str]]:
    matches: list[dict[str, int | str]] = []
    for rule in rules:
        pattern = str(rule["pattern"])
        if any(fnmatch.fnmatch(relative_path, expanded) for expanded in expand_braces(pattern)):
            matches.append(rule)
    return matches


def main() -> int:
    exclude_names, rules = load_config()
    failures: list[str] = []

    for path in sorted(item for item in ROOT.rglob("*") if item.is_file()):
        rel = path.relative_to(ROOT)
        if should_skip(rel, exclude_names):
            continue
        if rel.parts and rel.parts[0] == ".git":
            continue

        count = line_count(path)
        if count < 0:
            continue
        applicable = matching_rules(rel.as_posix(), rules)
        if not applicable:
            continue

        hard_limit = min(int(rule["hard_limit"]) for rule in applicable)
        if count > hard_limit:
            failures.append(f"{rel.as_posix()} -> {count} lines > hard limit {hard_limit}")

    if failures:
        print("LOC limit violations:")
        for item in failures:
            print(f"  - {item}")
        return 1

    print("LOC limit check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
