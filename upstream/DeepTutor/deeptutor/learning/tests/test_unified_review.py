"""ADR 0019: one learning record and one review algorithm across surfaces.

These follow what a learner actually does: a wrong answer in a Mastery lesson,
a later review on the practice page, a retry after a dropped connection, an
old database from the SM-2 era, and an objective that was deleted later.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sqlite3
import time

import pytest

from deeptutor.learning.assessment import (
    AssessmentRecord,
    reconcile_linked_assessments,
    record_assessment,
)
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
)
from deeptutor.learning.scheduler import SpacedRepetitionScheduler
from deeptutor.learning.storage import LearningStore
from deeptutor.services.practice.storage import PracticeStore
from deeptutor.services.session.sqlite_store import SQLiteSessionStore

DAY = 86400.0


@pytest.fixture
def sessions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SQLiteSessionStore:
    instance = SQLiteSessionStore(db_path=tmp_path / "notebook.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: instance)
    asyncio.run(instance.create_session(title="S", session_id="session-1"))
    return instance


@pytest.fixture
def learning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LearningStore:
    store = LearningStore(root=tmp_path / "learning")
    store.save(
        LearningProgress(
            book_id="path-1",
            modules=[
                LearningModule(
                    id="module-1",
                    name="Enzymes",
                    order=0,
                    knowledge_points=[
                        KnowledgePoint(
                            id="kp-1",
                            name="Michaelis constant",
                            type=KnowledgeType.CONCEPT,
                            module_id="module-1",
                        )
                    ],
                )
            ],
            knowledge_types={"kp-1": KnowledgeType.CONCEPT},
        )
    )
    monkeypatch.setattr("deeptutor.learning.assessment._get_learning_store", lambda: store)
    return store


def _practice(sessions: SQLiteSessionStore, learning: LearningStore) -> PracticeStore:
    return PracticeStore(sessions.db_path, learning_store=learning)


def _mastery_mistake(now: float, question_id: str = "q-1") -> AssessmentRecord:
    return AssessmentRecord(
        session_id="session-1",
        turn_id="turn-1",
        question_id=question_id,
        question="What does a low Km mean?",
        question_type="short",
        user_answer="Low affinity",
        correct_answer="High affinity for the substrate",
        result="incorrect",
        is_correct=False,
        source="mastery_path",
        assessment_type="quiz",
        mastery_path_id="path-1",
        knowledge_point_id="kp-1",
        quality=0.0,
        created_at=now,
        updated_at=now,
    )


def _schedule_objective(learning: LearningStore, due_at: float, now: float) -> None:
    """What the Mastery tools do to the objective after the wrong answer."""

    def apply(tx):
        scheduler = SpacedRepetitionScheduler()
        state = scheduler.get_initial_state(KnowledgeType.CONCEPT, now=now)
        state.next_review_at = due_at
        tx.progress.repetition_states["kp-1"] = state
        tx.progress.review_queue = scheduler.build_review_queue(tx.progress, now=now)
        tx.touch()
        return True

    learning.mutate("path-1", apply)


def _entry_id(sessions: SQLiteSessionStore, question_id: str = "q-1") -> int:
    entry = asyncio.run(sessions.find_notebook_entry("session-1", question_id, turn_id="turn-1"))
    assert entry is not None
    return int(entry["id"])


def _attempts(sessions: SQLiteSessionStore) -> list[sqlite3.Row]:
    conn = sqlite3.connect(sessions.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM assessment_attempts ORDER BY occurred_at, attempt_id"
        ).fetchall()
    finally:
        conn.close()


def test_mastery_mistake_is_due_when_its_objective_is_due_not_a_day_later(sessions, learning):
    now = time.time()
    asyncio.run(record_assessment(_mastery_mistake(now)))
    _schedule_objective(learning, due_at=now + 5 * DAY, now=now)
    practice = _practice(sessions, learning)
    entry_id = _entry_id(sessions)

    # The retired scheduler would have made it due one day after the mistake.
    assert practice.queue("UTC", now=now + 2 * DAY) == []
    assert practice.overview("UTC", now=now + 2 * DAY)["due"] == 0
    assert practice.queue("UTC", now=now + 5 * DAY + 1) == [entry_id]
    assert practice.state(entry_id)["scheduled_by"] == "objective"
    assert practice.state(entry_id)["due_at"] == pytest.approx(now + 5 * DAY)


def test_practice_review_of_a_mastery_mistake_is_evidence_for_the_objective(sessions, learning):
    now = time.time() - 6 * DAY
    asyncio.run(record_assessment(_mastery_mistake(now)))
    _schedule_objective(learning, due_at=now + DAY, now=now)
    practice = _practice(sessions, learning)
    entry_id = _entry_id(sessions)
    review_at = now + 2 * DAY

    outcome = practice.review(entry_id, "req-good-0000000001", 0, "good", "", review_at, self_report=True)

    progress = learning.load("path-1")
    evidence = [item for item in progress.learning_evidence if item.source == "practice_review"]
    assert [item.evidence_id for item in evidence] == ["practice:req-good-0000000001"]
    assert progress.repetition_states["kp-1"].next_review_at > review_at
    assert outcome["scheduled_by"] == "objective"
    assert outcome["due_at"] == pytest.approx(progress.repetition_states["kp-1"].next_review_at)
    assert "mastered" not in outcome
    # One shared record: the practice review sits in the attempt log, applied once.
    review_rows = [row for row in _attempts(sessions) if row["source"] == "practice_review"]
    assert len(review_rows) == 1
    assert review_rows[0]["linked_applied"] == 1
    assert review_rows[0]["knowledge_point_id"] == "kp-1"
    # And it left the queue until the objective is due again.
    assert entry_id not in practice.queue("UTC", now=review_at + 60)


def test_a_lost_response_retried_with_the_same_id_counts_once(sessions, learning):
    now = time.time() - 6 * DAY
    asyncio.run(record_assessment(_mastery_mistake(now)))
    _schedule_objective(learning, due_at=now + DAY, now=now)
    practice = _practice(sessions, learning)
    entry_id = _entry_id(sessions)

    first = practice.review(entry_id, "req-retry-000000001", 0, "again", "Low affinity", now + 2 * DAY)
    again = practice.review(entry_id, "req-retry-000000001", 0, "again", "Low affinity", now + 2 * DAY)

    assert first["due_at"] == pytest.approx(again["due_at"])
    progress = learning.load("path-1")
    assert sum(item.source == "practice_review" for item in progress.learning_evidence) == 1
    assert progress.repetition_states["kp-1"].lapse_count == 1


def test_unlinked_question_uses_the_shared_retention_scheduler(sessions, learning):
    now = time.time() - 30 * DAY
    asyncio.run(
        sessions.upsert_notebook_entries(
            None,
            [
                {
                    "origin_type": "external_import",
                    "origin_ref": "practice-import",
                    "question_id": "imported-1",
                    "question": "Name the rate-limiting enzyme of glycolysis.",
                    "question_type": "short_answer",
                    "correct_answer": "Phosphofructokinase-1",
                    "is_correct": False,
                    "result": "incorrect",
                    "source": "import",
                }
            ],
        )
    )
    practice = _practice(sessions, learning)
    entry_id = practice.queue("UTC", now=now + 400 * DAY)[0]

    lapse = practice.review(entry_id, "req-lapse-000000001", 0, "again", "", now, self_report=True)
    passed = practice.review(entry_id, "req-pass-0000000001", 1, "good", "", now + 3 * DAY, self_report=True)

    assert lapse["scheduled_by"] == passed["scheduled_by"] == "question"
    assert passed["due_at"] > now + 3 * DAY
    conn = sqlite3.connect(sessions.db_path)
    try:
        retention = json.loads(
            conn.execute(
                "SELECT retention_json FROM practice_review_state WHERE entry_id=?", (entry_id,)
            ).fetchone()[0]
        )
    finally:
        conn.close()
    assert retention["stability"] > 0
    assert retention["lapse_count"] == 1
    assert retention["next_review_at"] == pytest.approx(passed["due_at"])
    sources = [row["source"] for row in _attempts(sessions)]
    assert sources.count("practice_review") == 2


def test_sm2_era_rows_keep_their_due_time_until_the_next_review(sessions, learning):
    now = time.time()
    asyncio.run(
        sessions.upsert_notebook_entries(
            None,
            [
                {
                    "origin_type": "external_import",
                    "origin_ref": "practice-import",
                    "question_id": "legacy-1",
                    "question": "Legacy",
                    "question_type": "short_answer",
                    "correct_answer": "x",
                    "is_correct": False,
                    "result": "incorrect",
                    "source": "import",
                }
            ],
        )
    )
    conn = sqlite3.connect(sessions.db_path)
    try:
        entry_id = conn.execute("SELECT id FROM notebook_entries").fetchone()[0]
        conn.execute(
            """UPDATE practice_review_state SET due_at=?, interval_days=7, ease=2.5, streak=2,
            review_count=3, last_review_at=?, version=4, retention_json=NULL WHERE entry_id=?""",
            (now + 2 * DAY, now - 5 * DAY, entry_id),
        )
        conn.commit()
        before = conn.execute("SELECT * FROM practice_review_state").fetchall()
    finally:
        conn.close()
    practice = _practice(sessions, learning)

    # Reads neither move the due date nor write anything.
    assert practice.queue("UTC", now=now + DAY) == []
    assert practice.overview("UTC", now=now + 2 * DAY + 1)["due"] == 1
    conn = sqlite3.connect(sessions.db_path)
    try:
        assert conn.execute("SELECT * FROM practice_review_state").fetchall() == before
    finally:
        conn.close()

    outcome = practice.review(entry_id, "req-legacy-00000001", 4, "good", "", now + 2 * DAY, self_report=True)
    # A seven-day item recalled on time grows beyond its old interval.
    assert outcome["due_at"] - (now + 2 * DAY) > 7 * DAY


def test_a_deleted_objective_hands_the_question_its_own_schedule(sessions, learning):
    now = time.time() - 6 * DAY
    asyncio.run(record_assessment(_mastery_mistake(now)))
    practice = _practice(sessions, learning)
    entry_id = _entry_id(sessions)
    learning.delete("path-1")

    outcome = practice.review(entry_id, "req-orphan-00000001", 0, "again", "Low affinity", now + 2 * DAY)

    assert outcome["scheduled_by"] == "question"
    assert not outcome.get("objective_pending")
    review = next(row for row in _attempts(sessions) if row["source"] == "practice_review")
    assert review["mastery_path_id"] == ""
    assert asyncio.run(reconcile_linked_assessments()) == (0, 0)


def test_an_interrupted_objective_update_is_finished_at_startup(sessions, learning, monkeypatch):
    now = time.time() - 6 * DAY
    asyncio.run(record_assessment(_mastery_mistake(now)))
    _schedule_objective(learning, due_at=now + DAY, now=now)
    practice = _practice(sessions, learning)
    entry_id = _entry_id(sessions)
    import deeptutor.learning.assessment as assessment

    original = assessment._apply_linked_retention

    def crash(*args, **kwargs):
        raise OSError("disk unplugged")

    monkeypatch.setattr(assessment, "_apply_linked_retention", crash)
    outcome = practice.review(entry_id, "req-crash-000000001", 0, "good", "", now + 2 * DAY, self_report=True)
    assert outcome["objective_pending"] is True
    assert not any(e.source == "practice_review" for e in learning.load("path-1").learning_evidence)

    monkeypatch.setattr(assessment, "_apply_linked_retention", original)
    assert asyncio.run(reconcile_linked_assessments()) == (1, 0)
    assert any(e.source == "practice_review" for e in learning.load("path-1").learning_evidence)


def test_wrong_objective_answer_cannot_be_rated_as_remembered(sessions, learning):
    now = time.time()
    asyncio.run(
        sessions.upsert_notebook_entries(
            None,
            [
                {
                    "origin_type": "external_import",
                    "origin_ref": "practice-import",
                    "question_id": "choice-1",
                    "question": "Which enzyme?",
                    "question_type": "single_choice",
                    "options": {"A": "Hexokinase", "B": "PFK-1"},
                    "correct_answer": "B",
                    "is_correct": False,
                    "result": "incorrect",
                    "source": "import",
                }
            ],
        )
    )
    practice = _practice(sessions, learning)
    entry_id = practice.queue("UTC", now=now + 2 * DAY)[0]
    with pytest.raises(ValueError):
        practice.review(entry_id, "req-wrong-000000001", 0, "good", "A", now + 2 * DAY)
    assert _attempts(sessions) == []
