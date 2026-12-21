"""Reset the disposable test workspace to a clean, repeatable state.

Usage:
  python scripts/reset_test_workspace.py --workspace ./tests/artifacts/test-workspace

What it does:
  - backs up chat_history.db and mastery.sqlite3 next to the originals;
  - deletes every chat session (and dependent assessment/notebook rows);
  - clears mastery pending_question, focus and active interactions;
  - preserves modules, mastery levels, source files and learner profile.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import time
from pathlib import Path


def _backup(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.stem}.reset-backup-{stamp}{path.suffix}")
    shutil.copy2(path, target)
    return target


def _clear_chat(db: Path) -> tuple[int, Path]:
    backup = _backup(db)
    connection = sqlite3.connect(db)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        count = connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        connection.execute("DELETE FROM sessions")
        for table in ("assessment_attempts", "notebook_entries"):
            try:
                connection.execute(f"DELETE FROM {table}")
            except sqlite3.OperationalError:
                pass
        connection.commit()
        return int(count), backup
    finally:
        connection.close()


def _clear_mastery(db: Path) -> tuple[int, Path]:
    backup = _backup(db)
    connection = sqlite3.connect(db)
    try:
        rows = connection.execute(
            "SELECT rowid, state_json FROM mastery_paths ORDER BY rowid"
        ).fetchall()
        for rowid, raw in rows:
            state = json.loads(raw)
            state["pending_question"] = None
            state["focus_objective_id"] = ""
            state["focus_reason"] = ""
            connection.execute(
                "UPDATE mastery_paths SET state_json=? WHERE rowid=?",
                (json.dumps(state, ensure_ascii=False, separators=(",", ":")), rowid),
            )
        try:
            connection.execute("DELETE FROM mastery_interactions")
        except sqlite3.OperationalError:
            pass
        connection.commit()
        remaining = connection.execute("SELECT COUNT(*) FROM mastery_paths").fetchone()[0]
        if remaining != len(rows):
            raise RuntimeError("mastery paths disappeared during reset")
        return len(rows), backup
    except Exception:
        connection.close()
        shutil.copy2(backup, db)
        raise
    finally:
        if connection:
            connection.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    args = parser.parse_args()
    root = Path(args.workspace).resolve()
    chat = root / ".deeptutor" / "data" / "user" / "chat_history.db"
    mastery = (
        root
        / ".deeptutor"
        / "data"
        / "user"
        / "workspace"
        / "learning"
        / "mastery"
        / "mastery.sqlite3"
    )
    if not chat.is_file() or not mastery.is_file():
        raise SystemExit(f"not a DeepSteam test workspace: {root}")

    sessions, chat_backup = _clear_chat(chat)
    paths, mastery_backup = _clear_mastery(mastery)
    print(
        json.dumps(
            {
                "workspace": str(root),
                "sessions_deleted": sessions,
                "mastery_paths_cleared": paths,
                "chat_backup": str(chat_backup),
                "mastery_backup": str(mastery_backup),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
