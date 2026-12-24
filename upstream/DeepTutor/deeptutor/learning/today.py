"""The Today view: what a learner should do now, read from one record.

This module owns the answer to "what is on my plate today" (ADR 0020). It is a
read-only projection and never writes. Three lists:

* ``reviews`` — every due review, merged. A due Mastery objective appears once,
  with the count of its saved wrong questions; questions with no objective are
  grouped as one practice item. Both come from the single retention schedule
  of ADR 0019.
* ``learn_next`` — for each active path, the next objective to learn.
* ``recent_mistakes`` — questions whose latest graded answer, on any surface,
  was wrong or partly wrong within the last 48 hours, unless the learner
  marked them resolved.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

RECENT_MISTAKE_WINDOW = 48 * 3600
MAX_RECENT_MISTAKES = 20
_MISTAKE_RESULTS = ("incorrect", "partial")
_PREVIEW_CHARS = 200


def _preview(question: str) -> str:
    """The beginning of a question for one line. A formula is whole or left out."""
    head = question[:_PREVIEW_CHARS]
    if len(head) == len(question):
        return head
    for opening, closing in (("$$", "$$"), ("$", "$"), ("\\(", "\\)"), ("\\[", "\\]")):
        shown = head.replace("\\$", "  ")
        begun, ended = shown.count(opening), shown.count(closing)
        if begun % 2 if opening == closing else begun > ended:
            head = head[: shown.rfind(opening)]
    return head.rstrip() + "…"


def _path_items(progress, now: float) -> tuple[list[dict], dict | None]:
    from deeptutor.learning import policy
    from deeptutor.learning.control_plane import in_diagnostic, next_step

    deferred = set(progress.deferred_objectives)
    name = policy.path_display_name(progress)
    reviews = []
    for task in policy.due_reviews(progress, now=now):
        if task.knowledge_point_id in deferred:
            continue
        kp, module_id, module_name = policy.find_knowledge_point(progress, task.knowledge_point_id)
        if kp is None:
            continue
        reviews.append(
            {
                "kind": "objective",
                "path_id": progress.book_id,
                "path_name": name,
                "objective_id": kp.id,
                "objective_name": kp.name,
                "module_name": module_name,
                "due_at": task.due_at,
                "forgetting_risk": task.forgetting_risk,
                "mastery": round(policy.display_mastery(progress, kp), 3),
                "question_count": 0,
                "question_ids": [],
            }
        )
    if in_diagnostic(progress):
        # Starting from here asks for a lesson, and that ends the diagnosis.
        progress = progress.model_copy(
            update={"diagnostic_state": "done", "pending_question": None}
        )
    step = next_step(progress, now=now, include_reviews=False)
    learn = None
    if step.action != "complete" and step.knowledge_point_id:
        points = [kp for module in progress.modules for kp in module.knowledge_points]
        learn = {
            "path_id": progress.book_id,
            "path_name": name,
            "objective_id": step.knowledge_point_id,
            "objective_name": step.knowledge_point_name,
            "module_name": step.module_name,
            "action": step.action,
            "mastered": sum(policy.is_mastered(progress, kp) for kp in points),
            "total": len(points),
            "updated_at": progress.updated_at,
        }
    return reviews, learn


def _recent_mistakes(conn: sqlite3.Connection, now: float) -> list[dict]:
    from deeptutor.services.practice.storage import PAUSED_SQL

    rows = conn.execute(
        f"""
        SELECT a.notebook_entry_id AS entry_id, a.source AS answered_in, a.result,
               a.occurred_at, n.question, n.source, n.material_title,
               n.mastery_path_id, n.knowledge_point_id
        FROM assessment_attempts a
        JOIN notebook_entries n ON n.id = a.notebook_entry_id
        LEFT JOIN sessions s ON s.id = n.session_id
        LEFT JOIN practice_review_state r ON r.entry_id = n.id
        WHERE a.occurred_at >= ? AND a.result IN (?, ?)
          AND (n.session_id IS NULL OR s.deleted_at IS NULL)
          AND NOT {PAUSED_SQL}
          AND NOT EXISTS (
            SELECT 1 FROM assessment_attempts later
            WHERE later.notebook_entry_id = a.notebook_entry_id
              AND later.result NOT IN ('ungraded', 'voided')
              AND (later.occurred_at > a.occurred_at
                   OR (later.occurred_at = a.occurred_at AND later.attempt_id > a.attempt_id))
          )
        ORDER BY a.occurred_at DESC, a.attempt_id DESC
        LIMIT ?
        """,  # nosec B608 - a fixed condition; values bound
        (now - RECENT_MISTAKE_WINDOW, *_MISTAKE_RESULTS, MAX_RECENT_MISTAKES),
    ).fetchall()
    return [
        {
            "entry_id": int(row["entry_id"]),
            "question": str(row["question"] or "")[:400],
            "source": row["source"] or "",
            "answered_in": row["answered_in"] or "",
            "material_title": row["material_title"] or "",
            "result": row["result"],
            "occurred_at": float(row["occurred_at"]),
            "path_id": row["mastery_path_id"] or "",
            "objective_id": row["knowledge_point_id"] or "",
        }
        for row in rows
    ]


def build_today(
    *,
    learning_store=None,
    session_db=None,
    timezone: str = "UTC",
    now: float | None = None,
) -> dict[str, Any]:
    """Today's plan for the current workspace."""
    from deeptutor.services.practice.scheduler import day_bounds
    from deeptutor.services.practice.storage import PracticeStore

    now = time.time() if now is None else now
    start, end = day_bounds(timezone, now)
    if learning_store is None:
        from deeptutor.learning.storage import LearningStore

        learning_store = LearningStore()
    if session_db is None:
        from deeptutor.services.session import get_sqlite_session_store

        session_db = get_sqlite_session_store().db_path

    reviews: list[dict] = []
    learn_next: list[dict] = []
    for progress, _topic, _sessions, _interaction in learning_store.list_topic_snapshots(
        status="active"
    ):
        path_reviews, learn = _path_items(progress, now)
        reviews.extend(path_reviews)
        if learn is not None:
            learn_next.append(learn)

    by_objective = {(item["path_id"], item["objective_id"]): item for item in reviews}
    loose: list[dict] = []
    practice = PracticeStore(session_db, learning_store=learning_store)
    for entry in practice.due_entries(now=now):
        item = by_objective.get((entry["mastery_path_id"], entry["knowledge_point_id"]))
        if item is not None:
            item["question_count"] += 1
            item["question_ids"].append(entry["id"])
        else:
            loose.append(entry)
    if loose:
        reviews.append(
            {
                "kind": "questions",
                "question_count": len(loose),
                "question_ids": [entry["id"] for entry in loose],
                "due_at": min(entry["due_at"] for entry in loose),
                "forgetting_risk": 0.0,
                "mistakes": sum(bool(entry["is_mistake"]) for entry in loose),
                "preview": _preview(str(loose[0]["question"] or "")),
            }
        )
    # Highest forgetting risk first, then the longest overdue.
    reviews.sort(key=lambda item: (-item["forgetting_risk"], item["due_at"]))
    learn_next.sort(key=lambda item: -item["updated_at"])

    conn = sqlite3.connect(session_db, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        recent = _recent_mistakes(conn, now)
        done_today = conn.execute(
            "SELECT COUNT(*) FROM assessment_attempts WHERE occurred_at >= ? "
            "AND result NOT IN ('ungraded', 'voided')",
            (start,),
        ).fetchone()[0]
    finally:
        conn.close()
    return {
        "generated_at": now,
        "day_start": start,
        "day_end": end,
        "timezone": timezone,
        "reviews": reviews,
        "learn_next": learn_next,
        "recent_mistakes": recent,
        "answered_today": int(done_today),
    }


__all__ = ["RECENT_MISTAKE_WINDOW", "build_today"]
