"""Fail a cross-cutting change unless it includes an ADR.

Usage:
  python scripts/change_guard.py --staged
  python scripts/change_guard.py --base HEAD
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
SOURCE_PREFIXES = (
    "upstream/DeepTutor/deeptutor/",
    "upstream/DeepTutor/web/",
)
TEST_MARKERS = ("/tests/", "tests/", "/test/", ".spec.", ".test.")


def _git(*args: str) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def changed_files(staged: bool, base: str) -> list[str]:
    if staged:
        return _git("diff", "--cached", "--name-only")
    return _git("diff", "--name-only", f"{base}...HEAD")


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--staged", action="store_true")
    group.add_argument("--base")
    parser.add_argument("--allow-multi", default="")
    parser.add_argument("--allow-no-test", default="")
    args = parser.parse_args()

    files = changed_files(args.staged, args.base or "HEAD")
    source = [
        path
        for path in files
        if path.startswith(SOURCE_PREFIXES)
        and not any(marker in path for marker in TEST_MARKERS)
    ]
    tests = [path for path in files if any(marker in path for marker in TEST_MARKERS)]
    adrs = [path for path in files if path.startswith("docs/adr-") and path.endswith(".md")]

    if source and not tests and not args.allow_no_test.strip():
        print("change guard FAIL")
        print(f"source files changed: {len(source)}, tests changed: 0")
        for path in source:
            print(f"  {path}")
        print("Add a contract test, or pass --allow-no-test with a reason.")
        return 1

    if len(source) <= 3 or adrs or args.allow_multi.strip():
        print(f"change guard PASS ({len(source)} source files, {len(tests)} tests)")
        return 0

    print("change guard FAIL")
    print(f"source files changed: {len(source)}")
    for path in source:
        print(f"  {path}")
    print("Add docs/adr-*.md naming the single owner, or pass --allow-multi with a reason.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
