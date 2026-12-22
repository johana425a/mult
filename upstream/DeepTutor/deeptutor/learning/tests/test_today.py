"""ADR 0020: the Today view answers "what should I do now" from one record.

Scenarios follow a learner's day: they come back with reviews due from a
Mastery path and imported questions, they have a next concept waiting, and
they got something wrong yesterday evening.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import time

import pytest

from deeptutor.learning.assessment import AssessmentRecord, record_assessment
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
    TopicMetadata,
)
from deeptutor.learning.scheduler import SpacedRepetitionScheduler
from deeptutor.learning.storage import LearningStore
from deeptutor.learning.today import build_today
from deeptutor.services.practice.storage import PracticeStore
from deeptutor.services.session.sqlite_store import SQLiteSessionStore

DAY = 86400.0


@pytest.fixture
def sessions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SQLiteSessionStore:
    instance = SQLiteSessionStore(db_path=tmp_path / "notebook.db")
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: instance)
    asyncio.run(instance.create_session(title="S", session_id="session-1"))
    return instance


def _point(kp_id: str, name: str) -> KnowledgePoint:
    return KnowledgePoint(id=kp_id, name=name, type=KnowledgeType.CONCEPT, module_id="m1")


@pytest.fixture
def learning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LearningStore:
    store = LearningStore(root=tmp_path / "learning")
    store.save(
        LearningProgress(
            book_id="biochem",
            name="338 Biochemistry",
            modules=[
                LearningModule(
                    id="m1",
                    name="Enzymes",
                    order=0,
                    knowledge_points=[
                        _point("km", "Michaelis constant"),
                        _point("inhibition", "Competitive inhibition"),
                        _point("allostery", "Allosteric regulation"),
                    ],
                )
            ],
            knowledge_types={
                "km": KnowledgeType.CONCEPT,
                "inhibition": KnowledgeType.CONCEPT,
                "allostery": KnowledgeType.CONCEPT,
            },
        )
    )
    store.put_topic(TopicMetadata(path_id="biochem", goal="Pass 338"), [])
    monkeypatch.setattr("deeptutor.learning.assessment._get_learning_store", lambda: store)
    return store


def _schedule(learning: LearningStore, kp_id: str, due_at: float, now: float) -> None:
    def apply(tx):
        scheduler = SpacedRepetitionScheduler()
        state = scheduler.get_initial_state(KnowledgeType.CONCEPT, now=now)
        state.next_review_at = due_at
        state.last_review_at = now - 3 * DAY
        tx.progress.repetition_states[kp_id] = state
        tx.progress.mastery_levels[kp_id] = 0.9
        tx.progress.review_queue = scheduler.build_review_queue(tx.progress, now=now)
        tx.touch()

    learning.mutate("biochem", apply)


def _mastery_answer(kp_id: str, question_id: str, result: str, at: float) -> AssessmentRecord:
    return AssessmentRecord(
        session_id="session-1",
        turn_id=f"turn-{question_id}",
        question_id=question_id,
        question=f"Question about {kp_id}",
        user_answer="answer",
        result=result,
        is_correct=result == "correct",
        source="mastery_path",
        mastery_path_id="biochem",
        knowledge_point_id=kp_id,
        created_at=at,
        updated_at=at,
    )


def _import_mistake(sessions: SQLiteSessionStore, question_id: str) -> None:
    asyncio.run(
        sessions.upsert_notebook_entries(
            None,
            [
                {
                    "origin_type": "external_import",
                    "origin_ref": "practice-import",
                    "question_id": question_id,
                    "question": "Name the rate-limiting enzyme of glycolysis.",
                    "question_type": "short_answer",
                    "correct_answer": "PFK-1",
                    "is_correct": False,
                    "result": "incorrect",
                    "source": "import",
                }
            ],
        )
    )


def test_a_returning_learner_sees_one_merged_review_list(sessions, learning):
    now = time.time()
    # Two wrong questions on one objective, three days ago.
    asyncio.run(record_assessment(_mastery_answer("km", "q-km-1", "incorrect", now - 3 * DAY)))
    asyncio.run(record_assessment(_mastery_answer("km", "q-km-2", "incorrect", now - 3 * DAY)))
    _schedule(learning, "km", due_at=now - DAY, now=now)
    _schedule(learning, "inhibition", due_at=now + 4 * DAY, now=now)
    _import_mistake(sessions, "imported-1")

    today = build_today(learning_store=learning, session_db=sessions.db_path, now=now + 2 * DAY)

    objective = [item for item in today["reviews"] if item["kind"] == "objective"]
    loose = [item for item in today["reviews"] if item["kind"] == "questions"]
    # The objective appears once, carrying its saved wrong questions;
    # the not-yet-due objective does not appear.
    assert [item["objective_id"] for item in objective] == ["km"]
    assert objective[0]["question_count"] == 2
    assert objective[0]["path_name"] == "338 Biochemistry"
    assert len(loose) == 1 and loose[0]["question_count"] == 1


def test_next_concept_is_offered_even_when_reviews_are_due(sessions, learning):
    now = time.time()
    _schedule(learning, "km", due_at=now - DAY, now=now)

    today = build_today(learning_store=learning, session_db=sessions.db_path, now=now)

    assert [item["objective_id"] for item in today["reviews"]] == ["km"]
    (learn,) = today["learn_next"]
    assert learn["path_id"] == "biochem"
    assert learn["objective_id"] != "" and learn["action"] != "review"
    assert learn["total"] == 3


def test_recent_mistakes_cover_48_hours_and_drop_ones_answered_right_since(sessions, learning):
    now = time.time()
    asyncio.run(record_assessment(_mastery_answer("km", "yesterday", "incorrect", now - DAY)))
    asyncio.run(record_assessment(_mastery_answer("km", "last-week", "incorrect", now - 7 * DAY)))
    asyncio.run(record_assessment(_mastery_answer("inhibition", "fixed", "incorrect", now - DAY)))
    asyncio.run(record_assessment(_mastery_answer("inhibition", "fixed", "correct", now - 3600)))
    asyncio.run(record_assessment(_mastery_answer("allostery", "half", "partial", now - 7200)))

    today = build_today(learning_store=learning, session_db=sessions.db_path, now=now)

    questions = [item["question"] for item in today["recent_mistakes"]]
    assert questions == ["Question about allostery", "Question about km"]
    assert today["recent_mistakes"][0]["result"] == "partial"


def test_a_practice_review_moves_a_mistake_out_of_today(sessions, learning):
    now = time.time() - 6 * DAY
    asyncio.run(record_assessment(_mastery_answer("km", "q-km-1", "incorrect", now)))
    _schedule(learning, "km", due_at=now + DAY, now=now)
    practice = PracticeStore(sessions.db_path, learning_store=learning)
    entry_id = practice.queue("UTC", now=now + 2 * DAY)[0]
    before = build_today(learning_store=learning, session_db=sessions.db_path, now=now + 2 * DAY)
    assert before["reviews"][0]["question_ids"] == [entry_id]

    practice.review(entry_id, "req-today-00000001", 0, "good", "", now + 2 * DAY, self_report=True)

    after = build_today(learning_store=learning, session_db=sessions.db_path, now=now + 2 * DAY + 60)
    assert after["reviews"] == []
    assert after["answered_today"] >= 1


def test_an_empty_workspace_has_nothing_to_do(sessions, tmp_path):
    empty = LearningStore(root=tmp_path / "empty")
    today = build_today(learning_store=empty, session_db=sessions.db_path)
    assert today["reviews"] == today["learn_next"] == today["recent_mistakes"] == []


def test_today_reads_without_writing(sessions, learning):
    now = time.time()
    _schedule(learning, "km", due_at=now - DAY, now=now)
    _import_mistake(sessions, "imported-1")
    revision = learning.load("biochem").updated_at
    snapshot = Path(sessions.db_path).read_bytes()

    build_today(learning_store=learning, session_db=sessions.db_path, now=now)

    assert learning.load("biochem").updated_at == revision
    assert Path(sessions.db_path).read_bytes() == snapshot


def test_unknown_timezone_is_rejected(sessions, learning):
    with pytest.raises(ValueError):
        build_today(learning_store=learning, session_db=sessions.db_path, timezone="Mars/Base")


def test_today_endpoint_merges_workspaces_and_reports_offline_ones(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import dashboard

    def fake_today(**_kwargs):
        return {
            "reviews": [{"kind": "objective", "forgetting_risk": 0.4, "due_at": 1.0, "objective_id": "km"}],
            "learn_next": [{"objective_id": "next", "updated_at": 5.0}],
            "recent_mistakes": [{"entry_id": 1, "occurred_at": 3.0}],
            "answered_today": 2,
        }

    async def fake_indexes(reader):
        rows = await reader()
        return (
            [{**rows[0], "content_workspace_id": "", "content_workspace_name": ""},
             {**rows[0], "content_workspace_id": "ws-1", "content_workspace_name": "848"}],
            ["ws-offline"],
        )

    monkeypatch.setattr("deeptutor.learning.today.build_today", fake_today)
    monkeypatch.setattr("deeptutor.services.workspace.navigation.read_workspace_indexes", fake_indexes)
    app = FastAPI()
    app.include_router(dashboard.router, prefix="/api/dashboard")
    response = TestClient(app).get("/api/dashboard/today", params={"timezone": "Asia/Tokyo"})

    assert response.status_code == 200
    body = response.json()
    assert [item["content_workspace_id"] for item in body["reviews"]] == ["", "ws-1"]
    assert body["reviews"][1]["content_workspace_name"] == "848"
    assert body["answered_today"] == 4
    assert body["unavailable_workspaces"] == ["ws-offline"]
    assert TestClient(app).get("/api/dashboard/today", params={"timezone": "Nope/Zone"}).status_code == 422
