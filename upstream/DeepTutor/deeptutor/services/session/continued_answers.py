"""Answers that carry on another answer instead of answering a question.

DeepSteam: the learner confirms a research outline, and the report is written
without a message of theirs in between. The report therefore stands under the
outline, or further down when something else was asked before the confirmation.
Its request, with the turn that proposed the outline, is kept in the first event
of its turn (ADR 0062).
"""

from __future__ import annotations

from collections.abc import Iterable
import json
import sqlite3
from typing import Any

#: Where the first event of a report's turn names the turn of its outline.
_OUTLINE_TURN = "$.continuation.config.outline_origin.turn_id"
_RESEARCH = "deep_research"


def answers_of(conn: sqlite3.Connection, session_id: str, question_id: int) -> list[sqlite3.Row]:
    """Every version of the answer to a question, and the reports written from them.

    A report that stayed behind when its question was deleted could never be
    deleted again: the page deletes an answer together with its question.
    """
    rows = conn.execute(
        """
        SELECT m.id, m.session_id, m.role, m.capability, m.attachments_json, m.metadata_json,
               m.created_at, m.parent_message_id, t.id AS turn_id,
               json_extract(e.metadata_json, ?) AS outline_turn
        FROM messages m
        LEFT JOIN messages p ON p.id = m.parent_message_id
        LEFT JOIN turns t ON t.assistant_message_id = m.id AND t.session_id = m.session_id
        LEFT JOIN turn_events e ON e.turn_id = t.id AND e.seq = 1 AND e.type = 'session'
        WHERE m.session_id = ? AND m.role = 'assistant'
          AND (m.parent_message_id = ? OR p.role = 'assistant')
        ORDER BY m.id ASC
        """,
        (_OUTLINE_TURN, session_id, question_id),
    ).fetchall()
    answers: list[sqlite3.Row] = []
    ids: set[int] = {question_id}
    turns: set[str] = set()
    for row in rows:
        # A report under an answer to another question names its own outline.
        belongs = (
            row["outline_turn"] in turns if row["outline_turn"] else row["parent_message_id"] in ids
        )
        if belongs:
            answers.append(row)
            ids.add(int(row["id"]))
            turns.add(str(row["turn_id"] or ""))
    return answers


def is_being_continued(
    conn: sqlite3.Connection,
    session_id: str,
    answers: Iterable[sqlite3.Row],
    active: Iterable[str],
) -> bool:
    """Whether a report may be on its way from one of these answers.

    The events of a running turn are stored late, so its outline is not known
    here yet. Every research that runs in the conversation counts.
    """
    outlined = any(row["capability"] == _RESEARCH for row in answers)
    return outlined and (
        conn.execute(
            """
            SELECT 1 FROM turns
            WHERE session_id = ? AND capability = ? AND status IN (SELECT value FROM json_each(?))
            LIMIT 1
            """,
            (session_id, _RESEARCH, json.dumps(sorted(active))),
        ).fetchone()
        is not None
    )


def outline_message(
    conn: sqlite3.Connection, session_id: str, request: dict[str, Any], parent_id: int
) -> int:
    """The message with the outline of a report; ``parent_id`` for one that names none."""
    origin = (request.get("config") or {}).get("outline_origin") or {}
    row = conn.execute(
        "SELECT assistant_message_id AS id FROM turns WHERE id = ? AND session_id = ?",
        (str(origin.get("turn_id") or ""), session_id),
    ).fetchone()
    return int(row["id"]) if row and row["id"] else parent_id


__all__ = ["answers_of", "is_being_continued", "outline_message"]
