"""Keep an answer until its regeneration has really replaced it.

Regenerate takes the old answer out of the conversation before the new turn
reads the history. If the new turn then fails, is stopped, or its worker
disappears, the learner must get the old answer back: it was good, and nothing
has taken its place.

The old row therefore waits in ``replaced_answers`` under the turn that is to
replace it. :func:`settle` runs inside the one transaction that ends a turn
(``SqliteSessionStore.transition_turn``), so a stop, a failure and the recovery
after a crash or restart all end the same way:

* the turn completed with an answer: the old row is dropped;
* otherwise the old row returns with its own id. What the unfinished attempt
  wrote stays next to it as another version of the answer; an attempt that
  produced nothing leaves no row.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS replaced_answers (
    turn_id TEXT PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    message_json TEXT NOT NULL
);
"""

# On a kept answer: the attempt to replace it that did not finish.
UNFINISHED_FIELD = "unfinished_replacement"


def _loads(value: Any, default: Any) -> Any:
    try:
        parsed = json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def set_aside(
    conn: sqlite3.Connection, session_id: str, question_id: int, answer_id: int, turn_id: str
) -> bool:
    """Take the answer out of the conversation for ``turn_id``.

    Refused (``False``) when the answer is no longer the end of its branch,
    because another client continued it while the turn was being admitted.
    """
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute(
        """SELECT * FROM messages m WHERE session_id=? AND id=? AND role='assistant'
           AND parent_message_id=? AND NOT EXISTS (
               SELECT 1 FROM messages c WHERE c.session_id=m.session_id AND c.parent_message_id=m.id
           )""",
        (session_id, answer_id, question_id),
    ).fetchone()
    if row is None:
        return False
    conn.execute(
        "INSERT INTO replaced_answers (turn_id, session_id, message_json) VALUES (?, ?, ?)",
        (turn_id, session_id, json.dumps(dict(row), ensure_ascii=False)),
    )
    conn.execute("DELETE FROM messages WHERE id=?", (answer_id,))
    return True


def is_being_replaced(conn: sqlite3.Connection, session_id: str, question_id: int) -> bool:
    """A running turn holds an answer to this question."""
    return conn.execute(
        """SELECT 1 FROM replaced_answers
           WHERE session_id=? AND json_extract(message_json, '$.parent_message_id')=?""",
        (session_id, question_id),
    ).fetchone() is not None


def _turn_of(conn: sqlite3.Connection, session_id: str, answer_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, status FROM turns WHERE session_id=? AND assistant_message_id=?",
        (session_id, answer_id),
    ).fetchone()


def _says_something(conn: sqlite3.Connection, message: Any, turn_id: str | None) -> bool:
    """Text, a file, or the record of a tool that ran."""
    if str(message["content"] or "").strip() or _loads(message["attachments_json"], []):
        return True
    return turn_id is not None and conn.execute(
        "SELECT 1 FROM turn_events WHERE turn_id=? AND type='tool_call' LIMIT 1", (turn_id,)
    ).fetchone() is not None


def _set_metadata(conn: sqlite3.Connection, message_id: int, raw: Any, attempt: Any) -> None:
    metadata = _loads(raw, {})
    if attempt is None:
        if metadata.pop(UNFINISHED_FIELD, None) is None:
            return
    else:
        metadata[UNFINISHED_FIELD] = attempt
    conn.execute(
        "UPDATE messages SET metadata_json=? WHERE id=?",
        (json.dumps(metadata, ensure_ascii=False), message_id),
    )


def _show(
    conn: sqlite3.Connection, session_id: str, question_id: int, answer_id: int, *, kept: bool
) -> None:
    """Make this version of the answer the one a reopened conversation shows.

    Without a choice the newest version is shown, which is right for a finished
    one. A ``kept`` answer needs the choice even while it is alone: recovery
    saves what a lost attempt had written only after the turn has ended.
    """
    row = conn.execute("SELECT preferences_json FROM sessions WHERE id=?", (session_id,)).fetchone()
    preferences = _loads(row["preferences_json"], {}) if row is not None else {}
    selected = preferences.get("selected_branches")
    selected = dict(selected) if isinstance(selected, dict) else {}
    key = str(question_id)
    if selected.get(key) == answer_id or not (kept or key in selected):
        return
    preferences["selected_branches"] = {**selected, key: answer_id}
    conn.execute(
        "UPDATE sessions SET preferences_json=? WHERE id=?",
        (json.dumps(preferences, ensure_ascii=False), session_id),
    )


def show_question(
    conn: sqlite3.Connection, session_id: str, parent_id: int | None, question_id: int
) -> None:
    """Make a question that starts another branch the one a reopened conversation shows.

    Without a choice the page follows the longest branch, and an older choice stays
    in force. An edited question is the start of a short branch, so its answer and
    everything after it was hidden after a reload.
    """
    siblings = conn.execute(
        "SELECT COUNT(*) FROM messages WHERE session_id=? AND role='user' AND parent_message_id IS ?",
        (session_id, parent_id),
    ).fetchone()[0]
    if siblings < 2:
        return
    row = conn.execute("SELECT preferences_json FROM sessions WHERE id=?", (session_id,)).fetchone()
    preferences = _loads(row["preferences_json"], {})
    selected = preferences.get("selected_branches")
    selected = selected if isinstance(selected, dict) else {}
    # The page writes the start of the conversation as "null".
    key = "null" if parent_id is None else str(parent_id)
    preferences["selected_branches"] = {**selected, key: question_id}
    conn.execute(
        "UPDATE sessions SET preferences_json=? WHERE id=?",
        (json.dumps(preferences, ensure_ascii=False), session_id),
    )


def shown_version(conn: sqlite3.Connection, session_id: str, leaf: int | None) -> int | None:
    """The version of the answer ``leaf`` that the conversation shows.

    A message that names no parent continues what the learner sees. The newest
    row can be an unfinished attempt next to the answer that was kept.
    """
    row = conn.execute(
        """SELECT m.parent_message_id AS question, s.preferences_json FROM messages m
           JOIN sessions s ON s.id=m.session_id
           WHERE m.session_id=? AND m.id=? AND m.role='assistant'""",
        (session_id, leaf),
    ).fetchone()
    if row is None:
        return leaf
    selected = _loads(row["preferences_json"], {}).get("selected_branches")
    shown = selected.get(str(row["question"])) if isinstance(selected, dict) else None
    return leaf if conn.execute(
        """SELECT 1 FROM messages WHERE session_id=? AND id=? AND role='assistant'
           AND parent_message_id=?""",
        (session_id, shown, row["question"]),
    ).fetchone() is None else shown


def _drop_older_attempts(
    conn: sqlite3.Connection, session_id: str, question_id: int, keep: set[int]
) -> None:
    """A new attempt replaces the unfinished ones before it, as Retry always did."""
    rows = conn.execute(
        """SELECT m.id FROM messages m JOIN turns t ON t.assistant_message_id=m.id
           WHERE m.session_id=? AND m.parent_message_id=? AND m.role='assistant'
             AND t.session_id=m.session_id AND t.status IN ('failed', 'cancelled')
             AND NOT EXISTS (SELECT 1 FROM messages c
                             WHERE c.session_id=m.session_id AND c.parent_message_id=m.id)""",
        (session_id, question_id),
    ).fetchall()
    conn.executemany(
        "DELETE FROM messages WHERE id=?", [(row["id"],) for row in rows if row["id"] not in keep]
    )


def settle(conn: sqlite3.Connection, turn_id: str) -> None:
    """Decide what the ended turn ``turn_id`` leaves of the answer it was to replace.

    Runs in the caller's transaction, after the turn's terminal status is set.
    """
    held = conn.execute("SELECT * FROM replaced_answers WHERE turn_id=?", (turn_id,)).fetchone()
    if held is None:
        return
    conn.execute("DELETE FROM replaced_answers WHERE turn_id=?", (turn_id,))
    turn = conn.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone()
    session_id = held["session_id"]
    old = _loads(held["message_json"], {})
    old_id, question_id = old.get("id"), old.get("parent_message_id")
    if conn.execute(
        "SELECT 1 FROM messages WHERE session_id=? AND id=?", (session_id, question_id)
    ).fetchone() is None:
        return  # The question was deleted meanwhile, and its answers with it.

    new = conn.execute(
        "SELECT * FROM messages WHERE session_id=? AND id=?",
        (session_id, turn["assistant_message_id"]),
    ).fetchone()
    new_id = new["id"] if new is not None else None
    new_speaks = new is not None and _says_something(conn, new, turn_id)
    if turn["status"] == "completed" and new_speaks:
        _drop_older_attempts(conn, session_id, question_id, {new_id})
        for row in conn.execute(
            "SELECT id, metadata_json FROM messages WHERE session_id=? AND parent_message_id=?",
            (session_id, question_id),
        ).fetchall():
            _set_metadata(conn, row["id"], row["metadata_json"], None)
        _show(conn, session_id, question_id, new_id, kept=False)
        return

    old_turn = _turn_of(conn, session_id, old_id)
    if not _says_something(conn, old, old_turn["id"] if old_turn is not None else None):
        return  # Nothing to give back: an empty failed reply was being retried.

    columns = [row["name"] for row in conn.execute("PRAGMA table_info(messages)")]
    columns = [name for name in columns if name in old]
    conn.execute(
        f"INSERT INTO messages ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",  # nosec B608
        [old[name] for name in columns],
    )
    if new is not None and not new_speaks:
        conn.execute("DELETE FROM messages WHERE id=?", (new_id,))
        conn.execute("UPDATE turns SET assistant_message_id=NULL WHERE id=?", (turn_id,))
    if new_speaks:
        _drop_older_attempts(conn, session_id, question_id, {old_id, new_id})
    was_complete = old_turn is None or old_turn["status"] == "completed"
    if was_complete:
        # An unfinished answer already ends with its own failure line.
        _set_metadata(conn, old_id, old.get("metadata_json"), {
            "turn_id": turn_id,
            "status": turn["status"],
            "error": turn["error"] or "",
            "failure_code": turn["failure_code"] or "",
            "retryable": bool(turn["retryable"]),
            "finished_at": turn["finished_at"],
        })
    shown = old_id if was_complete or not new_speaks else new_id
    _show(conn, session_id, question_id, shown, kept=True)


def kept_answer(conn: sqlite3.Connection, turn: Any, question_id: int) -> int | None:
    """The unfinished answer that ``turn`` could not replace, if one came back.

    A turn that produced nothing has no answer of its own; the answer under
    its question is then the one it gave back. Only an answer from an earlier
    unfinished turn qualifies, so a reply from another window never does.
    """
    row = conn.execute(
        """SELECT m.id FROM messages m JOIN turns t ON t.assistant_message_id=m.id
           WHERE m.session_id=? AND m.parent_message_id=? AND m.role='assistant'
             AND t.session_id=m.session_id AND t.status IN ('failed', 'cancelled')
             AND t.rowid < (SELECT rowid FROM turns WHERE id=?) ORDER BY m.id DESC LIMIT 1""",
        (turn["session_id"], question_id, turn["id"]),
    ).fetchone()
    return row["id"] if row is not None else None


__all__ = [
    "SCHEMA", "UNFINISHED_FIELD", "is_being_replaced", "kept_answer", "set_aside", "settle",
    "show_question", "shown_version",
]
