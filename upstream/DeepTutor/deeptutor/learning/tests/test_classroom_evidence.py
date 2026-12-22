"""ADR 0021: classroom quiz answers count in the shared learning record.

A learner finishes a classroom lesson and answers its closing quiz: two choice
questions and one short answer graded by scoring points. The answers must
create review cards, count toward the objective the lesson was made for,
survive a resent report, and show up on Today.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sqlite3
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.learning.classroom_evidence import ClassroomAnswer, grade, record_classroom_answers
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
    TopicMetadata,
)
from deeptutor.learning.storage import LearningStore
from deeptutor.learning.today import build_today
from deeptutor.services.practice.storage import PracticeStore
from deeptutor.services.session.sqlite_store import SQLiteSessionStore

DAY = 86400.0


@pytest.fixture
def sessions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SQLiteSessionStore:
    instance = SQLiteSessionStore(db_path=tmp_path / "notebook.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: instance)
    return instance


@pytest.fixture
def learning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LearningStore:
    store = LearningStore(root=tmp_path / "learning")
    store.save(
        LearningProgress(
            book_id="cell",
            name="848 Cell biology",
            modules=[
                LearningModule(
                    id="m1",
                    name="Mitochondria",
                    order=0,
                    knowledge_points=[
                        KnowledgePoint(
                            id="atp",
                            name="ATP synthase",
                            type=KnowledgeType.CONCEPT,
                            module_id="m1",
                        )
                    ],
                )
            ],
            knowledge_types={"atp": KnowledgeType.CONCEPT},
        )
    )
    store.put_topic(TopicMetadata(path_id="cell", goal="Pass 848"), [])
    monkeypatch.setattr("deeptutor.learning.assessment._get_learning_store", lambda: store)
    return store


def _answer(question_id: str, **overrides) -> ClassroomAnswer:
    values = {
        "classroom_id": "room_1",
        "scene_id": "scene-final",
        "attempt_id": "attempt-1",
        "question_id": question_id,
        "question_type": "single",
        "question": f"Question {question_id}",
        "options": {"A": "Matrix", "B": "Inner membrane"},
        "correct_answer": "B",
        "analysis": "ATP synthase sits in the inner membrane.",
        "user_answer": "B",
        "earned": 10,
        "points": 10,
        "lesson_title": "Oxidative phosphorylation",
        "scene_title": "Lesson check",
        "final_check": True,
    }
    values.update(overrides)
    return ClassroomAnswer(**values)


def _attempts(sessions: SQLiteSessionStore) -> list[sqlite3.Row]:
    conn = sqlite3.connect(sessions.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM assessment_attempts ORDER BY attempt_id").fetchall()
    finally:
        conn.close()


def test_short_answers_are_graded_by_their_scoring_points():
    assert grade(_answer("s", question_type="short_answer", earned=9, points=10)) == ("correct", 0.9)
    assert grade(_answer("s", question_type="short_answer", earned=4, points=10)) == ("partial", 0.4)
    assert grade(_answer("s", question_type="short_answer", earned=0, points=10)) == ("incorrect", 0.0)
    assert grade(_answer("c", earned=0, points=10)) == ("incorrect", 0.0)
    assert grade(_answer("c", earned=10, points=10)) == ("correct", 1.0)


def test_closing_quiz_creates_review_cards_and_counts_toward_the_objective(sessions, learning):
    now = time.time()
    answers = [
        _answer("q1", mastery_path_id="cell", objective_id="atp", answered_at=now),
        _answer("q2", user_answer="A", earned=0, mastery_path_id="cell", objective_id="atp", answered_at=now),
        _answer(
            "q3",
            question_type="short_answer",
            options={},
            correct_answer="",
            user_answer="Protons flow back through it.",
            earned=6,
            points=10,
            comment="Mentions proton flow; misses the rotary mechanism.",
            mastery_path_id="cell",
            objective_id="atp",
            answered_at=now,
        ),
    ]

    outcomes = asyncio.run(record_classroom_answers(answers))

    assert all(outcome.attempt_recorded for outcome in outcomes)
    progress = learning.load("cell")
    classroom = [item for item in progress.learning_evidence if item.source == "classroom"]
    assert [item.result for item in classroom] == ["correct", "incorrect", "partial"]
    assert progress.repetition_states["atp"].review_count >= 1
    # The two wrong answers became practice cards, due when the objective is due.
    practice = PracticeStore(sessions.db_path, learning_store=learning)
    due = practice.due_entries(now=progress.repetition_states["atp"].next_review_at + 1)
    assert sorted(entry["question"] for entry in due if entry["is_mistake"]) == [
        "Question q2",
        "Question q3",
    ]
    # And they are on Today as recent mistakes.
    today = build_today(learning_store=learning, session_db=sessions.db_path, now=now + 60)
    assert {item["question"] for item in today["recent_mistakes"]} == {"Question q2", "Question q3"}


def test_a_resent_report_is_counted_once(sessions, learning):
    answer = _answer("q1", user_answer="A", earned=0, mastery_path_id="cell", objective_id="atp")
    first = asyncio.run(record_classroom_answers([answer]))
    again = asyncio.run(record_classroom_answers([answer]))
    assert first[0].attempt_recorded is True and again[0].attempt_recorded is False
    assert len(_attempts(sessions)) == 1
    assert sum(e.source == "classroom" for e in learning.load("cell").learning_evidence) == 1


def test_retaking_the_quiz_adds_a_new_attempt_to_the_same_card(sessions, learning):
    asyncio.run(record_classroom_answers([_answer("q1", user_answer="A", earned=0)]))
    asyncio.run(record_classroom_answers([_answer("q1", attempt_id="attempt-2")]))
    rows = _attempts(sessions)
    assert len(rows) == 2
    assert len({row["notebook_entry_id"] for row in rows}) == 1


def test_an_unlinked_lesson_still_creates_review_cards(sessions, learning):
    now = time.time()
    asyncio.run(record_classroom_answers([_answer("q1", user_answer="A", earned=0, answered_at=now)]))
    practice = PracticeStore(sessions.db_path, learning_store=learning)
    assert practice.queue("UTC", now=now + 2 * DAY)
    assert not any(e.source == "classroom" for e in learning.load("cell").learning_evidence)


def test_a_link_to_a_missing_objective_is_dropped_not_trusted(sessions, learning):
    (outcome,) = asyncio.run(
        record_classroom_answers(
            [_answer("q1", earned=0, user_answer="A", mastery_path_id="cell", objective_id="ghost")]
        )
    )
    assert "dropped_invalid_mastery_linkage" in outcome.diagnostics


def test_the_endpoint_validates_and_records(sessions, learning):
    from deeptutor.api.routers import question_notebook

    app = FastAPI()
    app.include_router(question_notebook.router, prefix="/api/question-notebook")
    client = TestClient(app)
    body = {"answers": [_answer("q1", user_answer="A", earned=0).model_dump()]}

    response = client.post("/api/question-notebook/classroom-assessments", json=body)
    assert response.status_code == 200
    assert response.json()["recorded"][0]["new"] is True
    assert client.post("/api/question-notebook/classroom-assessments", json=body).json()["recorded"][0]["new"] is False

    bad = {"answers": [{**body["answers"][0], "classroom_id": "../etc"}]}
    assert client.post("/api/question-notebook/classroom-assessments", json=bad).status_code == 422
    assert client.post("/api/question-notebook/classroom-assessments", json={"answers": []}).status_code == 422
