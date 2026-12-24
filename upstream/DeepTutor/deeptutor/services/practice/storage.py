"""Question-level review state, kept in the user's notebook DB.

ADR 0019: one learning record, one retention algorithm.

* Every practice review is appended to ``assessment_attempts`` (the shared
  attempt log) in the same transaction as its practice event.
* A question linked to a Mastery objective has no schedule of its own: it is
  due when its objective is due, and its review is evidence for that
  objective (applied after commit, replayed by the startup reconciler).
* An unlinked question keeps a :class:`RepetitionState` in ``retention_json``
  and is scheduled by the same :class:`SpacedRepetitionScheduler`.
* Rows written by the retired SM-2 scheduler are converted lazily, on their
  next review; their stored due time is kept. Reads never rewrite state.
* A question the learner marked resolved is paused: it is in no queue and in
  no count of what is due, until they reopen it or get it wrong again
  (ADR 0065). A question the tutor withdrew is out for good.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
import json
import logging
from pathlib import Path
import sqlite3
import time
import uuid

from deeptutor.services.file_io import open_database

from .answers import check_answer
from .scheduler import DAY, Rating, day_bounds, rating_evidence

logger = logging.getLogger(__name__)

# A question answered right the first time starts with a three-day interval.
# Once reviewed, the saved schedule is authoritative.
_DUE_AT_SQL = """(CASE WHEN n.is_correct=1
    AND COALESCE(r.review_count, 0)=0 THEN n.updated_at + 259200
    ELSE COALESCE(r.due_at, n.created_at) END)"""
# "Resolved" is also set on every right answer, so on its own it pauses only a
# question that is wrong; marked before ADR 0065, those had no ``paused`` yet.
PAUSED_SQL = """(COALESCE(r.paused, 0)=1 OR COALESCE(n.result, '')='voided'
    OR (n.resolved=1 AND n.is_correct=0))"""
_LINKED_SQL = "(COALESCE(n.mastery_path_id, '') != '' AND COALESCE(n.knowledge_point_id, '') != '')"

ObjectiveKey = tuple[str, str]
# Given (path_id, objective_id) pairs, return each objective's next review time.
# Missing pairs (deleted path or objective, never scheduled) fall back to the
# question's own stored due time.
ObjectiveDue = Callable[[set[ObjectiveKey]], dict[ObjectiveKey, float]]


class ReviewConflict(ValueError):
    """A different tab or source changed this question since it was opened."""


def initialize_practice(conn: sqlite3.Connection) -> None:
    existing = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='practice_review_state'"
    ).fetchone()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS practice_review_state (
            entry_id INTEGER PRIMARY KEY REFERENCES notebook_entries(id) ON DELETE CASCADE,
            is_mistake INTEGER NOT NULL DEFAULT 1,
            first_wrong_at REAL NOT NULL,
            due_at REAL NOT NULL,
            interval_days REAL NOT NULL DEFAULT 1,
            ease REAL NOT NULL DEFAULT 2.5,
            streak INTEGER NOT NULL DEFAULT 0,
            lapses INTEGER NOT NULL DEFAULT 0,
            review_count INTEGER NOT NULL DEFAULT 0,
            last_review_at REAL,
            version INTEGER NOT NULL DEFAULT 0,
            paused INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_practice_due ON practice_review_state(due_at, entry_id);
        CREATE TABLE IF NOT EXISTS practice_review_events (
            request_id TEXT PRIMARY KEY,
            entry_id INTEGER NOT NULL REFERENCES notebook_entries(id) ON DELETE CASCADE,
            rating TEXT NOT NULL,
            answer TEXT NOT NULL,
            reviewed_at REAL NOT NULL,
            outcome_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_practice_history ON practice_review_events(entry_id, reviewed_at);
        CREATE TABLE IF NOT EXISTS practice_imports (
            token TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            target TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            result_json TEXT
        );
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(practice_review_state)")}
    if "retention_json" not in columns:
        # interval_days/ease/streak stay as read-only legacy columns.
        conn.execute("ALTER TABLE practice_review_state ADD COLUMN retention_json TEXT")
    if "paused" not in columns:
        conn.execute(
            "ALTER TABLE practice_review_state ADD COLUMN paused INTEGER NOT NULL DEFAULT 0"
        )
    conn.executescript("""
        DROP TRIGGER IF EXISTS practice_capture_insert;
        CREATE TRIGGER practice_capture_insert
        AFTER INSERT ON notebook_entries
        WHEN NEW.is_correct = 0 AND COALESCE(NEW.result, '') NOT IN ('ungraded', 'voided')
        BEGIN
            INSERT INTO practice_review_state(entry_id, first_wrong_at, due_at)
            SELECT NEW.id, NEW.created_at, NEW.created_at + 86400
            WHERE NOT EXISTS(SELECT 1 FROM practice_review_state WHERE entry_id=NEW.id);
        END;
        CREATE TRIGGER IF NOT EXISTS practice_invalidate_question
        AFTER UPDATE OF question, options_json, correct_answer ON notebook_entries
        WHEN OLD.question != NEW.question OR OLD.options_json != NEW.options_json OR OLD.correct_answer != NEW.correct_answer
        BEGIN
            UPDATE practice_review_state SET version=version+1 WHERE entry_id=NEW.id;
        END;
        DROP TRIGGER IF EXISTS practice_capture_update;
        CREATE TRIGGER practice_capture_update
        AFTER UPDATE OF is_correct, result ON notebook_entries
        WHEN NEW.is_correct = 0 AND COALESCE(NEW.result, '') NOT IN ('ungraded', 'voided')
        BEGIN
            INSERT INTO practice_review_state(entry_id, first_wrong_at, due_at)
            SELECT NEW.id, NEW.updated_at, NEW.updated_at + 86400
            WHERE NOT EXISTS(SELECT 1 FROM practice_review_state WHERE entry_id=NEW.id);
            UPDATE practice_review_state SET
                first_wrong_at = CASE WHEN is_mistake=0 THEN NEW.updated_at ELSE first_wrong_at END,
                is_mistake = 1,
                due_at = NEW.updated_at + 86400, interval_days = 1, streak = 0,
                version = version + 1
            WHERE entry_id = NEW.id AND (OLD.is_correct = 1 OR OLD.result = 'ungraded');
        END;
        -- DeepSteam: a corrected verdict on the same answer means there was no
        -- mistake. A new, right answer after a wrong one keeps the record.
        DROP TRIGGER IF EXISTS practice_withdraw_mistake;
        CREATE TRIGGER practice_withdraw_mistake
        AFTER UPDATE OF is_correct, result ON notebook_entries
        WHEN OLD.is_correct = 0 AND COALESCE(OLD.result, '') != 'ungraded'
            AND (NEW.is_correct = 1 OR NEW.result = 'ungraded')
            AND NEW.user_answer IS OLD.user_answer
            AND NEW.user_answer_images_json IS OLD.user_answer_images_json
            AND (NEW.user_answer != '' OR NEW.user_answer_images_json NOT IN ('', '[]'))
        BEGIN
            UPDATE practice_review_state SET is_mistake = 0, version = version + 1
            WHERE entry_id = NEW.id AND is_mistake = 1 AND review_count = 0;
        END;
        -- The tutor withdrew the question, so the answer was no mistake.
        DROP TRIGGER IF EXISTS practice_void_mistake;
        CREATE TRIGGER practice_void_mistake
        AFTER UPDATE OF is_correct, result ON notebook_entries
        WHEN NEW.result = 'voided'
        BEGIN
            UPDATE practice_review_state SET is_mistake = 0, version = version + 1
            WHERE entry_id = NEW.id AND is_mistake = 1;
        END;
        -- Another wrong answer brings back a question marked as resolved. The
        -- same answer saved again does not.
        DROP TRIGGER IF EXISTS practice_reopen;
        CREATE TRIGGER practice_reopen
        AFTER UPDATE OF is_correct, result ON notebook_entries
        WHEN NEW.is_correct = 0 AND COALESCE(NEW.result, '') NOT IN ('ungraded', 'voided')
            AND (OLD.is_correct = 1 OR NEW.user_answer IS NOT OLD.user_answer
                OR NEW.user_answer_images_json IS NOT OLD.user_answer_images_json)
        BEGIN
            UPDATE notebook_entries SET resolved = 0 WHERE id = NEW.id AND resolved = 1;
            UPDATE practice_review_state SET paused = 0 WHERE entry_id = NEW.id AND paused = 1;
        END;
    """)
    if not existing:
        # Additive migration: original IDs, answers, timestamps and categories stay intact.
        conn.execute("""
            INSERT OR IGNORE INTO practice_review_state(entry_id, first_wrong_at, due_at)
            SELECT id, created_at, created_at + 86400 FROM notebook_entries
            WHERE is_correct = 0 AND COALESCE(result, '') NOT IN ('ungraded', 'voided')
        """)
    # Questions withdrawn before the trigger for them existed.
    conn.execute("""
        UPDATE practice_review_state SET is_mistake = 0
        WHERE is_mistake = 1
            AND entry_id IN (SELECT id FROM notebook_entries WHERE result = 'voided')
    """)


def set_paused(conn: sqlite3.Connection, entry_id: int, paused: bool) -> None:
    """Take a question out of the reviews, or bring it back when it was due."""
    conn.execute(
        """INSERT INTO practice_review_state(entry_id, is_mistake, first_wrong_at, due_at, paused)
        SELECT id, 0, created_at, created_at, ? FROM notebook_entries WHERE id = ?
        ON CONFLICT(entry_id) DO UPDATE SET paused = excluded.paused""",
        (int(paused), entry_id),
    )


def _legacy_state(row: dict | None, entry: dict, now: float):
    """Retention state for a question that has none yet.

    A row from the retired scheduler keeps its stored due time; its interval
    becomes the starting stability. A question never reviewed starts from the
    same due time the queue already showed for it.
    """
    from deeptutor.learning.models import KnowledgeType, RepetitionState
    from deeptutor.learning.scheduler import (
        DEFAULT_DESIRED_RETENTION,
        SpacedRepetitionScheduler,
    )

    scheduler = SpacedRepetitionScheduler()
    if row and row.get("retention_json"):
        return RepetitionState.model_validate_json(row["retention_json"])
    reviewed = bool(row and int(row.get("review_count") or 0))
    if row and row.get("due_at") is not None and (reviewed or not entry.get("is_correct")):
        due = float(row["due_at"])
        interval = float(row.get("interval_days") or 1)
        anchor = row.get("last_review_at") or row.get("first_wrong_at") or entry.get("created_at")
    elif entry.get("is_correct"):
        due = float(entry.get("updated_at") or now) + 3 * DAY
        interval = 3.0
        anchor = entry.get("updated_at")
    else:
        due = float(entry.get("created_at") or now)
        interval = 1.0
        anchor = entry.get("created_at")
    state = RepetitionState(
        next_review_at=due,
        stability=scheduler._stability_from_interval(interval, DEFAULT_DESIRED_RETENTION),
        review_count=int((row or {}).get("review_count") or 0),
        lapse_count=int((row or {}).get("lapses") or 0),
        last_review_at=(row or {}).get("last_review_at"),
        last_scheduled_at=float(anchor) if anchor is not None else None,
    )
    return scheduler.hydrate(state, KnowledgeType.MEMORY)


def objective_due_from_store(store=None) -> ObjectiveDue:
    """Resolve objective due times from the Mastery learning store."""

    def resolve(keys: set[ObjectiveKey]) -> dict[ObjectiveKey, float]:
        nonlocal store
        if not keys:
            return {}
        if store is None:
            from deeptutor.learning.assessment import _get_learning_store

            store = _get_learning_store()
        due: dict[ObjectiveKey, float] = {}
        for path_id in sorted({path for path, _ in keys}):
            try:
                progress = store.load(path_id)
            except (OSError, ValueError):
                logger.warning("Practice could not read mastery path %s", path_id, exc_info=True)
                continue
            if progress is None:
                continue
            for key in keys:
                if key[0] != path_id:
                    continue
                state = progress.repetition_states.get(key[1])
                if state is not None:
                    due[key] = float(state.next_review_at)
        return due

    return resolve


class PracticeStore:
    def __init__(self, db_path: Path, *, objective_due: ObjectiveDue | None = None, learning_store=None):
        self.db_path = db_path
        self._learning_store = learning_store
        self._objective_due = objective_due or objective_due_from_store(learning_store)

    @contextmanager
    def connect(self):
        conn = open_database(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _scope(session_ids: list[str] | None) -> tuple[str, list]:
        # Independent imports/document questions have no chat to delete. They
        # stay visible in the global bank, while an explicit course/session
        # scope continues to select conversation-backed entries only.
        sql = "(n.session_id IS NULL OR s.deleted_at IS NULL)"
        params: list = []
        if session_ids is not None:
            sql += " AND n.session_id IN (" + (",".join("?" for _ in session_ids) or "NULL") + ")"
            params.extend(session_ids)
        return sql, params

    def _due_rows(self, conn: sqlite3.Connection, scope: str, params: list) -> list[tuple[float, int]]:
        """(effective due time, entry id) for every question in scope that is not paused.

        Linked questions follow their objective; everything else follows its
        own stored state (ADR 0019).
        """
        rows = conn.execute(
            f"""
            SELECT n.id, n.mastery_path_id AS path_id, n.knowledge_point_id AS kp_id,
                {_LINKED_SQL} AS linked, {_DUE_AT_SQL} AS own_due
            FROM notebook_entries n LEFT JOIN sessions s ON s.id = n.session_id
            LEFT JOIN practice_review_state r ON r.entry_id = n.id
            WHERE {scope} AND NOT {PAUSED_SQL}
        """,  # nosec B608 - fixed scope SQL; values bound
            params,
        ).fetchall()
        keys = {(row["path_id"], row["kp_id"]) for row in rows if row["linked"]}
        objective_due = self._objective_due(keys) if keys else {}
        result = []
        for row in rows:
            due = objective_due.get((row["path_id"], row["kp_id"])) if row["linked"] else None
            result.append((float(row["own_due"] if due is None else due), int(row["id"])))
        return result

    def overview(
        self, timezone: str, session_ids: list[str] | None = None, now: float | None = None
    ) -> dict:
        now = time.time() if now is None else now
        start, end = day_bounds(timezone, now)
        scope, params = self._scope(session_ids)
        with self.connect() as conn:
            row = conn.execute(
                f"""
                SELECT COUNT(*) AS total, COALESCE(SUM(r.is_mistake = 1), 0) AS mistakes,
                    COALESCE(SUM({PAUSED_SQL}), 0) AS paused
                FROM notebook_entries n LEFT JOIN sessions s ON s.id = n.session_id
                LEFT JOIN practice_review_state r ON r.entry_id = n.id WHERE {scope}
            """,  # nosec B608 - fixed scope SQL; values bound
                params,
            ).fetchone()
            dues = [due for due, _ in self._due_rows(conn, scope, params)]
            completed = conn.execute(
                f"""
                SELECT COUNT(DISTINCT e.entry_id) FROM practice_review_events e
                JOIN notebook_entries n ON n.id = e.entry_id LEFT JOIN sessions s ON s.id = n.session_id
                WHERE e.reviewed_at >= ? AND e.reviewed_at < ? AND {scope}
            """,  # nosec B608 - fixed scope SQL; values bound
                [start, end, *params],
            ).fetchone()[0]  # nosec B608
        return {
            "total": row["total"],
            "mistakes": row["mistakes"],
            "due": sum(due <= now for due in dues),
            "overdue": sum(due <= start for due in dues),
            "paused": row["paused"],
            "next_due_at": min(dues, default=None),
            "reviewed_today": completed,
            "day_end": end,
            "timezone": timezone,
        }

    def analytics(
        self,
        timezone: str,
        days: int = 30,
        session_ids: list[str] | None = None,
        now: float | None = None,
    ) -> dict:
        from .analytics import analytics

        scope, params = self._scope(session_ids)
        with self.connect() as conn:
            return analytics(
                conn, timezone, days, time.time() if now is None else now, scope, params
            )

    def queue(
        self,
        timezone: str,
        session_ids: list[str] | None = None,
        category_id: int | None = None,
        limit: int = 20,
        now: float | None = None,
    ) -> list[int]:
        now = time.time() if now is None else now
        day_bounds(timezone, now)
        scope, params = self._scope(session_ids)
        if category_id is not None:
            scope += " AND EXISTS(SELECT 1 FROM notebook_entry_categories c WHERE c.entry_id=n.id AND c.category_id=?)"
            params.append(category_id)
        with self.connect() as conn:
            due = sorted(item for item in self._due_rows(conn, scope, params) if item[0] <= now)
        return [entry_id for _, entry_id in due[:limit]]

    def due_entries(
        self, session_ids: list[str] | None = None, now: float | None = None
    ) -> list[dict]:
        """Due questions with the fields the Today view groups by."""
        now = time.time() if now is None else now
        scope, params = self._scope(session_ids)
        with self.connect() as conn:
            due = {entry_id: at for at, entry_id in self._due_rows(conn, scope, params) if at <= now}
            if not due:
                return []
            marks = ",".join("?" for _ in due)
            rows = conn.execute(
                f"""SELECT n.id, n.question, n.source, n.material_title, n.mastery_path_id,
                    n.knowledge_point_id, COALESCE(r.is_mistake, 0) AS is_mistake
                    FROM notebook_entries n LEFT JOIN practice_review_state r ON r.entry_id=n.id
                    WHERE n.id IN ({marks})""",  # nosec B608 - placeholders only
                list(due),
            ).fetchall()
        return sorted(
            ({**dict(row), "due_at": due[row["id"]]} for row in rows),
            key=lambda item: (item["due_at"], item["id"]),
        )

    def next_reviews(self, entry_ids: list[int]) -> dict[int, float]:
        """When each question comes back; a paused one is left out."""
        if not entry_ids:
            return {}
        marks = ",".join("?" for _ in entry_ids)
        with self.connect() as conn:
            rows = self._due_rows(conn, f"n.id IN ({marks})", list(entry_ids))
        return {entry_id: due for due, entry_id in rows}

    def state(self, entry_id: int) -> dict:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM practice_review_state WHERE entry_id=?", (entry_id,)
            ).fetchone()
            entry = conn.execute(
                "SELECT mastery_path_id, knowledge_point_id FROM notebook_entries WHERE id=?",
                (entry_id,),
            ).fetchone()
        result = (
            {
                key: value
                for key, value in dict(row).items()
                if key not in {"retention_json", "interval_days", "ease", "streak"}
            }
            if row
            else {
                "entry_id": entry_id,
                "is_mistake": 0,
                "version": 0,
                "review_count": 0,
                "due_at": None,
            }
        )
        linked = bool(entry and entry["mastery_path_id"] and entry["knowledge_point_id"])
        result["due_at"] = self.next_reviews([entry_id]).get(entry_id, result["due_at"])
        result["scheduled_by"] = "objective" if linked else "question"
        return result

    def is_visible(self, entry_id: int) -> bool:
        with self.connect() as conn:
            return (
                conn.execute(
                    """SELECT 1 FROM notebook_entries n LEFT JOIN sessions s ON s.id=n.session_id
                WHERE n.id=? AND (n.session_id IS NULL OR s.deleted_at IS NULL)""",
                    (entry_id,),
                ).fetchone()
                is not None
            )

    def _linked_objective(self, entry: dict) -> tuple[str, str] | None:
        path_id = str(entry.get("mastery_path_id") or "")
        kp_id = str(entry.get("knowledge_point_id") or "")
        if not path_id or not kp_id:
            return None
        key = (path_id, kp_id)
        # The objective must still exist; otherwise the question schedules itself.
        from deeptutor.learning.policy import find_knowledge_point

        store = self._learning_store
        if store is None:
            from deeptutor.learning.assessment import _get_learning_store

            store = _get_learning_store()
        try:
            progress = store.load(path_id)
        except (OSError, ValueError):
            return None
        if progress is None or find_knowledge_point(progress, kp_id)[0] is None:
            return None
        return key

    @staticmethod
    def _attempt(entry: dict, request_id: str, rating: str, answer: str, now: float,
                 linked: tuple[str, str] | None) -> dict:
        result, quality = rating_evidence(rating)
        origin_type = entry.get("origin_type") or (
            "conversation" if entry.get("session_id") else "external_import"
        )
        origin_ref = entry.get("origin_ref") or entry.get("session_id") or f"legacy:{entry['id']}"
        return {
            "attempt_id": f"practice:{request_id}",
            "session_id": entry.get("session_id") or "",
            "origin_type": origin_type,
            "origin_ref": origin_ref,
            "turn_id": entry.get("turn_id") or "",
            "question_id": entry.get("question_id") or str(entry["id"]),
            "question": entry.get("question") or "",
            "question_type": entry.get("question_type") or "",
            "source": "practice_review",
            "assessment_type": "review",
            "user_answer": answer,
            "result": result,
            "is_correct": result == "correct",
            "quality": quality,
            "mastery_path_id": linked[0] if linked else "",
            "knowledge_point_id": linked[1] if linked else "",
            "created_at": now,
            "occurred_at": now,
            "rating": rating,
        }

    def review(
        self,
        entry_id: int,
        request_id: str,
        version: int,
        rating: Rating,
        answer: str,
        now: float | None = None,
        *,
        self_report: bool = False,
    ) -> dict:
        from deeptutor.learning.models import KnowledgeType, LearningEvidence
        from deeptutor.learning.scheduler import SpacedRepetitionScheduler

        now = time.time() if now is None else now
        result, quality = rating_evidence(rating)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = conn.execute(
                "SELECT * FROM practice_review_events WHERE request_id=?", (request_id,)
            ).fetchone()
            if previous:
                if (
                    previous["entry_id"] != entry_id
                    or previous["rating"] != rating
                    or previous["answer"] != answer
                    or bool(json.loads(previous["outcome_json"]).get("self_report")) != self_report
                ):
                    raise ReviewConflict(
                        "This submission ID was already used for a different answer"
                    )
                replay = json.loads(previous["outcome_json"])
            else:
                replay = None
            if replay is None:
                entry_row = conn.execute(
                    """SELECT n.* FROM notebook_entries n LEFT JOIN sessions s ON s.id=n.session_id
                    WHERE n.id=? AND (n.session_id IS NULL OR s.deleted_at IS NULL)""",
                    (entry_id,),
                ).fetchone()
                if not entry_row:
                    raise LookupError("Question not found")
                entry = dict(entry_row)
                row = conn.execute(
                    "SELECT * FROM practice_review_state WHERE entry_id=?", (entry_id,)
                ).fetchone()
                state_row = dict(row) if row else None
                current_version = int(state_row["version"]) if state_row else 0
                if current_version != version:
                    raise ReviewConflict(
                        "This question changed in another tab. Reload it before reviewing again."
                    )
                # Objective answers are checked again at the transaction boundary.
                correct = None if self_report else check_answer(entry, answer)
                if correct is False and rating != "again":
                    raise ValueError("An incorrect answer must be reviewed again")
                linked = self._linked_objective(entry)
                retention = _legacy_state(state_row, entry, now)
                if linked is None:
                    SpacedRepetitionScheduler().schedule_review(
                        retention,
                        KnowledgeType.MEMORY,
                        LearningEvidence(
                            evidence_id=f"practice:{request_id}",
                            knowledge_point_id="",
                            timestamp=now,
                            source="practice_review",
                            assessment_type="review",
                            result=result,
                            quality=quality,
                        ),
                        now=now,
                    )
                    due_at = retention.next_review_at
                else:
                    # Provisional until the objective is rescheduled after commit.
                    due_at = float(state_row["due_at"]) if state_row else now + DAY
                mistake = bool(state_row and state_row.get("is_mistake")) or rating == "again"
                first_wrong = (
                    state_row["first_wrong_at"]
                    if state_row and state_row.get("is_mistake")
                    else now
                )
                review_count = int((state_row or {}).get("review_count") or 0) + 1
                lapses = int((state_row or {}).get("lapses") or 0) + (rating == "again")
                conn.execute(
                    """
                    INSERT INTO practice_review_state(entry_id, is_mistake, first_wrong_at, due_at,
                        lapses, review_count, last_review_at, version, retention_json)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(entry_id) DO UPDATE SET is_mistake=excluded.is_mistake,
                        first_wrong_at=excluded.first_wrong_at, due_at=excluded.due_at,
                        lapses=excluded.lapses, review_count=excluded.review_count,
                        last_review_at=excluded.last_review_at, version=excluded.version,
                        retention_json=excluded.retention_json
                """,
                    (
                        entry_id,
                        int(mistake),
                        first_wrong,
                        due_at,
                        lapses,
                        review_count,
                        now,
                        current_version + 1,
                        None if linked else retention.model_dump_json(),
                    ),
                )
                if rating == "again":
                    conn.execute("UPDATE notebook_entries SET resolved=0 WHERE id=?", (entry_id,))
                    set_paused(conn, entry_id, False)
                attempt = self._attempt(entry, request_id, rating, answer, now, linked)
                conn.execute(
                    """INSERT OR IGNORE INTO assessment_attempts (
                        attempt_id, notebook_entry_id, session_id, origin_type, origin_ref,
                        turn_id, question_id, source, assessment_type, result,
                        mastery_path_id, knowledge_point_id, occurred_at, assessment_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        attempt["attempt_id"],
                        entry_id,
                        entry.get("session_id"),
                        attempt["origin_type"],
                        attempt["origin_ref"],
                        attempt["turn_id"],
                        attempt["question_id"],
                        attempt["source"],
                        attempt["assessment_type"],
                        attempt["result"],
                        attempt["mastery_path_id"],
                        attempt["knowledge_point_id"],
                        now,
                        json.dumps(attempt, ensure_ascii=False),
                    ),
                )
                outcome = {
                    "entry_id": entry_id,
                    "due_at": due_at,
                    "review_count": review_count,
                    "lapses": lapses,
                    "last_review_at": now,
                    "version": current_version + 1,
                    "is_mistake": mistake,
                    "correct": correct,
                    "rating": rating,
                    "self_report": self_report,
                    "scheduled_by": "objective" if linked else "question",
                    "attempt_id": attempt["attempt_id"],
                }
                conn.execute(
                    "INSERT INTO practice_review_events VALUES(?, ?, ?, ?, ?, ?)",
                    (request_id, entry_id, rating, answer, now, json.dumps(outcome)),
                )
        outcome = replay or outcome
        if outcome.get("scheduled_by") == "objective":
            outcome = self._apply_objective(outcome)
        return outcome

    def _apply_objective(self, outcome: dict) -> dict:
        """Feed a committed review to its objective and mirror the new due time.

        Safe to repeat: the objective ignores an evidence id it already has.
        A failure here leaves the attempt pending for the startup reconciler.
        """
        from deeptutor.learning.assessment import (
            AssessmentRecord,
            _apply_linked_retention,
        )

        attempt_id = str(outcome.get("attempt_id") or "")
        with self.connect() as conn:
            row = conn.execute(
                "SELECT assessment_json, linked_applied FROM assessment_attempts WHERE attempt_id=?",
                (attempt_id,),
            ).fetchone()
        if row is None:
            return outcome
        attempt = json.loads(row["assessment_json"])
        key = (attempt["mastery_path_id"], attempt["knowledge_point_id"])
        try:
            if not row["linked_applied"]:
                _apply_linked_retention(
                    AssessmentRecord.model_validate(attempt),
                    result=attempt["result"],
                    attempt_id=attempt_id,
                    learning_store=self._learning_store,
                )
                with self.connect() as conn:
                    conn.execute(
                        "UPDATE assessment_attempts SET linked_applied=1 WHERE attempt_id=?",
                        (attempt_id,),
                    )
        except Exception:
            logger.warning("Practice review %s awaits objective reconciliation", attempt_id, exc_info=True)
            return {**outcome, "objective_pending": True}
        due = self._objective_due({key}).get(key)
        if due is not None:
            with self.connect() as conn:
                conn.execute(
                    "UPDATE practice_review_state SET due_at=? WHERE entry_id=?",
                    (due, outcome["entry_id"]),
                )
            outcome = {**outcome, "due_at": due}
        return outcome

    def stage_import(
        self, filename: str, target: str, questions: list[dict], course_id: str = ""
    ) -> str:
        token, now = uuid.uuid4().hex, time.time()
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM practice_imports WHERE created_at < ? AND result_json IS NULL",
                (now - DAY,),
            )
            conn.execute(
                "INSERT INTO practice_imports VALUES(?, ?, ?, ?, ?, NULL)",
                (
                    token,
                    filename[:200],
                    target,
                    json.dumps(
                        {"questions": questions, "course_id": course_id}, ensure_ascii=False
                    ),
                    now,
                ),
            )
        return token

    def commit_import(self, token: str) -> dict:
        now = time.time()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            staged = conn.execute(
                "SELECT * FROM practice_imports WHERE token=?", (token,)
            ).fetchone()
            if not staged:
                raise LookupError("Import preview not found. Select the file again.")
            if staged["result_json"]:
                return json.loads(staged["result_json"])
            if now - staged["created_at"] > DAY:
                raise ValueError("Import preview expired. Select the file again.")
            payload = json.loads(staged["payload_json"])
            questions = payload if isinstance(payload, list) else payload["questions"]
            # All practice-file imports share one durable origin namespace.
            # ``question_id`` is a content hash, so re-importing the same
            # question remains idempotent without tying ownership to an
            # ephemeral preview receipt or a synthetic chat session.
            origin_ref = "practice-import"
            created, skipped = 0, 0
            for question in questions:
                # An answer of the learner's own that the file holds counts as one.
                said = question["user_answer"]
                graded = check_answer(question, said) if said else None
                if staged["target"] == "mistakes":
                    graded = False
                result = {True: "correct", False: "incorrect", None: "ungraded"}[graded]
                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO notebook_entries(
                        session_id, origin_type, origin_ref, question_id, question, question_type,
                        options_json, correct_answer, explanation, difficulty, user_answer, source,
                        result, is_correct, resolved, assessment_type, created_at, updated_at,
                        material_title, material_id)
                    VALUES(NULL, 'external_import', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'import', ?, ?, ?, 'quiz',
                           ?, ?, ?, ?)
                """,
                    (
                        origin_ref,
                        question["question_id"],
                        question["question"],
                        question["question_type"],
                        json.dumps(question["options"], ensure_ascii=False),
                        question["correct_answer"],
                        question["explanation"],
                        question["difficulty"],
                        question["user_answer"],
                        result,
                        int(graded is True),
                        int(graded is True),
                        now,
                        now,
                        staged["filename"],
                        "import:" + token,
                    ),
                )
                created += cursor.rowcount
                skipped += 1 - cursor.rowcount
                entry_id = conn.execute(
                    """SELECT id FROM notebook_entries
                    WHERE origin_type='external_import' AND origin_ref=?
                      AND question_id=? AND turn_id=''""",
                    (origin_ref, question["question_id"]),
                ).fetchone()[0]
                if staged["target"] == "mistakes":
                    conn.execute(
                        "INSERT OR IGNORE INTO practice_review_state(entry_id, first_wrong_at, due_at) VALUES(?, ?, ?)",
                        (entry_id, now, now + DAY),
                    )
                    conn.execute(
                        """UPDATE practice_review_state SET is_mistake=1, first_wrong_at=?,
                            due_at=?, interval_days=1, version=version+1
                            WHERE entry_id=? AND is_mistake=0""",
                        (now, now + DAY, entry_id),
                    )
                for tag in question["tags"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO notebook_categories(name, created_at) VALUES(?, ?)",
                        (tag, now),
                    )
                    conn.execute(
                        "INSERT OR IGNORE INTO notebook_entry_categories(entry_id, category_id) SELECT ?, id FROM notebook_categories WHERE name=?",
                        (entry_id, tag),
                    )
            result = {"created": created, "duplicates": skipped, "total": created + skipped}
            conn.execute(
                "UPDATE practice_imports SET result_json=?, payload_json='[]' WHERE token=?",
                (json.dumps(result), token),
            )
        return result
