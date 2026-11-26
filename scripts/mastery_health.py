"""One command for the mastery maintenance loop.

Usage:

    python scripts/mastery_health.py [--db mastery.sqlite3] [--history chat_history.db]

Runs:

1. control-plane unit tests
2. question-contract unit tests
3. runtime identity (with --db when given)
4. card drift audit (when both databases are given)
5. failure taxonomy audit (when --history is given)

Exits 1 if any step fails.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = [
    ROOT / "tests" / "r11" / "test_control_plane.py",
    ROOT / "tests" / "r11" / "test_question_contract.py",
]
IDENTITY = ROOT / "scripts" / "verify_runtime_identity.py"
CARDS = ROOT / "scripts" / "audit_mastery_cards.py"
FAILURES = ROOT / "scripts" / "audit_turn_failures.py"


def run(label: str, command: list[str]) -> bool:
    print(f"\n== {label} ==")
    completed = subprocess.run(command, text=True, check=False)
    ok = completed.returncode == 0
    print(f"{label}: {'PASS' if ok else 'FAIL'} (exit {completed.returncode})")
    return ok


def main() -> int:
    argv = sys.argv[1:]
    db = None
    history = None
    index = 0
    while index < len(argv):
        if argv[index] == "--db" and index + 1 < len(argv):
            db = argv[index + 1]
            index += 2
        elif argv[index] == "--history" and index + 1 < len(argv):
            history = argv[index + 1]
            index += 2
        else:
            print(f"unknown option: {argv[index]}", file=sys.stderr)
            return 2

    results: list[tuple[str, bool]] = []
    for test in TESTS:
        results.append((test.name, run(test.name, [sys.executable, str(test)])))

    identity = [sys.executable, str(IDENTITY)]
    if db:
        identity += ["--db", db]
    results.append(("runtime identity", run("runtime identity", identity)))

    if db and history:
        results.append(
            (
                "card drift",
                run(
                    "card drift",
                    [sys.executable, str(CARDS), db, history],
                ),
            )
        )
    if history:
        results.append(
            (
                "failure taxonomy",
                run(
                    "failure taxonomy",
                    [sys.executable, str(FAILURES), history, "--since-days", "7"],
                ),
            )
        )

    print("\n== summary ==")
    for label, ok in results:
        print(f"{label}: {'PASS' if ok else 'FAIL'}")
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
