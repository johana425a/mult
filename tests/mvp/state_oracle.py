"""State oracles for the MVP test platform.

These read the same SQLite files the application reads. They never write.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


def _connect(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(path)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def session_preferences(workspace: Path, session_id: str) -> dict[str, Any]:
    db = workspace / ".deeptutor" / "data" / "user" / "chat_history.db"
    connection = _connect(db)
    try:
        row = connection.execute(
            "SELECT preferences_json FROM sessions WHERE id=?", (session_id,)
        ).fetchone()
        return json.loads(row["preferences_json"] or "{}") if row else {}
    finally:
        connection.close()


def turn_tools(workspace: Path, turn_id: str) -> list[str]:
    db = workspace / ".deeptutor" / "data" / "user" / "chat_history.db"
    connection = _connect(db)
    try:
        tools: list[str] = []
        for row in connection.execute(
            "SELECT metadata_json FROM turn_events WHERE turn_id=? AND type='tool_call' ORDER BY seq",
            (turn_id,),
        ):
            try:
                metadata = json.loads(row["metadata_json"] or "{}")
            except json.JSONDecodeError:
                continue
            name = metadata.get("tool_name")
            if name:
                tools.append(str(name))
        return tools
    finally:
        connection.close()


def mastery_state(workspace: Path) -> dict[str, Any]:
    db = (
        workspace
        / ".deeptutor"
        / "data"
        / "user"
        / "workspace"
        / "learning"
        / "mastery"
        / "mastery.sqlite3"
    )
    connection = _connect(db)
    try:
        row = connection.execute(
            "SELECT state_json FROM mastery_paths ORDER BY rowid LIMIT 1"
        ).fetchone()
        return json.loads(row["state_json"]) if row else {}
    finally:
        connection.close()
