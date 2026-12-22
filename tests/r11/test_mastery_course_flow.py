"""Leaving a step leaves nothing behind, and an answer counts however it is given.

Contract for ADR 0035. The program decides the next step of a course. These
cases walk through the places where a learner turned aside and the path went on
asking for what they had left.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mastery_evidence_rules import (  # noqa: E402
    CONCEPT,
    MEMORY,
    PATH,
    MasteryCase,
    _Adapter,
    _Execution,
)

from deeptutor.capabilities.mastery import tools as T  # noqa: E402
from deeptutor.capabilities.mastery.loop import MasteryLoopCapability  # noqa: E402
from deeptutor.core.context import UnifiedContext  # noqa: E402
from deeptutor.learning.control_plane import REVIEW_EARLY  # noqa: E402
from deeptutor.learning.models import ReviewTask  # noqa: E402

DRILL = {
    "point_id": "p1",
    "point": "流动性",
    "question": "胆固醇在低温时的主要作用是什么？",
    "options": ["A. 防止磷脂紧密堆积", "B. 使膜完全固化", "C. 分解磷脂", "D. 增加膜蛋白"],
    "expected_answer": "A",
    "covered": False,
    "posed": True,
}


class CourseCase(MasteryCase):
    def step(self, mode="study"):
        policy = self.policy(mode)
        return policy.pending_action, policy.objective_id

    def owe_a_drill(self, kp_id="k0", state="micro_drill", **row):
        self.change(
            control_state=state,
            focus_objective_id=kp_id,
            focus_reason="wrong_answer",
            micro_drill_queue=[{**DRILL, "knowledge_point_id": kp_id, **row}],
        )


class LeavingAnObjective(CourseCase):
    async def test_setting_it_aside_drops_the_correction_that_was_owed(self):
        self.build(MEMORY, MEMORY)
        await self.quiz()
        await self.grade(self.pick(False))
        self.assertEqual(self.step()[0], "reteach")
        self.service.defer_objective(PATH, "k0")
        self.assertEqual(self.step(), ("quiz", "k1"))
        self.assertEqual(self.progress.micro_drill_queue, [])
        self.assertFalse(self.mastered())

    async def test_it_drops_the_drill_and_the_explanation_as_well(self):
        for state in ("micro_drill", "wrong_reteach", "study_restate", "assess"):
            with self.subTest(state=state):
                self.build(CONCEPT, MEMORY)
                self.owe_a_drill(state=state)
                self.service.defer_objective(PATH, "k0")
                self.assertEqual(self.step(), ("quiz", "k1"))

    async def test_marking_it_as_known_drops_the_drill_too(self):
        for state in ("micro_drill", "wrong_reteach"):
            with self.subTest(state=state):
                self.build(MEMORY, MEMORY)
                self.owe_a_drill(state=state)
                self.service.set_learner_mastery_override(PATH, "k0", mastered=True)
                self.assertEqual(self.step(), ("quiz", "k1"))
                self.assertEqual(self.progress.focus_objective_id, "")

    async def test_marking_it_as_known_closes_its_open_question(self):
        self.build(MEMORY, MEMORY)
        await self.quiz()
        self.service.set_learner_mastery_override(PATH, "k0", mastered=True)
        self.assertIsNone(self.progress.pending_question)
        self.assertIsNone(self.service.store.get_active_interaction(PATH))
        self.assertEqual(self.step(), ("quiz", "k1"))

    async def test_marking_another_one_leaves_the_open_question_alone(self):
        self.build(MEMORY, MEMORY)
        await self.quiz()
        self.service.set_learner_mastery_override(PATH, "k1", mastered=True)
        self.assertEqual(self.progress.pending_question.knowledge_point_id, "k0")

    async def test_an_explanation_owed_elsewhere_survives_marking_another_one(self):
        self.build(CONCEPT, MEMORY)
        await self.explain_card()
        self.service.set_learner_mastery_override(PATH, "k1", mastered=True)
        self.assertEqual((self.policy().state_id, self.policy().objective_id), ("assess", "k0"))

    async def test_a_drill_owed_elsewhere_survives_too(self):
        self.build(MEMORY, MEMORY)
        self.owe_a_drill("k1", state="wrong_reteach")
        self.change(focus_objective_id="k0")
        self.service.set_learner_mastery_override(PATH, "k0", mastered=True)
        self.assertEqual(self.step()[0], "micro_drill")

    async def test_taking_the_mark_back_owes_nothing_old(self):
        self.build(MEMORY)
        self.owe_a_drill()
        self.service.set_learner_mastery_override(PATH, "k0", mastered=True)
        self.service.set_learner_mastery_override(PATH, "k0", mastered=False)
        self.assertEqual(self.step(), ("quiz", "k0"))


class ReviewTheLearnerPicked(CourseCase):
    def ready(self, *types, due=()):
        self.build(*(types or (MEMORY, MEMORY, MEMORY)))
        ids = [kp.id for module in self.progress.modules for kp in module.knowledge_points]
        now = time.time()
        self.change(
            learner_mastery_overrides={},
            mastery_levels=dict.fromkeys(ids, 1.0),
            qualitative_mastery=dict.fromkeys(ids, True),
            review_queue=[
                ReviewTask(
                    id=f"review-{kp}",
                    knowledge_point_id=kp,
                    knowledge_type=self.progress.knowledge_types[kp],
                    due_at=now + (-60 if kp in due else 86400),
                    priority=1,
                    state={"next_review_at": now + (-60 if kp in due else 86400)},
                )
                for kp in ids
            ],
        )

        projection = patch(
            "deeptutor.learning.models.LearningProgress.score_projection",
            lambda _self: {"target_reached": self.reached},
        )
        projection.start()
        self.addCleanup(projection.stop)

    reached = False

    async def review(self, kp_id, right):
        await self.quiz(kp_id=kp_id, mode="review")
        await self.grade(self.pick(right), _mastery_session_mode="review")

    async def test_it_comes_before_what_is_due(self):
        self.ready(due=("k0",))
        self.assertEqual(self.step("review"), ("quiz", "k0"))
        self.service.set_review_focus(PATH, "k2")
        self.assertEqual(self.step("review"), ("quiz", "k2"))
        self.assertEqual(self.policy("review").blockers, ())

    async def test_a_reached_target_does_not_refuse_it(self):
        self.reached = True
        self.ready()
        self.assertEqual(self.step("review")[0], "ack_review")
        self.service.set_review_focus(PATH, "k1")
        self.assertEqual(self.step("review"), ("quiz", "k1"))
        await self.review("k1", True)
        self.assertEqual(self.progress.focus_reason, "")
        self.assertEqual(self.step("review")[0], "ack_review")

    async def test_one_answer_finishes_it_also_for_a_concept_marked_as_known(self):
        self.ready(CONCEPT, MEMORY)
        self.change(qualitative_mastery={})
        self.service.set_learner_mastery_override(PATH, "k0", mastered=True)
        self.service.set_review_focus(PATH, "k0")
        await self.review("k0", True)
        self.assertEqual(self.progress.focus_objective_id, "")
        self.assertEqual(self.policy("review").blockers, (REVIEW_EARLY,))

    async def test_skipping_its_question_lets_go_of_it(self):
        self.ready(due=("k0",))
        self.service.set_review_focus(PATH, "k2")
        await self.quiz(kp_id="k2", mode="review")
        self.service.abandon_active_question(PATH)
        self.assertEqual(self.step("review"), ("quiz", "k0"))

    async def test_it_replaces_a_correction_owed_for_another_one(self):
        self.ready()
        self.owe_a_drill("k0", state="wrong_reteach")
        self.service.set_review_focus(PATH, "k2")
        self.assertEqual(self.step("review"), ("quiz", "k2"))

    async def test_a_wrong_answer_to_it_is_corrected_first(self):
        self.ready()
        self.service.set_review_focus(PATH, "k2")
        await self.review("k2", False)
        self.assertEqual(self.step("review"), ("reteach", "k2"))


class AnswersInTheComposer(CourseCase):
    async def typed(self, message, session_id="session"):
        return await _Adapter()._typed_card_answer(
            path_id=PATH, session_id=session_id, message=message
        )

    async def test_a_plain_pick_is_an_answer_and_a_question_is_not(self):
        self.build(MEMORY)
        await self.open_card()
        for message in ("B", "b。", "我选B", "选 b", "答案是B", "B，因为低温时它防止凝固"):
            self.assertTrue(await self.typed(message), message)
        for message in ("为什么B不对？", "B 和 C 有什么区别", "不选B", "继续", "", "我不知道"):
            self.assertFalse(await self.typed(message), message)
        self.assertFalse(await self.typed("B", session_id="another conversation"))

    async def open_card(self):
        self.asked += 1
        result = await T.MasteryQuizTool().execute(
            _mastery_path_id=PATH,
            _session_id="session",
            knowledge_point_id="k0",
            question="关于细胞膜流动性，哪一项说法是正确的？",
            question_type="choice",
            options=["低温时胆固醇防止膜凝固", "胆固醇只存在于细菌中", "膜蛋白完全固定不动"],
            expected_answer="低温时胆固醇防止膜凝固",
        )
        self.assertTrue(result.success, result.content)

    async def test_it_is_graded_without_the_tutor(self):
        for right in (True, False):
            with self.subTest(right=right):
                self.build(MEMORY)
                await self.open_card()
                label = self.pick(right)
                answer = await self.typed(f"我选{label}")
                payload = await _Adapter()._grade_submitted_card_answer(
                    _Execution(), path_id=PATH, answer=answer
                )
                self.assertEqual(payload["is_correct"], right)
                self.assertEqual(payload["result"]["learner_answer"], label, "the card marks it")
                self.assertIsNone(self.progress.pending_question)
                self.assertEqual(self.progress.quiz_attempts[-1].is_correct, right)

    async def test_a_typed_drill_answer_is_checked_by_the_program(self):
        self.build(MEMORY)
        self.owe_a_drill()
        self.assertEqual(await T.settle_typed_drill(PATH, "为什么是A？"), {})
        check = await T.settle_typed_drill(PATH, "我选A")
        self.assertTrue(check["correct"])
        self.assertTrue(self.progress.micro_drill_queue[0]["covered"])
        self.assertEqual(self.progress.quiz_attempts, [], "a drill gives no credit")
        self.assertEqual(await T.settle_typed_drill(PATH, "A"), {}, "it is answered already")
        self.assertEqual(self.step()[0], "quiz")

    async def test_the_tutor_hears_that_it_was_checked(self):
        self.build(MEMORY)
        self.owe_a_drill()
        check = await T.settle_typed_drill(PATH, "B")
        context = UnifiedContext(
            session_id="session",
            user_message="B",
            metadata={
                "mastery_mode": True,
                "mastery_path_id": PATH,
                "mastery_policy": self.policy(),
                "mastery_drill_check": check,
            },
        )
        loop = MasteryLoopCapability()
        seed = loop.pre_loop_seed(context)
        self.assertIn("Not yet correct", seed)
        self.assertIn("mastery_quiz", seed)
        self.assertTrue(loop.skip_kb_seed(context))

    async def test_a_missed_question_is_no_drill_until_one_is_posed(self):
        self.build(MEMORY)
        await self.quiz()
        await self.grade(self.pick(False))
        self.change(control_state="micro_drill")
        row = self.progress.micro_drill_queue[0]
        self.assertTrue(row["question"], "kept, in case the tutor cannot write a drill")
        self.assertEqual(await T.settle_typed_drill(PATH, "A"), {})
        result = await T.MasteryMicroDrillResultTool().execute(_mastery_path_id=PATH, answer="A")
        self.assertFalse(result.success)
        self.assertFalse(self.progress.micro_drill_queue[0]["covered"])

    async def test_an_answer_in_words_is_read_and_an_unclear_one_is_not_wrong(self):
        self.build(MEMORY)
        self.owe_a_drill()
        tool = T.MasteryMicroDrillResultTool()
        unclear = await tool.execute(_mastery_path_id=PATH, answer="A 或者 B")
        self.assertFalse(unclear.success)
        self.assertFalse(self.progress.micro_drill_queue[0]["covered"])
        read = await tool.execute(_mastery_path_id=PATH, answer="选 A")
        self.assertTrue(read.metadata["mastery_micro_drill"]["correct"])


if __name__ == "__main__":
    unittest.main()
