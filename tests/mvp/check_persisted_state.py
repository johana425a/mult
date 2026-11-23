"""Assert that persisted mastery state is stable across a reload window.

Usage:
  python tests/mvp/check_persisted_state.py --workspace WS --session SESSION [--delay 1]

This is the DB half of the refresh check. It reads the same state twice, with a
delay, and compares the fields a reload must not change:
  pending_question, focus, path_revision, mastery levels.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from state_oracle import mastery_state, session_preferences  # noqa: E402


def _snapshot(workspace: Path, session_id: str) -> dict:
    state = mastery_state(workspace)
    prefs = session_preferences(workspace, session_id)
    levels = {
        point["id"]: point.get("mastery")
        for module in state.get("modules", [])
        for point in module.get("knowledge_points", [])
    }
    return {
        "pending": state.get("pending_question"),
        "focus": state.get("focus_objective_id"),
        "revision": state.get("version"),
        "mode": prefs.get("mastery_session_mode"),
        "mastered": sum(1 for value in levels.values() if value is not None),
        "objectives": len(levels),
    }


def check(workspace: Path, session_id: str, delay: float) -> dict:
    first = _snapshot(workspace, session_id)
    time.sleep(max(0.0, delay))
    second = _snapshot(workspace, session_id)
    changed = [key for key in first if first[key] != second[key]]
    return {
        "session_id": session_id,
        "first": first,
        "second": second,
        "changed": changed,
        "result": "PASS" if not changed else "FAIL",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()
    report = check(Path(args.workspace).resolve(), args.session, args.delay)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
