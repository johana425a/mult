"""Assert that skipping an open question leaves no pending interaction.

Usage:
  python tests/mvp/check_pending.py --workspace WS --session SESSION [--turn TURN]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from state_oracle import mastery_state, turn_tools  # noqa: E402


def latest_turn(workspace: Path, session_id: str) -> str:
    db = workspace / ".deeptutor" / "data" / "user" / "chat_history.db"
    connection = sqlite3.connect(db)
    try:
        row = connection.execute(
            "SELECT id FROM turns WHERE session_id=? ORDER BY created_at DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        return str(row[0]) if row else ""
    finally:
        connection.close()


def check(workspace: Path, session_id: str, turn_id: str) -> dict:
    tools = turn_tools(workspace, turn_id)
    state = mastery_state(workspace)
    pending = state.get("pending_question")
    failures = []
    if "mastery_skip_question" not in tools:
        failures.append("mastery_skip_question did not run")
    if pending is not None:
        failures.append("pending_question is not empty")
    return {
        "session_id": session_id,
        "turn_id": turn_id,
        "tools": tools,
        "pending": pending,
        "result": "PASS" if not failures else "FAIL",
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--turn", default="")
    args = parser.parse_args()
    workspace = Path(args.workspace).resolve()
    turn_id = args.turn or latest_turn(workspace, args.session)
    if not turn_id:
        raise SystemExit("no turn found")
    report = check(workspace, args.session, turn_id)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
