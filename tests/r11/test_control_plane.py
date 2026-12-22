from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.capabilities.mastery.loop import _control_requires_assess  # noqa: E402
from deeptutor.agents.loop.pipeline import mastery_tool_surface  # noqa: E402
from deeptutor.runtime.agentic.tool_dispatch import _mastery_tool_allowed  # noqa: E402
from deeptutor.learning.control_plane import (  # noqa: E402
    STATE_ACTIONS,
    TRANSITIONS,
    ControlState,
    apply_quiz_result,
    apply_transition,
    build_state,
    transition,
)
from deeptutor.learning.models import (  # noqa: E402
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
    PendingQuestion,
    RepetitionState,
    ReviewTask,
)


def progress(kp_type: str = "concept", mastered: bool = False) -> LearningProgress:
    module = LearningModule(
        id="m1",
        name="模块一",
        order=0,
        knowledge_points=[
            KnowledgePoint(id="k1", name="点一", type=kp_type, module_id="m1")
        ],
    )
    p = LearningProgress(book_id="b", modules=[module])
    p.current_module_id = "m1"
    p.mastery_levels = {"k1": 1.0 if mastered else 0.3}
    return p


class ControlPlaneTests(unittest.TestCase):
    def test_concept_starts_with_explain(self):
        state = build_state(progress("concept"))
        self.assertEqual(state.state_id, "study_explain")
        self.assertEqual(state.pending_action, "explain")

    def test_memory_never_requires_explain(self):
        state = build_state(progress("memory"))
        self.assertEqual(state.state_id, "study_quiz")
        self.assertNotIn("explain", state.allowed_actions)

    def test_wrong_quiz_enters_reteach_before_retry(self):
        state = build_state(progress("concept"))
        posted = transition(state, "explain_posted")
        self.assertTrue(posted.ok)
        wrong = transition(posted.state, "quiz_wrong")
        self.assertTrue(wrong.ok)
        self.assertEqual(wrong.state.state_id, "wrong_reteach")
        retry = transition(wrong.state, "quiz_correct")
        self.assertFalse(retry.ok)
        self.assertEqual(retry.next_action, "reteach")

    def test_illegal_event_returns_next_action(self):
        state = build_state(progress("concept"))
        result = transition(state, "ack_continue")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "illegal-transition")
        self.assertEqual(result.next_action, "explain")

    def test_every_state_declares_actions(self):
        for state_id in (
            "review_due",
            "study_explain",
            "study_quiz",
            "wrong_reteach",
            "micro_drill",
            "study_restate",
            "chapter_test",
            "assess",
            "module_summary",
            "next_module",
        ):
            self.assertIn(state_id, STATE_ACTIONS)
            self.assertTrue(STATE_ACTIONS[state_id])

    def test_persisted_state_is_authoritative(self):
        p = progress("concept")
        p.control_state = "study_restate"
        state = build_state(p)
        self.assertEqual(state.state_id, "study_restate")
        self.assertEqual(state.pending_action, "restate")

    def test_apply_transition_persists_and_bumps_revision(self):
        p = progress("concept")
        result = apply_transition(p, "explain_posted")
        self.assertTrue(result.ok)
        self.assertEqual(p.control_state, "study_quiz")
        self.assertEqual(p.control_revision, 1)

    def test_quiz_correct_persists_restate(self):
        p = progress("concept")
        p.control_state = "study_quiz"
        p.pending_question = PendingQuestion(
            question_id="q1",
            knowledge_point_id="k1",
            module_id="m1",
            prompt="题",
            expected_answer="A",
        )
        result = apply_transition(p, "quiz_correct")
        p.pending_question = None
        self.assertTrue(result.ok)
        self.assertEqual(p.control_state, "study_restate")
        self.assertEqual(build_state(p).pending_action, "restate")

    def test_reteach_then_micro_returns_to_quiz(self):
        p = progress("concept")
        p.control_state = "wrong_reteach"
        self.assertTrue(apply_transition(p, "reteach_posted").ok)
        self.assertEqual(p.control_state, "micro_drill")
        self.assertTrue(apply_transition(p, "micro_complete").ok)
        self.assertEqual(p.control_state, "study_quiz")

    def test_full_journey_transitions(self):
        from types import SimpleNamespace

        p = progress("concept")
        self.assertTrue(apply_transition(p, "explain_posted").ok)
        self.assertEqual(p.control_state, "study_quiz")
        p.pending_question = SimpleNamespace(knowledge_point_id="k1")
        self.assertTrue(apply_transition(p, "quiz_wrong").ok)
        self.assertEqual(p.control_state, "wrong_reteach")
        p.pending_question = None
        self.assertTrue(apply_transition(p, "reteach_posted").ok)
        self.assertEqual(p.control_state, "micro_drill")
        self.assertTrue(apply_transition(p, "micro_complete").ok)
        self.assertEqual(p.control_state, "study_quiz")
        p.pending_question = SimpleNamespace(knowledge_point_id="k1")
        self.assertTrue(apply_transition(p, "quiz_correct").ok)
        self.assertEqual(p.control_state, "study_restate")
        p.pending_question = None
        self.assertTrue(apply_transition(p, "assess_pass").ok)
        self.assertEqual(p.control_state, "mastered")

    def test_restate_posted_requires_assess(self):
        p = progress("concept")
        p.control_state = "study_restate"
        self.assertTrue(apply_transition(p, "restate_posted").ok)
        self.assertEqual(p.control_state, "assess")
        self.assertEqual(build_state(p).pending_action, "assess")
        self.assertTrue(apply_transition(p, "assess_pass").ok)
        self.assertEqual(p.control_state, "mastered")

    def test_snapshot_marks_pending_question(self):
        from types import SimpleNamespace

        p = progress("memory")
        p.pending_question = SimpleNamespace(knowledge_point_id="k1")
        state = build_state(p)
        self.assertEqual(state.state_id, "study_quiz")
        self.assertTrue(state.to_dict()["has_pending_question"])
        self.assertEqual(state.objective_name, "点一")
        self.assertEqual(state.to_dict()["intent"], "练题")
        self.assertEqual(
            state.to_dict()["allowed_tools"],
            ["mastery_status", "mastery_quiz", "mastery_practice"],
        )
        self.assertEqual(state.to_dict()["estimated_minutes"], 10)

    def test_finish_guard_requires_assess_only_in_assess(self):
        self.assertTrue(_control_requires_assess("assess"))
        self.assertFalse(_control_requires_assess("study_quiz"))
        self.assertFalse(_control_requires_assess(""))

    def test_every_state_event_is_legal_or_returns_next_action(self):
        events = {event for table in TRANSITIONS.values() for event in table}
        for state_id, actions in STATE_ACTIONS.items():
            state = ControlState(state_id, "study", "k1", actions[0], actions)
            for event in events:
                result = transition(state, event)
                if result.ok:
                    self.assertIn(
                        result.state.state_id,
                        set(STATE_ACTIONS) | {"mastered"},
                    )
                else:
                    self.assertEqual(result.next_action, state.pending_action)

    def test_review_never_returns_module_summary(self):
        state = build_state(progress("memory", mastered=True), mode="review")
        self.assertNotEqual(state.state_id, "module_summary")
        self.assertNotIn("ack_summary", state.allowed_actions)

    def test_stale_quiz_state_without_pending_is_ignored(self):
        p = progress("memory")
        p.control_state = "study_quiz"
        p.pending_question = None
        state = build_state(p, mode="review")
        self.assertFalse(state.has_pending_question)

    def test_quiz_result_works_after_pending_is_cleared(self):
        p = progress("memory")
        p.control_state = "study_quiz"
        p.pending_question = None
        result = apply_quiz_result(p, correct=False)
        self.assertTrue(result.ok)
        self.assertEqual(p.control_state, "wrong_reteach")

    def test_stale_micro_state_with_all_points_covered_is_ignored(self):
        from types import SimpleNamespace

        p = progress("memory")
        p.control_state = "micro_drill"
        p.micro_drill_queue = [{"covered": True, "point": "x", "point_id": "x"}]
        state = build_state(p)
        self.assertNotEqual(state.state_id, "micro_drill")

    def test_reteach_precedes_uncovered_micro(self):
        p = progress("memory")
        p.control_state = "wrong_reteach"
        p.micro_drill_queue = [{"covered": False, "point": "x", "point_id": "x"}]
        self.assertEqual(build_state(p).state_id, "wrong_reteach")

    def test_covered_micro_clears_reteach(self):
        p = progress("memory")
        p.control_state = "wrong_reteach"
        p.micro_drill_queue = [{"covered": True, "point": "x", "point_id": "x"}]
        self.assertNotEqual(build_state(p).state_id, "wrong_reteach")

    def test_diagnostic_runs_three_questions_then_exits(self):
        p = progress("memory")
        p.modules[0].knowledge_points += [
            KnowledgePoint(id=f"extra{i}", name=f"补充{i}", type="memory", module_id="m1")
            for i in range(3)
        ]
        p.diagnostic_state = "running"
        p.diagnostic_total = 0
        p.diagnostic_correct = 0
        state = build_state(p)
        self.assertEqual(state.state_id, "diagnostic")
        self.assertEqual(state.pending_action, "quiz")

        first = state.objective_id
        result = apply_quiz_result(p, correct=True, objective_id=first)
        self.assertTrue(result.ok)
        self.assertNotEqual(result.state.objective_id, first)
        self.assertEqual(p.focus_objective_id, "")
        self.assertEqual(p.control_state, "diagnostic")
        self.assertEqual(p.diagnostic_total, 1)
        self.assertEqual(p.diagnostic_correct, 1)

        p.diagnostic_total = 2
        result = apply_quiz_result(p, correct=False)
        self.assertTrue(result.ok)
        self.assertEqual(p.diagnostic_state, "done")
        self.assertNotEqual(p.control_state, "diagnostic")

    def test_chapter_test_flows_to_summary(self):
        state = ControlState(
            "chapter_test",
            "study",
            "k1",
            "quiz",
            STATE_ACTIONS["chapter_test"],
        )
        passed = transition(state, "quiz_correct")
        self.assertTrue(passed.ok)
        self.assertEqual(passed.state.state_id, "module_summary")
        failed = transition(state, "quiz_wrong")
        self.assertTrue(failed.ok)
        self.assertEqual(failed.state.state_id, "wrong_reteach")

    def test_chapter_test_entry_and_failure(self):
        from types import SimpleNamespace

        p = progress("memory", mastered=True)
        p.chapter_test_passed = False
        self.assertEqual(build_state(p).state_id, "chapter_test")
        p.pending_question = SimpleNamespace(
            knowledge_point_id="k1", prompt="q", expected_answer="A"
        )
        result = apply_quiz_result(p, correct=False)
        self.assertTrue(result.ok)
        self.assertEqual(p.control_state, "wrong_reteach")
        self.assertTrue(any(not row.get("covered") for row in p.micro_drill_queue))
        p.pending_question = SimpleNamespace(
            knowledge_point_id="k1", prompt="q", expected_answer="A"
        )
        passed = apply_quiz_result(p, correct=True)
        self.assertTrue(passed.ok)
        self.assertTrue(p.chapter_test_passed)
        self.assertEqual(p.micro_drill_queue, [])
        p.pending_question = None
        self.assertEqual(build_state(p).state_id, "module_summary")

    def test_practice_has_a_formal_state(self):
        state = ControlState(
            "study_quiz", "study", "k1", "quiz", STATE_ACTIONS["study_quiz"]
        )
        result = transition(state, "practice")
        self.assertTrue(result.ok)
        self.assertEqual(result.state.state_id, "variant_practice")
        self.assertIn("practice", STATE_ACTIONS["variant_practice"])

    def test_review_answer_stays_in_review(self):
        p = progress("memory")
        p.control_state = "review_due"
        correct = apply_quiz_result(p, correct=True, mode="review")
        self.assertTrue(correct.ok)
        self.assertEqual(p.control_state, "review_due")
        self.assertNotEqual(p.control_state, "study_restate")
        wrong = apply_quiz_result(p, correct=False, mode="review")
        self.assertTrue(wrong.ok)
        self.assertEqual(p.control_state, "wrong_reteach")

    def test_review_qualitative_pass_goes_to_restate(self):
        p = progress("memory")
        p.control_state = "review_due"
        result = apply_quiz_result(
            p, correct=True, mode="review", needs_assess=True
        )
        self.assertTrue(result.ok)
        self.assertEqual(p.control_state, "study_restate")
        self.assertEqual(result.state.pending_action, "restate")

    def test_review_stops_when_target_score_reached(self):
        state = build_state(progress("memory", mastered=True), mode="review")
        self.assertEqual(state.pending_action, "ack_review")
        self.assertIn("target-reached", state.blockers)
        self.assertTrue(state.summary.get("review_complete"))
        self.assertGreaterEqual(
            state.summary["projection"]["predicted_score"],
            state.summary["projection"]["stop_at"],
        )

    def test_a_correction_comes_before_the_reached_target(self):
        p = progress("memory", mastered=True)
        p.control_state = "wrong_reteach"
        self.assertEqual(build_state(p, mode="review").pending_action, "reteach")

    def test_target_reached_keeps_high_risk_light_review(self):
        p = progress("memory", mastered=True)
        p.review_queue = [
            ReviewTask(
                id="r1",
                knowledge_point_id="k1",
                knowledge_type=KnowledgeType.MEMORY,
                due_at=0,
                priority=1,
                state=RepetitionState(next_review_at=0),
                forgetting_risk=0.9,
            )
        ]
        state = build_state(p, mode="review")
        self.assertEqual(state.pending_action, "quiz")
        self.assertTrue(state.summary.get("light_review"))
        self.assertEqual(state.summary.get("due_count"), 1)
        self.assertIn("light-review", state.blockers)

    def test_review_continues_below_target(self):
        state = build_state(progress("memory", mastered=False), mode="review")
        self.assertNotEqual(state.pending_action, "ack_review")

    def test_review_skip_resets_state_in_one_transaction(self):
        from types import SimpleNamespace
        from deeptutor.learning.service import LearningService

        class Tx:
            def __init__(self):
                self.progress = SimpleNamespace(
                    control_state="study_quiz", extra_questions=2,
                    pending_question=SimpleNamespace(knowledge_point_id="k1"),
                    focus_objective_id="", focus_reason="", diagnostic_state="done", modules=[],
                )
                self.touches = 0
                self.emitted = []

            def active_interaction(self):
                return None

            def abandon_active_interactions(self):
                return 1

            def touch(self):
                self.touches += 1

            def emit(self, name, payload):
                self.emitted.append(name)

        class Store:
            def __init__(self):
                self.tx = None

            def mutate(self, book_id, fn):
                self.tx = Tx()
                result = fn(self.tx)
                return self.tx.progress, result

        store = Store()
        progress, skipped = LearningService(store).abandon_active_question(
            "b1", review_reset=True
        )
        self.assertTrue(skipped)
        self.assertEqual(progress.control_state, "review_due")
        self.assertIsNone(progress.pending_question)
        self.assertEqual(store.tx.touches, 1)

        store = Store()
        progress, _ = LearningService(store).abandon_active_question(
            "b1", review_reset=False
        )
        self.assertEqual(progress.control_state, "study_quiz")
        self.assertEqual(store.tx.touches, 1)

        class EmptyTx(Tx):
            def __init__(self):
                super().__init__()
                self.progress.pending_question = None

            def abandon_active_interactions(self):
                return 0

        class EmptyStore(Store):
            def mutate(self, book_id, fn):
                self.tx = EmptyTx()
                result = fn(self.tx)
                return self.tx.progress, result

        store = EmptyStore()
        progress, skipped = LearningService(store).abandon_active_question(
            "b1", review_reset=True
        )
        self.assertFalse(skipped)
        self.assertEqual(store.tx.touches, 0)
        self.assertEqual(progress.control_state, "study_quiz")

    def test_concurrent_replay_returns_one_turn(self):
        import asyncio
        from deeptutor.app.service import TurnApplicationService
        from deeptutor.services.session.protocol import ActiveTurnConflict

        class Store:
            def __init__(self):
                self.prior = None
                self.reserved = 0
                self.lock = asyncio.Lock()

            async def reserve_submission(self, submission_id, digest, session_id):
                async with self.lock:
                    self.reserved += 1
                    return "session-1"

            async def submission_turn(self, submission_id):
                return self.prior

            async def get_session(self, session_id):
                return {"id": session_id}

            async def update_session_preferences(self, *args, **kwargs):
                return None

        store = Store()
        ready = asyncio.Event()

        class Runtime:
            def __init__(self):
                self.calls = 0

            async def start_turn(self, payload):
                self.calls += 1
                if self.calls > 1:
                    await ready.wait()
                    raise ActiveTurnConflict("session busy")
                await asyncio.sleep(0.05)
                turn = {
                    "id": "turn-1",
                    "status": "completed",
                    "session_id": "session-1",
                }
                store.prior = turn
                ready.set()
                return {"id": "session-1"}, turn

        class Provider:
            def get(self):
                return store

        class Registry:
            def __init__(self, runtime):
                self.runtime = runtime

            def get(self, _store):
                return self.runtime

        class Coordinator:
            async def get_lease(self, turn_id):
                return None

            async def publish_event(self, turn_id, event):
                return None

        runtime = Runtime()
        service = TurnApplicationService(Provider(), Registry(runtime), Coordinator())
        payload = {
            "content": "answer A",
            "client_submission_id": "sub-concurrent",
            "capability": "mastery_path",
        }

        async def run():
            return await asyncio.gather(
                service.start_turn.__wrapped__(service, dict(payload)),
                service.start_turn.__wrapped__(service, dict(payload)),
            )

        first, second = asyncio.run(run())
        self.assertEqual(first[1]["id"], "turn-1")
        self.assertEqual(second[1]["id"], "turn-1")
        self.assertEqual(store.reserved, 2)
        self.assertEqual(runtime.calls, 2)

    def test_expired_lease_is_reclaimed_then_retried(self):
        import asyncio
        from deeptutor.app.service import TurnApplicationService
        from deeptutor.services.session.protocol import ActiveTurnConflict

        class Store:
            def __init__(self):
                self.transitions = 0
                self.events = 0
                self.transition_args = None
                self.append_args = None
                self.transition_result = True

            async def reserve_submission(self, submission_id, digest, session_id):
                return "session-1"

            async def submission_turn(self, submission_id):
                return None

            async def list_active_turns(self, session_id):
                return [{"id": "blocked-turn"}]

            async def get_turn(self, turn_id):
                return {
                    "id": turn_id,
                    "status": "running",
                    "session_id": "session-1",
                    "fencing_token": 7,
                }

            async def transition_turn(self, turn_id, status, **kwargs):
                self.transitions += 1
                self.transition_args = (turn_id, status, kwargs)
                return self.transition_result

            async def get_events(self, turn_id, after_seq=0):
                return []

            async def append_events(self, turn_id, events, **kwargs):
                self.events += 1
                self.append_args = (turn_id, kwargs)
                return events

            async def update_session_preferences(self, *args, **kwargs):
                return None

        class Runtime:
            def __init__(self):
                self.calls = 0

            async def start_turn(self, payload):
                self.calls += 1
                if self.calls == 1:
                    raise ActiveTurnConflict("session busy")
                return {"id": "session-1"}, {
                    "id": "turn-2",
                    "status": "completed",
                    "session_id": "session-1",
                }

        class Provider:
            def get(self):
                return store

        class Registry:
            def get(self, _store):
                return runtime

        class Coordinator:
            async def get_lease(self, turn_id):
                return None

            async def read_events(self, turn_id, after_seq=0):
                return []

            async def publish_event(self, turn_id, event):
                return None

        store = Store()
        runtime = Runtime()
        service = TurnApplicationService(Provider(), Registry(), Coordinator())
        payload = {
            "content": "answer A",
            "client_submission_id": "sub-expired",
            "capability": "mastery_path",
        }
        _session, turn = asyncio.run(
            service.start_turn.__wrapped__(service, dict(payload))
        )
        self.assertEqual(runtime.calls, 2)
        self.assertEqual(turn["id"], "turn-2")
        self.assertEqual(store.transitions, 1)
        self.assertEqual(store.events, 1)
        turn_id, new_status, kwargs = store.transition_args
        self.assertEqual(turn_id, "blocked-turn")
        self.assertEqual(new_status, "failed")
        self.assertEqual(kwargs["expected_status"], "running")
        self.assertEqual(kwargs["fencing_token"], 7)
        self.assertEqual(store.append_args[0], "blocked-turn")
        self.assertEqual(store.append_args[1]["fencing_token"], 7)

        store.transition_result = False
        runtime.calls = 0
        store.events = 0
        with self.assertRaises(ActiveTurnConflict):
            asyncio.run(service.start_turn.__wrapped__(service, dict(payload)))
        self.assertEqual(runtime.calls, 1)
        self.assertEqual(store.events, 0)

    def test_active_turn_conflict_with_live_lease_is_not_reclaimed(self):
        import asyncio
        from deeptutor.app.service import TurnApplicationService
        from deeptutor.services.session.protocol import ActiveTurnConflict

        class Store:
            async def reserve_submission(self, submission_id, digest, session_id):
                return "session-1"

            async def submission_turn(self, submission_id):
                return None

            async def list_active_turns(self, session_id):
                return [{"id": "blocked-turn"}]

            async def get_session(self, session_id):
                return {"id": session_id}

        class Runtime:
            def __init__(self):
                self.calls = 0

            async def start_turn(self, payload):
                self.calls += 1
                raise ActiveTurnConflict("session busy")

        class Provider:
            def get(self):
                return store

        class Registry:
            def get(self, _store):
                return runtime

        class Coordinator:
            async def get_lease(self, turn_id):
                return object()

        store = Store()
        runtime = Runtime()
        service = TurnApplicationService(
            Provider(), Registry(), Coordinator()
        )
        payload = {
            "content": "answer A",
            "client_submission_id": "sub-conflict",
            "capability": "mastery_path",
        }
        with self.assertRaises(ActiveTurnConflict):
            asyncio.run(service.start_turn.__wrapped__(service, dict(payload)))
        self.assertEqual(runtime.calls, 1)

    def test_start_turn_replay_returns_the_original_turn(self):
        import asyncio
        from deeptutor.app.service import TurnApplicationService

        class Store:
            def __init__(self):
                self.prior = None

            async def reserve_submission(self, submission_id, digest, session_id):
                return "session-1"

            async def submission_turn(self, submission_id):
                return self.prior

            async def get_session(self, session_id):
                return {"id": session_id}

            async def update_session_preferences(self, *args, **kwargs):
                return None

        class Runtime:
            def __init__(self, store):
                self.store = store
                self.calls = 0

            async def start_turn(self, payload):
                self.calls += 1
                turn = {
                    "id": f"turn-{self.calls}",
                    "status": "completed",
                    "session_id": "session-1",
                }
                self.store.prior = turn
                return {"id": "session-1"}, turn

        class Provider:
            def __init__(self, store):
                self.store = store

            def get(self):
                return self.store

        class Registry:
            def __init__(self, runtime):
                self.runtime = runtime

            def get(self, store):
                return self.runtime

        store = Store()
        runtime = Runtime(store)
        service = TurnApplicationService(
            Provider(store), Registry(runtime), None
        )
        payload = {
            "content": "answer A",
            "client_submission_id": "sub-1",
            "capability": "mastery_path",
        }

        async def run():
            first = await service.start_turn.__wrapped__(service, dict(payload))
            second = await service.start_turn.__wrapped__(service, dict(payload))
            store.prior = {"id": "failed-turn", "status": "failed", "session_id": "session-1"}
            third = await service.start_turn.__wrapped__(service, dict(payload))
            store.prior = {"id": "cancelled-turn", "status": "cancelled", "session_id": "session-1"}
            fourth = await service.start_turn.__wrapped__(service, dict(payload))
            return first, second, third, fourth

        first, second, third, fourth = asyncio.run(run())
        self.assertEqual(runtime.calls, 3)
        self.assertEqual(first[1]["id"], "turn-1")
        self.assertEqual(first[1]["id"], second[1]["id"])
        self.assertEqual(third[1]["id"], "turn-2")
        self.assertEqual(fourth[1]["id"], "turn-3")

    def test_two_stores_reserve_the_same_submission_once(self):
        import asyncio
        import sqlite3
        import tempfile
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from pathlib import Path
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chat.db"
            stores = [SQLiteSessionStore(db), SQLiteSessionStore(db)]
            barrier = threading.Barrier(2)

            def reserve(store):
                barrier.wait(timeout=5)

                async def go():
                    return await store.reserve_submission("sub-cross", "digest", None)

                return asyncio.run(go())

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(reserve, stores))
            self.assertEqual(len(set(results)), 1)
            conn = sqlite3.connect(db)
            count = conn.execute(
                "select count(*) from turn_submissions where client_submission_id='sub-cross'"
            ).fetchone()[0]
            sessions = conn.execute("select count(*) from sessions").fetchone()[0]
            conn.close()
            self.assertEqual(count, 1)
            self.assertEqual(sessions, 1)

    def test_submission_id_is_reserved_once(self):
        import asyncio
        import sqlite3
        import tempfile
        from pathlib import Path
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chat.db"
            store = SQLiteSessionStore(db)

            async def run():
                first = await store.reserve_submission("sub-1", "digest", None)
                second = await store.reserve_submission("sub-1", "digest", first)
                return first, second

            first, second = asyncio.run(run())
            self.assertEqual(first, second)
            with self.assertRaises(RuntimeError):
                asyncio.run(store.reserve_submission("sub-1", "other", first))
            with self.assertRaises(RuntimeError):
                asyncio.run(store.reserve_submission("sub-1", "digest", "other-session"))
            asyncio.run(store.soft_delete_session(first))
            with self.assertRaises(RuntimeError):
                asyncio.run(store.reserve_submission("sub-1", "digest", first))
            conn = sqlite3.connect(db)
            count = conn.execute(
                "select count(*) from turn_submissions where client_submission_id='sub-1'"
            ).fetchone()[0]
            conn.close()
            self.assertEqual(count, 1)

    def test_snapshot_card_hides_the_answer_key(self):
        from deeptutor.learning.models import PendingOption, PendingQuestion
        from deeptutor.learning.pending import public_pending_question

        pending = PendingQuestion(
            question_id="q1",
            knowledge_point_id="k1",
            prompt="下列正确的是",
            question_type="choice",
            expected_answer="B",
            options=[
                PendingOption(label="A", body="甲"),
                PendingOption(label="B", body="乙"),
            ],
        )
        public = public_pending_question(pending).to_dict()
        self.assertEqual(public["question_id"], "q1")
        self.assertEqual(len(public["options"]), 2)
        self.assertNotIn("expected_answer", public)
        self.assertNotIn("explanation", public)

    def test_provider_retry_gate_requires_no_side_effects(self):
        from types import SimpleNamespace
        from deeptutor.runtime.orchestrator import should_retry_provider

        class InternalServerError(Exception):
            pass

        state = {}
        context = SimpleNamespace(extension=lambda name: state)
        err = InternalServerError("Error code: 502 - INVALID_REQUEST")
        self.assertFalse(should_retry_provider(err, context, 1))
        transient = InternalServerError("Error code: 502 - upstream reset")
        self.assertTrue(should_retry_provider(transient, context, 1))
        self.assertFalse(should_retry_provider(transient, context, 2))
        transient.partial_response = True
        self.assertFalse(should_retry_provider(transient, context, 1))
        transient.partial_response = False
        state["card_posted"] = True
        self.assertFalse(should_retry_provider(transient, context, 1))
        for key in (
            "card_tool_used",
            "quiz_awaiting_grade",
            "grade_graded",
            "assessed_turn",
        ):
            state = {key: True}
            context = SimpleNamespace(extension=lambda name: state)
            self.assertFalse(should_retry_provider(transient, context, 1), key)

        def broken(name):
            raise RuntimeError("no extension")

        self.assertFalse(
            should_retry_provider(
                transient, SimpleNamespace(extension=broken), 1
            )
        )

    def test_assess_keeps_its_objective(self):
        p = progress("concept")
        p.control_state = "assess"
        p.focus_objective_id = "k1"
        state = build_state(p)
        self.assertEqual(state.state_id, "assess")
        self.assertEqual(state.objective_id, "k1")

    def test_restate_keeps_its_objective(self):
        p = progress("concept")
        p.control_state = "study_restate"
        p.focus_objective_id = "k1"
        state = build_state(p)
        self.assertEqual(state.state_id, "study_restate")
        self.assertEqual(state.objective_id, "k1")
        self.assertEqual(state.pending_action, "restate")

    def test_memory_study_restate_is_stale(self):
        p = progress("memory")
        p.control_state = "study_restate"
        p.focus_objective_id = "k1"
        state = build_state(p, mode="study")
        self.assertNotEqual(state.state_id, "study_restate")

    def test_stale_review_assess_without_pending_is_ignored(self):
        p = progress("concept")
        p.control_state = "assess"
        p.pending_question = None
        state = build_state(p, mode="review")
        self.assertNotEqual(state.state_id, "assess")

    def test_review_honors_restate_after_qualitative_quiz(self):
        p = progress("concept")
        p.control_state = "study_restate"
        state = build_state(p, mode="review")
        self.assertEqual(state.state_id, "study_restate")
        self.assertEqual(state.pending_action, "restate")

    def test_mastery_surface_drops_general_tools(self):
        surface = mastery_tool_surface(
            [
                "mastery_status",
                "mastery_quiz",
                "mastery_explain",
                "read_source",
                "ask_user",
                "exec",
                "write",
                "pwsh",
                "glob",
                "grep",
                "read",
                "workspace_list",
                "web_search",
            ],
            "review_due",
        )
        self.assertEqual(
            surface,
            ["mastery_status", "mastery_quiz", "read_source", "ask_user"],
        )
        restate = mastery_tool_surface(
            ["mastery_status", "mastery_quiz", "mastery_explain"], "study_restate"
        )
        self.assertEqual(restate, ["mastery_status", "mastery_explain"])

    def test_explain_prose_missing_sections_is_marked(self):
        from types import SimpleNamespace
        from deeptutor.capabilities.mastery.loop import MasteryLoopCapability

        context = SimpleNamespace(
            metadata={
                "mastery_mode": True,
                "mastery_control_state": "study_explain",
            },
            user_message="讲解",
            extension=lambda name: {},
            runtime=SimpleNamespace(turn_id="t-explain"),
        )
        out = MasteryLoopCapability().final_text_override(context, "这是定义。")
        self.assertIsNotNone(out)
        self.assertIn("内容不完整", out)
        self.assertIn("机制", out)

    def test_review_second_prose_round_is_forced_to_finish(self):
        from types import SimpleNamespace
        from deeptutor.capabilities.mastery.loop import MasteryLoopCapability

        extensions = {}
        context = SimpleNamespace(
            metadata={"mastery_mode": True, "mastery_session_mode": "review"},
            user_message="复习",
            extension=lambda name: extensions.setdefault(name, {}),
            runtime=SimpleNamespace(turn_id="t-review"),
        )
        cap = MasteryLoopCapability()
        first = cap.finish_instruction(context, "")
        self.assertIn("review turn", first)
        second = cap.finish_instruction(context, "")
        self.assertIsNone(second)
        self.assertTrue(extensions["mastery"]["review_forced_finish"])
        self.assertIsNone(cap.final_text_override(context, "long prose"))

    def test_mastery_dispatch_blocks_general_tools(self):
        self.assertTrue(_mastery_tool_allowed("mastery_quiz"))
        self.assertTrue(_mastery_tool_allowed("read_source"))
        self.assertFalse(_mastery_tool_allowed("grep"))
        self.assertFalse(_mastery_tool_allowed("exec"))
        self.assertFalse(_mastery_tool_allowed("write"))

    def test_illegal_apply_does_not_persist(self):
        p = progress("concept")
        result = apply_transition(p, "ack_continue")
        self.assertFalse(result.ok)
        self.assertEqual(p.control_state, "")
        self.assertEqual(p.control_revision, 0)

    def test_complete_module_shows_summary(self):
        state = build_state(progress("memory", mastered=True))
        self.assertEqual(state.state_id, "module_summary")
        self.assertTrue(state.summary["complete"])
        self.assertEqual(state.objective_name, "模块一")


if __name__ == "__main__":
    unittest.main()
