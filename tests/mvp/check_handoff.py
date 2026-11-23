"""Assert the review→study handoff contract from persisted state.

Usage:
  python tests/mvp/check_handoff.py --workspace WS --session SESSION [--turn TURN]

The check is read-only. It verifies:
  - session mode is study;
  - the review handoff has been cleared by an explanation;
  - no quiz ran before the explanation;
  - the first knowledge tool was mastery_explain or mastery_note_explained;
  - the mastery path has no pending question.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from state_oracle import mastery_state, session_preferences, turn_tools  # noqa: E402

KNOWLEDGE_TOOLS = {"mastery_explain", "mastery_note_explained", "mastery_quiz"}


def latest_turn(workspace: Path, session_id: str) -> str:
    import sqlite3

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
    preferences = session_preferences(workspace, session_id)
    tools = turn_tools(workspace, turn_id)
    knowledge = [name for name in tools if name in KNOWLEDGE_TOOLS]
    state = mastery_state(workspace)
    first = knowledge[0] if knowledge else ""
    explain_at = next(
        (index for index, name in enumerate(knowledge) if name != "mastery_quiz"),
        None,
    )
    early_quiz = "mastery_quiz" in knowledge[: explain_at or 0]
    failures = []
    if preferences.get("mastery_session_mode") != "study":
        failures.append("mode is not study")
    if preferences.get("mastery_review_handoff"):
        failures.append("review handoff was not cleared")
    if first != "mastery_explain" and first != "mastery_note_explained":
        failures.append(f"first knowledge tool is {first or 'none'}")
    if early_quiz:
        failures.append("quiz ran before the explanation")
    if state.get("pending_question") is not None:
        failures.append("pending_question is not empty")
    return {
        "session_id": session_id,
        "turn_id": turn_id,
        "mode": preferences.get("mastery_session_mode"),
        "handoff": preferences.get("mastery_review_handoff"),
        "tools": knowledge,
        "pending": state.get("pending_question"),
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
