"""A mastery turn always has a way forward, and every instruction can be followed.

Contract for the "turn steps" part of ADR 0029. The program picks the step; these
cases check that the step belongs to the right module, that the tools a step
names are really there, that the rest of a turn follows when the step changes,
and that the learner's own words are read for what they ask.
"""

from __future__ import annotations

import json
import re
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mastery_evidence_rules import (  # noqa: E402
    CONCEPT,
    EXPLANATION,
    MEMORY,
    PATH,
    MasteryCase,
)

from deeptutor.api.routers.mastery_path import get_progress_board  # noqa: E402
from deeptutor.capabilities.mastery import tools as T  # noqa: E402
from deeptutor.capabilities.mastery.binding import change_mode  # noqa: E402
from deeptutor.capabilities.mastery.guidance import next_action  # noqa: E402
from deeptutor.capabilities.mastery.loop import MasteryLoopCapability  # noqa: E402
from deeptutor.capabilities.mastery.turn_policy import prepare_turn_policy  # noqa: E402
from deeptutor.core.context import UnifiedContext  # noqa: E402
from deeptutor.learning.control_plane import (  # noqa: E402
    STATE_ACTIONS,
    ControlState,
    build_state,
    lesson_owed,
    next_step,
)
from deeptutor.learning.grading import is_explanation  # noqa: E402
from deeptutor.learning.lesson_brief import answer_is_worded  # noqa: E402
from deeptutor.learning.mastery_policy import (  # noqa: E402
    SHARED_TOOLS,
    STEP_CARD_TOOLS,
    WORKSPACE_READ_TOOLS,
    resolve_mastery_policy,
    tools_for_actions,
)
from deeptutor.learning.models import KnowledgePoint, LearningModule  # noqa: E402
from deeptutor.learning.policy import due_reviews  # noqa: E402
from deeptutor.learning.requests import (  # noqa: E402
    answers_micro_drill,
    asks_for_another_question,
    asks_for_explanation,
    asks_for_lessons_first,
    asks_for_micro_drill,
    asks_for_more_questions,
    asks_for_practice,
    asks_for_question,
    asks_to_be_tested_first,
    asks_to_go_on,
    asks_to_start_studying,
    asks_to_stop,
    is_new_to_subject,
    just_goes_on,
    just_leaves,
    just_passes,
    just_skips,
    just_stops,
)
from deeptutor.learning.scheduler import SpacedRepetitionScheduler  # noqa: E402
from deeptutor.learning.service import LearningService  # noqa: E402
from deeptutor.learning.storage import LearningStore  # noqa: E402

from deeptutor.learning.today import _path_items  # noqa: E402
from deeptutor.services.mastery_hints import _load_position  # noqa: E402

PROMPTS = ROOT / "upstream/DeepTutor/deeptutor/capabilities/mastery/prompts"
PROMPT = "请用自己的话解释胆固醇如何调节细胞膜的流动性，并说明高温和低温下的不同作用。"


class _Sessions:
    """The one session store call the mastery code makes, kept in memory."""

    def __init__(self):
        self.preferences: dict = {}

    async def get_session(self, _session_id):
        return {"preferences": dict(self.preferences)}

    async def update_session_preferences(self, _session_id, changed):
        self.preferences.update(changed)


class TurnCase(MasteryCase):
    def setUp(self):
        super().setUp()
        self.sessions = _Sessions()
        patcher = patch(
            "deeptutor.services.session.get_session_store", lambda *_a, **_k: self.sessions
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.loop = MasteryLoopCapability()

    async def turn(self, message="继续", mode="study"):
        """Start a turn the way the capability does."""
        context = UnifiedContext(
            session_id="session",
            user_message=message,
            metadata={
                "mastery_mode": True,
                "mastery_path_id": PATH,
                "mastery_session_mode": mode,
                "learner_message": message,
                "turn_id": f"turn-{message}",
            },
        )
        await prepare_turn_policy(context)
        return context

    async def call(self, context, tool, **arguments):
        """Run one tool as the dispatcher would: shown, allowed now, then bound."""
        policy = context.metadata["mastery_policy"]
        self.assertTrue(policy.allows_tool(tool.name), policy.refusal(tool.name))
        return await tool.execute(**self.loop.augment_kwargs(tool.name, arguments, context))

    async def pose(self, context, kp_id, **arguments):
        self.asked += 1
        return await self.call(
            context,
            T.MasteryQuizTool(),
            knowledge_point_id=kp_id,
            question=f"第{self.asked}题：关于细胞膜流动性，哪一项说法是正确的？",
            question_type="choice",
            options=[
                {"label": "A", "body": "胆固醇调节膜流动性"},
                {"label": "B", "body": "膜蛋白完全固定不动"},
                {"label": "C", "body": "磷脂无法侧向扩散"},
            ],
            expected_answer="A",
            **arguments,
        )

    def due(self, *kp_ids, last_review_at):
        """Let the reviews of these objectives have fallen due a minute ago."""
        progress = self.progress
        for state in [progress.repetition_states[kp_id] for kp_id in kp_ids] + [
            task.state for task in progress.review_queue if task.knowledge_point_id in kp_ids
        ]:
            state.next_review_at = time.time() - 60
            state.last_review_at = last_review_at
        for task in progress.review_queue:
            task.due_at = task.state.next_review_at
        self.change(
            repetition_states=progress.repetition_states, review_queue=progress.review_queue
        )

    def unlimited_review(self):
        """Keep review open although this small path has reached its target."""
        patcher = patch(
            "deeptutor.learning.models.LearningProgress.score_projection", lambda _self: {}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    async def finish_module(self, *kp_ids):
        for kp_id in kp_ids or ("k0",):
            for _ in range(3):
                await self.answer(kp_id=kp_id)
        self.change(chapter_test_passed=True)


class ModulesInOrder(TurnCase):
    async def test_the_chapter_test_is_about_its_own_module(self):
        self.build(MEMORY)
        for _ in range(3):
            await self.answer()
        self.assertEqual(self.policy().state_id, "chapter_test")
        self.assertEqual(self.policy().objective_id, "k0")
        self.assertEqual(next_step(self.progress).action, "chapter_test")
        self.assertEqual(next_step(self.progress).knowledge_point_id, "k0")
        # The home page and the topic card say the same thing.
        self.assertEqual(_path_items(self.progress, time.time())[1]["objective_id"], "k0")
        self.assertIn("k0", _load_position(PATH))
        context = await self.turn("出题吧")
        # "later" is in the next module, which nobody has taught yet.
        self.assertFalse((await self.pose(context, "later")).success)
        self.assertTrue((await self.pose(context, "k0")).success)

    async def test_a_review_of_another_module_is_not_the_chapter_test(self):
        self.unlimited_review()
        self.build(MEMORY)
        await self.finish_module()
        self.service.open_next_module(PATH)
        for _ in range(3):
            await self.answer(kp_id="later")
        await self.quiz(kp_id="k0", mode="review")
        self.assertNotEqual(self.policy().state_id, "chapter_test")
        await self.grade(self.pick(True))
        self.assertFalse(self.progress.chapter_test_passed)

    async def test_the_next_module_opens_by_message_and_only_once(self):
        self.build(MEMORY)
        await self.finish_module()
        for message in ("这一章讲了什么？", "先别继续"):
            context = await self.turn(message)
            self.assertEqual(context.metadata["mastery_policy"].state_id, "module_summary", message)
        self.assertEqual(self.progress.current_module_id, "m1")

        context = await self.turn("继续")
        self.assertEqual(self.progress.current_module_id, "m2")
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "later")
        self.assertFalse(self.progress.chapter_test_passed)
        self.service.open_next_module(PATH, "m1")
        self.assertEqual(self.progress.current_module_id, "m2", "a late click changes nothing")

    async def test_the_last_module_promises_no_next_one(self):
        self.build(MEMORY)
        await self.finish_module()
        self.assertIn("next module opens", next_action(self.policy()))
        self.service.open_next_module(PATH)
        await self.finish_module("later")
        self.assertEqual(self.policy().state_id, "module_summary")
        self.assertIn("no next module", next_action(self.policy()))

    async def test_what_the_page_buttons_send_leads_to_a_card(self):
        self.build(MEMORY)
        await self.finish_module()
        # "review my mistakes": the button pins the objective, then says so.
        self.service.review_module(PATH, "m1")
        context = await self.turn("回顾一下这个模块里我容易错的地方，先出一道题。")
        self.assertEqual(self.progress.current_module_id, "m1")
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "k0")
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "好。"))
        await self.pose(context, "k0")
        await self.grade(self.pick(True))
        # "next module": opened by the button already, so the words must not skip one.
        self.service.open_next_module(PATH, "m1")
        context = await self.turn("开始下一模块。")
        self.assertEqual(self.progress.current_module_id, "m2")
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "好。"))

    async def test_practice_on_a_finished_module_stays_there(self):
        self.build(MEMORY)
        await self.finish_module()
        context = await self.turn("再练一道变式")
        self.assertEqual(self.progress.current_module_id, "m1")
        self.assertIn("mastery_practice", self.loop.finish_instruction(context, "好。"))

    async def practise(self, message):
        """Send a message and answer the card it leads to; returns the objective."""
        context = await self.turn(message)
        policy = context.metadata["mastery_policy"]
        self.assertEqual(policy.pending_action, "quiz", message)
        result = await self.pose(context, policy.objective_id)
        self.assertTrue(result.success, result.content)
        await self.grade(self.pick(True))
        return policy.objective_id

    async def test_a_finished_module_asks_as_many_as_requested(self):
        self.build(MEMORY, MEMORY)
        await self.finish_module("k0", "k1")
        asked = [await self.practise(message) for message in ("考我三道", "继续", "继续")]
        self.assertEqual(set(asked[:2]), {"k0", "k1"}, "the practice goes round")
        self.assertEqual(asked[2], asked[0])
        self.assertEqual(self.policy().state_id, "module_summary")
        self.assertEqual(self.progress.current_module_id, "m1")

    async def test_extra_practice_on_a_module_can_be_ended(self):
        self.build(MEMORY)
        await self.finish_module()
        for message, module in (("够了", "m1"), ("开始下一模块。", "m2")):
            await self.practise("再练 3 题")
            context = await self.turn(message)
            self.assertEqual(self.progress.extra_questions, 0, message)
            self.assertEqual(self.progress.current_module_id, module, message)
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "later")

    async def test_a_skipped_review_question_is_not_asked_again(self):
        self.build(MEMORY)
        await self.finish_module()
        context = await self.turn("再练 1 题")
        await self.pose(context, "k0")
        self.service.abandon_active_question(PATH)
        self.assertEqual(self.policy().state_id, "module_summary")

    async def test_extra_practice_ends_with_its_sitting(self):
        self.build(MEMORY)
        await self.finish_module()
        await self.turn("再练 3 题")
        self.sessions.preferences["mastery_session_mode"] = "study"
        await change_mode("session", PATH, "review", self.service.store)
        self.assertEqual(self.progress.extra_questions, 0)

    async def test_an_objective_reopened_earlier_comes_before_the_summary(self):
        self.unlimited_review()
        self.build(MEMORY)
        await self.finish_module()
        self.service.open_next_module(PATH)
        await self.finish_module("later")
        await self.answer(right=False, mode="review")
        self.assertEqual((self.policy().state_id, self.policy().objective_id), ("study_quiz", "k0"))

    def test_only_an_owed_step_is_read_back(self):
        self.build(MEMORY)
        for stored in set(STATE_ACTIONS) - {"wrong_reteach", "micro_drill"}:
            self.change(control_state=stored)
            self.assertEqual(self.policy().state_id, "study_quiz", stored)


class OpeningDiagnosis(TurnCase):
    """A few questions on different objectives, and then the lessons in order."""

    def course(self, *modules):
        """A new path with these objective types, named m1k1, m1k2, m2k1 and so on."""
        self.service = LearningService(LearningStore())
        self.service.replace_modules_for_path(
            PATH,
            [
                LearningModule(
                    id=f"m{number}",
                    name=f"第{number}章",
                    order=number,
                    knowledge_points=[
                        KnowledgePoint(
                            id=f"m{number}k{index}", name=f"点{number}.{index}", type=kind,
                            module_id=f"m{number}",
                        )
                        for index, kind in enumerate(types, start=1)
                    ],
                )
                for number, types in enumerate(modules, start=1)
            ],
            identity_mode="explicit",
        )
        self.assertEqual(self.progress.diagnostic_state, "running")

    async def ask(self, message="继续", **arguments):
        """Pose the question of the current step, and say what it is about."""
        context = await self.turn(message)
        step = next_step(self.progress).knowledge_point_id
        self.assertEqual(context.metadata["mastery_policy"].objective_id, step)
        self.assertIn(step, next_action(context.metadata["mastery_policy"]))
        self.assertIsNotNone(self.loop.finish_instruction(context, "好的。"), "a card is owed")
        result = await self.pose(context, step, **arguments)
        self.assertTrue(result.success, result.content)
        return step

    async def diagnose(self, *answers):
        """Answer the diagnosis, and say which objectives it asked about."""
        asked = []
        for right in answers:
            self.assertEqual(self.policy().state_id, "diagnostic")
            asked.append(await self.ask())
            self.assertTrue((await self.grade(self.pick(right))).success)
        return asked

    async def test_it_asks_one_module_after_another(self):
        self.course([MEMORY, MEMORY], [CONCEPT, MEMORY], [MEMORY], [MEMORY])
        self.assertEqual(await self.diagnose(True, False, True), ["m1k1", "m2k1", "m3k1"])
        progress = self.progress
        self.assertEqual(
            (progress.diagnostic_state, progress.diagnostic_correct, progress.diagnostic_total),
            ("done", 2, 3),
        )
        # A miss two modules ahead is neither the next lesson nor a correction owed.
        self.assertEqual((self.policy().state_id, self.policy().objective_id), ("study_quiz", "m1k1"))
        self.assertEqual((progress.focus_objective_id, progress.micro_drill_queue), ("", []))

    async def test_few_modules_are_asked_about_twice_but_no_objective_is(self):
        self.course([MEMORY, CONCEPT, MEMORY], [MEMORY])
        self.assertEqual(await self.diagnose(True, True, True), ["m1k1", "m2k1", "m1k2"])
        self.assertEqual(self.policy().objective_id, "m1k1", "in order, whatever was right last")

    async def test_a_short_course_has_a_short_diagnosis(self):
        for modules, asked in ((([MEMORY],), ["m1k1"]), (([MEMORY], [CONCEPT]), ["m1k1", "m2k1"])):
            with self.subTest(asked):
                LearningStore().delete(PATH)
                self.course(*modules)
                answers = [False] * len(asked)
                self.assertEqual(await self.diagnose(*answers), asked)
                self.assertEqual(self.progress.diagnostic_state, "done")
                self.assertEqual(
                    (self.policy().state_id, self.policy().objective_id), ("study_quiz", "m1k1")
                )

    async def test_what_was_right_counts_and_what_was_missed_is_taught(self):
        self.course([MEMORY, MEMORY], [MEMORY])
        self.assertEqual(await self.diagnose(True, True, False), ["m1k1", "m2k1", "m1k2"])
        for _ in range(2):
            self.assertFalse(self.policy().blockers)
            self.assertEqual(await self.ask(), "m1k1")
            await self.grade(self.pick(True))
        self.assertTrue(self.mastered("m1k1"), "the diagnosis gave the first of the three")

        self.assertIn("teaching_text", next_action(self.policy()))
        context = await self.turn()
        refused = await self.pose(context, "m1k2")
        self.assertFalse(refused.success)
        self.assertIn("teaching_text", refused.content)
        card = (await self.pose(context, "m1k2", teaching_text="先看讲解。")).metadata
        self.assertFalse(card["mastery_question"]["teaching_after"])
        await self.grade(self.pick(True))
        self.assertFalse(self.policy().blockers, "taught once")

    async def test_nothing_is_due_for_review_before_it_was_taught(self):
        self.course([MEMORY], [MEMORY], [MEMORY])
        await self.diagnose(True, False, True)
        reviews, learn = _path_items(self.progress, time.time() + 40 * 86400)
        self.assertEqual((reviews, learn["objective_id"]), ([], "m1k1"))
        self.service.repair_question(
            PATH,
            self.progress.quiz_attempts[-1].question_id,
            action="void",
            reason="题目有误",
            scheduler=SpacedRepetitionScheduler(),
        )
        self.assertEqual(self.progress.repetition_states, {})

    async def test_a_lesson_does_not_give_the_answer_away(self):
        self.course([MEMORY], [MEMORY])
        context = await self.turn()
        card = (await self.pose(context, "m1k1", teaching_text="先看讲解。")).metadata
        self.assertTrue(card["mastery_question"]["teaching_after"])
        self.assertEqual(self.progress.pending_question.hints_used, 0)

    async def test_a_skipped_question_is_one_of_them(self):
        self.course([MEMORY] * 5)
        await self.ask()
        self.service.abandon_active_question(PATH)
        self.assertEqual(await self.ask(), "m1k2")
        # Another question instead of this one is still the same question.
        self.assertEqual(await self.ask("换一道题"), "m1k2")
        for message in ("不知道", "这个没学过"):
            context = await self.turn(message)
            self.assertIsNone(self.progress.pending_question, message)
            if message == "不知道":
                self.assertEqual(context.metadata["mastery_policy"].objective_id, "m1k3")
                await self.ask()
        self.assertEqual(self.progress.diagnostic_state, "done")
        self.assertEqual(self.policy().objective_id, "m1k1")
        self.assertEqual(self.progress.quiz_attempts, [], "nothing was graded")
        self.assertIn("teaching_text", next_action(self.policy()), "not known, so taught first")

    async def test_the_lessons_can_begin_at_once(self):
        for message, open_first in (
            ("从直觉和一个具体例子讲起", False),
            ("Teach me from intuition and one concrete example", False),
            ("别考我了，直接讲吧", True),
            ("我是零基础，先教我", True),
        ):
            with self.subTest(message):
                LearningStore().delete(PATH)
                self.course([MEMORY], [MEMORY])
                if open_first:
                    await self.ask()
                context = await self.turn(message)
                policy = context.metadata["mastery_policy"]
                self.assertEqual((policy.state_id, policy.objective_id), ("study_quiz", "m1k1"))
                refused = await self.pose(context, "m1k1")
                self.assertIn("teaching_text", refused.content)
                # Asking for one lesson is about this step. "Teach me first" is about the course.
                self.assertEqual(lesson_owed(self.progress, "m2k1"), open_first)

    async def test_today_names_the_lesson_that_its_button_starts(self):
        self.course([MEMORY], [MEMORY])
        await self.diagnose(True)
        await self.ask()
        learn = _path_items(self.progress, time.time())[1]
        self.assertEqual(learn["objective_id"], "m1k1")
        # What the button does: it clears the open card, then sends this.
        self.service.abandon_active_question(PATH)
        context = await self.turn("请教我「点1.1」。先讲解核心原理，然后出一道选择题检查我是否理解。")
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "m1k1")

    async def test_what_the_course_page_sends_begins_the_diagnosis(self):
        self.course([MEMORY], [MEMORY])
        for message in (
            "先出一道选择题，不要先讲解；答完再根据结果决定讲什么。",
            "直接给我一道有难度的选择题，不要先讲解。",
            "Ask me one multiple-choice question first, without teaching. Then decide from my answer what to teach.",
            "Give me a hard multiple-choice question right away, without teaching first.",
        ):
            context = await self.turn(message)
            self.assertEqual(context.metadata["mastery_policy"].state_id, "diagnostic", message)
            self.assertFalse(
                self.loop.augment_kwargs("mastery_quiz", {}, context)["_mastery_wants_teaching"]
            )

    async def test_a_question_about_the_question_keeps_it(self):
        self.course([MEMORY], [MEMORY])
        await self.ask()
        for message in ("解释一下甾环是什么", "A，不过我没学过", "选b吧，不知道对不对", "够了，今天先到这里"):
            await self.turn(message)
            self.assertIsNotNone(self.progress.pending_question, message)
            self.assertEqual(self.progress.diagnostic_state, "running")

    async def test_who_wants_lessons_first_gets_no_diagnosis(self):
        self.course([MEMORY, CONCEPT], [MEMORY])
        context = await self.turn("我每天有一小时")
        self.assertEqual(context.metadata["mastery_policy"].state_id, "diagnostic")
        result = await self.call(context, T.MasteryProfileTool(), teaching_strategy="teach_first")
        payload = json.loads(result.content)
        self.assertEqual(payload["next"]["action"], "teach")
        self.assertIn("teaching_text", payload["do_next"])
        self.assertEqual(self.policy().state_id, "study_quiz")
        result = await self.pose(context, "m1k1", teaching_text="先看讲解。")
        self.assertTrue(result.success, result.content)
        await self.grade(self.pick(False))
        self.assertEqual(self.policy().state_id, "wrong_reteach", "a mistake in a lesson is corrected")

    async def test_who_starts_from_nothing_is_taught_first_in_every_module(self):
        # The tutor wrote down "完全从零" and still opened the third module with a question.
        self.course([MEMORY], [MEMORY])
        context = await self.turn("我每天有一小时")
        result = await self.call(
            context, T.MasteryProfileTool(), prior_knowledge="完全从零", teaching_strategy="probe_first"
        )
        self.assertIn("teaching_strategy", json.loads(result.content)["updated_fields"])
        for kp_id in ("m1k1", "m2k1"):
            context = await self.turn("继续")
            self.assertEqual(self.policy().objective_id, kp_id)
            refused = await self.pose(context, kp_id)
            self.assertIn("teaching_text", refused.content)
            result = await self.pose(context, kp_id, teaching_text="先看讲解。")
            self.assertTrue(result.success, result.content)
            self.service.abandon_active_question(PATH)
            await self.finish_module(kp_id)
            self.service.open_next_module(PATH)

    def test_the_order_follows_what_the_learner_says(self):
        def order(**fields):
            progress, _ = self.service.record_learner_profile(PATH, fields=fields)
            return progress.learner_profile.teaching_strategy

        self.course([MEMORY])
        self.assertEqual(order(prior_knowledge="学过一遍，忘了不少"), "probe_first")
        self.assertEqual(order(prior_knowledge="零基础", preferences="先考我，再讲"), "probe_first")
        self.assertEqual(order(prior_knowledge="没有任何基础"), "teach_first")
        # What they choose afterwards stays, also when the same answer comes again.
        self.assertEqual(order(teaching_strategy="probe_first"), "probe_first")
        self.assertEqual(order(prior_knowledge="没有任何基础", time_budget="每天一小时"), "probe_first")

    async def test_known_and_postponed_objectives_are_left_out(self):
        self.course([MEMORY, MEMORY], [MEMORY], [MEMORY])
        self.service.set_learner_mastery_override(PATH, "m1k1", mastered=True)
        self.service.defer_objective(PATH, "m2k1")
        self.assertEqual(await self.diagnose(True, True), ["m1k2", "m3k1"])
        self.assertEqual(self.progress.diagnostic_state, "done")

    async def test_the_mode_does_not_change_what_an_answer_means(self):
        self.course([CONCEPT, MEMORY], [MEMORY], [MEMORY])
        self.service.set_learner_mastery_override(PATH, "m1k2", mastered=True)
        await self.ask()
        await self.grade(self.pick(True), _mastery_session_mode="review")
        self.assertEqual((self.policy().state_id, self.policy().objective_id), ("diagnostic", "m2k1"))
        # Reviewing something they marked as known is no part of it.
        context = await self.turn(mode="review")
        await self.pose(context, "m1k2")
        await self.grade(self.pick(False), _mastery_session_mode="review")
        self.assertEqual(self.policy().state_id, "wrong_reteach", "corrected before the next question")
        self.assertEqual(self.progress.diagnostic_total, 1)

    async def test_a_path_that_was_asked_about_one_objective_goes_on_to_others(self):
        self.course([MEMORY], [MEMORY], [MEMORY])
        await self.diagnose(True)
        self.change(diagnostic_asked=[])  # as an earlier version left it
        self.assertEqual(await self.diagnose(True, True), ["m2k1", "m3k1"])

    async def test_a_reset_path_starts_over(self):
        self.course([MEMORY], [CONCEPT])
        await self.diagnose(False, True)
        await self.ask(teaching_text="先看讲解。")
        await self.grade(self.pick(False))
        self.assertEqual(self.policy().state_id, "wrong_reteach")
        progress = self.service.reset_path(PATH)
        self.assertEqual((build_state(progress).state_id, build_state(progress).objective_id),
                         ("diagnostic", "m1k1"))
        self.assertEqual(await self.diagnose(True, True), ["m1k1", "m2k1"])
        self.assertFalse(self.progress.chapter_test_passed)


class ReviewSittings(TurnCase):
    """Two mastered facts under review; "later" has not been taught."""

    async def asyncSetUp(self):
        self.unlimited_review()
        self.build(MEMORY, MEMORY)
        await self.finish_module("k0", "k1")

    async def test_what_is_due_comes_first_and_is_counted_down(self):
        self.due("k1", last_review_at=time.time() - 3 * 86400)
        state = build_state(self.progress, mode="review")
        self.assertEqual((state.objective_id, state.summary["due_count"]), ("k1", 1))
        self.assertNotIn("No other review is due", next_action(state))
        await self.answer(kp_id="k1", mode="review")
        state = build_state(self.progress, mode="review")
        self.assertEqual((state.objective_id, state.summary["due_count"]), ("k0", 0))
        self.assertIn("No other review is due", next_action(self.policy("review")))

    async def test_an_answer_in_the_same_session_does_not_leave_it_due(self):
        # Practised minutes before it fell due: the scheduler keeps the date.
        self.due("k0", last_review_at=time.time() - 300)
        self.service.open_next_module(PATH)
        self.assertEqual(self.policy().objective_id, "k0")
        await self.answer(kp_id="k0")
        self.assertLess(self.progress.repetition_states["k0"].next_review_at, time.time())
        self.assertEqual(self.policy().objective_id, "later", "the lessons go on")

        self.due("k0", last_review_at=time.time() - 3 * 86400)
        self.assertEqual(self.policy().objective_id, "k0", "it comes back once it counts")

    async def test_a_skipped_review_lets_the_lessons_go_on(self):
        self.due("k0", "k1", last_review_at=time.time() - 3 * 86400)
        self.service.open_next_module(PATH)
        context = await self.turn()
        first = context.metadata["mastery_policy"].objective_id
        await self.pose(context, first)
        context = await self.turn("换一道题")
        self.assertEqual(context.metadata["mastery_policy"].objective_id, first, "not a skip")
        await self.pose(context, first)
        context = await self.turn("跳过这道题")
        second = context.metadata["mastery_policy"].objective_id
        self.assertEqual({first, second}, {"k0", "k1"}, "the other one that is due")
        self.assertIsNone(self.progress.pending_question, "in words as with the button")
        await self.pose(context, second)
        self.service.abandon_active_question(PATH)
        context = await self.turn()
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "later")
        self.assertTrue((await self.pose(context, "later")).success)
        # What is being learned stays the next one, however often it is skipped.
        self.service.abandon_active_question(PATH)
        self.assertEqual(self.policy().objective_id, "later")

        self.assertEqual(len(due_reviews(self.progress)), 2, "both are still due")
        self.service.set_review_focus(PATH, first)
        self.assertEqual(self.policy("review").objective_id, first, "the learner picked it")
        self.service.clear_focus(PATH)
        self.change(
            skipped_reviews={key: at - 7 * 3600 for key, at in self.progress.skipped_reviews.items()}
        )
        self.assertEqual(self.policy().objective_id, first, "the next sitting asks again")

    async def test_a_skipped_review_comes_last_in_review_mode(self):
        self.due("k1", last_review_at=time.time() - 3 * 86400)
        await self.pose(await self.turn("出题吧", mode="review"), "k1")
        self.service.abandon_active_question(PATH, review_reset=True)
        state = build_state(self.progress, mode="review")
        self.assertEqual((state.objective_id, state.summary["due_count"]), ("k0", 0))

    async def test_leaving_the_review_skips_nothing(self):
        self.due("k1", last_review_at=time.time() - 3 * 86400)
        await self.pose(await self.turn("出题吧", mode="review"), "k1")
        self.sessions.preferences["mastery_session_mode"] = "review"
        await change_mode("session", PATH, "study", self.service.store)
        self.assertIsNone(self.progress.pending_question)
        self.assertEqual(self.progress.skipped_reviews, {})

    async def test_a_reopened_objective_that_is_due_can_be_asked(self):
        await self.answer(right=False, kp_id="k0", mode="review")
        await self.answer(right=False, kp_id="k1", mode="review")
        self.change(focus_objective_id="", focus_reason="")
        self.due("k1", last_review_at=time.time() - 3 * 86400)
        context = await self.turn("出题吧")
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "k1")
        self.assertFalse((await self.pose(context, "later")).success)
        result = await self.pose(context, "k1")
        self.assertTrue(result.success, result.content)

    async def test_a_mistake_on_what_the_learner_says_they_know_is_corrected_first(self):
        self.service.open_next_module(PATH)
        self.service.set_learner_mastery_override(PATH, "k0", mastered=True)
        await self.quiz(kp_id="k0", mode="review")
        await self.grade(self.pick(False))
        self.due("k1", last_review_at=time.time() - 3 * 86400)
        self.assertEqual((self.policy().state_id, self.policy().objective_id), ("wrong_reteach", "k0"))
        self.assertEqual(next_step(self.progress).knowledge_point_id, "k0", "not the due review")

    async def test_a_clicked_review_left_unanswered_does_not_block_the_lessons(self):
        self.service.open_next_module(PATH)
        self.service.set_review_focus(PATH, "k0")
        context = await self.turn("继续")
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "later")
        result = await self.pose(context, "later")
        self.assertTrue(result.success, result.content)
        self.assertEqual(self.progress.focus_reason, "")

    async def test_the_board_calls_due_only_what_is_due(self):
        self.due("k1", last_review_at=time.time() - 3 * 86400)
        board = await get_progress_board(PATH)
        steps = {card["id"]: card["current_step"] for card in board["cards"]}
        self.assertEqual(steps, {"k0": "review", "k1": "review_due", "later": "learn"})

    async def test_extra_practice_goes_round(self):
        asked = []
        for _ in range(4):
            asked.append(build_state(self.progress, mode="review").objective_id)
            await self.answer(kp_id=asked[-1], mode="review")
        self.assertEqual(asked, ["k0", "k1", "k0", "k1"])

    async def test_only_what_the_gate_calls_mastered_is_reviewed(self):
        self.change(quiz_attempts=[], mastery_levels={"k0": 0.8, "k1": 1.0})
        self.assertFalse(self.mastered("k0"))
        for _ in range(3):
            await self.answer(kp_id="k1", mode="review")
        self.assertEqual(build_state(self.progress, mode="review").objective_id, "k1")


class PractisingWithNothingLeftToDo(TurnCase):
    """The course is finished, nothing is due, and the learner wants a question."""

    async def asyncSetUp(self):
        self.build(MEMORY, MEMORY)
        await self.finish_module("k0", "k1")
        self.service.open_next_module(PATH)
        await self.finish_module("later")

    async def answer_the_card(self, context, right=True):
        kp_id = context.metadata["mastery_policy"].objective_id
        result = await self.pose(context, kp_id)
        self.assertTrue(result.success, result.content)
        await self.grade(self.pick(right))
        return kp_id

    async def test_the_review_goes_on_for_as_many_as_they_ask(self):
        self.assertEqual(self.policy("review").pending_action, "ack_review")
        context = await self.turn("再练 3 题", mode="review")
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "好的，我们来练。"))
        asked = [await self.answer_the_card(context)]
        for _ in range(2):
            self.assertEqual(self.policy("review").pending_action, "quiz")
            asked.append(await self.answer_the_card(await self.turn("继续", mode="review")))
        self.assertEqual(asked, ["k0", "k1", "later"], "the one left alone longest comes first")
        self.assertEqual(self.policy("review").pending_action, "ack_review")
        self.assertIsNone(self.loop.finish_instruction(await self.turn("谢谢", mode="review"), "不客气。"))
        context = await self.turn("再出一道", mode="review")
        self.assertEqual(context.metadata["mastery_policy"].pending_action, "quiz")

    async def test_a_skipped_question_counts_as_one_of_them(self):
        context = await self.turn("再练 2 题", mode="review")
        await self.pose(context, "k0")
        self.service.abandon_active_question(PATH, review_reset=True)
        self.assertEqual(self.progress.extra_questions, 1)

    async def test_a_replaced_question_does_not_count_as_one_of_them(self):
        await self.pose(await self.turn("再练 2 题", mode="review"), "k0")
        await self.answer_the_card(await self.turn("换一题", mode="review"))
        self.assertEqual(self.progress.extra_questions, 1)

    async def test_they_can_stop_early_or_ask_for_more_on_the_way(self):
        await self.answer_the_card(await self.turn("再练 3 题", mode="review"))
        await self.turn("下一题", mode="review")
        self.assertEqual(self.progress.extra_questions, 2)
        await self.turn("再练 5 题", mode="review")
        self.assertEqual(self.progress.extra_questions, 5)
        context = await self.turn("够了，今天先到这里", mode="review")
        self.assertEqual(context.metadata["mastery_policy"].pending_action, "ack_review")
        self.assertIsNone(self.loop.finish_instruction(context, "好的，明天见。"))
        self.assertEqual(self.progress.extra_questions, 0)

    async def test_continue_gives_one_more_and_fine_gives_none(self):
        for message, left in (("好的", 0), ("我懂了", 0), ("开始下一模块。", 0), ("继续", 1)):
            await self.turn(message, mode="review")
            self.assertEqual(self.progress.extra_questions, left, message)

    async def test_a_mistake_is_corrected_before_the_review_ends(self):
        await self.answer_the_card(await self.turn("再出一道", mode="review"), right=False)
        self.assertEqual(self.progress.extra_questions, 0)
        self.assertEqual(self.policy("review").pending_action, "reteach")

    async def test_objectives_marked_as_known_can_be_practised(self):
        self.change(review_queue=[], repetition_states={})
        policy = (await self.turn("再出一道", mode="review")).metadata["mastery_policy"]
        self.assertEqual((policy.pending_action, policy.objective_id), ("quiz", "k0"))

    async def test_a_finished_course_still_asks_when_told_to(self):
        self.assertEqual(self.policy().state_id, "module_summary")
        context = await self.turn("再练 3 题")
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "later")
        await self.answer_the_card(context)
        for _ in range(2):
            await self.answer_the_card(await self.turn("继续"))
        self.assertEqual(self.policy().state_id, "module_summary")
        context = await self.turn("这门课讲了什么？")
        self.assertEqual(context.metadata["mastery_policy"].state_id, "module_summary")


class SayingEnough(TurnCase):
    """"够了" ends the turn without another card, whatever is open."""

    CARDS = {"mastery_quiz", "mastery_explain", "mastery_reteach", "mastery_micro_drill",
             "mastery_practice", "mastery_assess", "mastery_grade"}

    async def stop(self, mode="study", message="够了，今天先到这里，谢谢"):
        context = await self.turn(message, mode=mode)
        policy = context.metadata["mastery_policy"]
        self.assertFalse(self.CARDS & set(policy.offered_tools), policy.state_id)
        self.assertIn("Pose no", next_action(policy))
        self.assertIsNone(self.loop.finish_instruction(context, "好的，明天见。"))
        await self.loop.settle_finish(context)
        self.assertFalse(context.metadata.get("_settled_cards"))
        return policy

    async def test_an_open_extra_question_is_dropped(self):
        self.build(MEMORY)
        await self.finish_module()
        self.service.open_next_module(PATH)
        await self.finish_module("later")
        attempts = len(self.progress.quiz_attempts)
        for mode, state in (("review", "review_due"), ("study", "module_summary")):
            context = await self.turn("再来五道", mode=mode)
            await self.pose(context, context.metadata["mastery_policy"].objective_id)
            context = await self.turn("够了，不练了", mode=mode)
            policy = context.metadata["mastery_policy"]
            self.assertEqual(policy.state_id, state)
            self.assertIn(policy.pending_action, ("ack_review", "ack_summary"))
            self.assertIsNone(self.progress.pending_question, mode)
            self.assertEqual(self.progress.extra_questions, 0, mode)
            self.assertIsNone(self.loop.finish_instruction(context, "好的，明天见。"))
        self.assertEqual(len(self.progress.quiz_attempts), attempts, "nothing was graded")

    async def test_the_next_module_opens_although_an_extra_question_is_open(self):
        self.build(MEMORY)
        await self.finish_module()
        await self.pose(await self.turn("考我三道"), "k0")
        context = await self.turn("开始下一模块。")
        self.assertEqual(self.progress.current_module_id, "m2")
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "later")

    async def test_an_answer_given_with_it_is_still_graded(self):
        self.build(MEMORY)
        await self.finish_module()
        await self.pose(await self.turn("再练 3 题"), "k0")
        context = await self.turn("选 A，做完这题就够了，不练了")
        self.assertIsNotNone(self.progress.pending_question)
        self.assertTrue(context.metadata["mastery_policy"].allows_tool("mastery_grade"))
        await self.grade(self.pick(True))
        self.assertEqual(self.policy().state_id, "module_summary")

    async def test_a_question_of_the_lesson_waits(self):
        self.build(MEMORY)
        await self.stop()
        await self.pose(await self.turn("继续"), "k0")
        question_id = self.progress.pending_question.question_id
        await self.stop()
        self.assertEqual(self.progress.pending_question.question_id, question_id)
        self.assertEqual((await self.turn("继续")).metadata["mastery_policy"].pending_action, "quiz")

    async def test_it_is_not_judged_as_an_explanation(self):
        self.build(CONCEPT)
        context = await self.turn("继续")
        await self.call(
            context, T.MasteryExplainTool(), knowledge_point_id="k0", prompt=PROMPT, teaching_text="讲解" * 30
        )
        self.assertEqual(self.policy().state_id, "assess")
        await self.stop(message="今天先到这里吧，我累了")
        self.assertEqual(self.policy().state_id, "assess", "the explanation is still owed")
        context = await self.turn(EXPLANATION + "先到这里吧。")
        self.assertTrue(context.metadata["mastery_policy"].allows_tool("mastery_assess"))

    async def test_a_correction_can_wait(self):
        self.build(MEMORY)
        await self.quiz()
        await self.grade(self.pick(False))
        await self.stop()
        self.assertEqual(self.policy().pending_action, "reteach")

    async def test_the_answer_on_a_card_is_not_a_request(self):
        self.build(MEMORY)
        await self.finish_module()
        await self.turn("再练 3 题")
        context = UnifiedContext(
            session_id="session",
            user_message="停",
            metadata={
                "mastery_path_id": PATH,
                "mastery_session_mode": "study",
                "learner_message": "停",
                "mastery_card_answered": True,
            },
        )
        await prepare_turn_policy(context)
        self.assertEqual(self.progress.extra_questions, 3)


class ToolsAndInstructionsAgree(TurnCase):
    def test_what_each_step_asks_for_can_be_done(self):
        for state_id, actions in STATE_ACTIONS.items():
            control = ControlState(state_id, "study", "k0", actions[0], actions)
            allowed = {*tools_for_actions(actions), "mastery_micro_drill_result"}
            if state_id == "assess":
                allowed.add("mastery_explain")
            named = set(re.findall(r"mastery_[a-z_]+", next_action(control)))
            self.assertLessEqual(named, allowed, state_id)

    def test_the_playbook_names_no_tool_that_no_step_offers(self):
        self.build(CONCEPT)
        offered = {*SHARED_TOOLS, *STEP_CARD_TOOLS, *WORKSPACE_READ_TOOLS, "mastery_grade"}
        offered |= {*self.policy("outline").offered_tools, *self.policy().offered_tools}
        for actions in STATE_ACTIONS.values():
            offered |= set(tools_for_actions(actions))
        for language in ("en", "zh"):
            text = (PROMPTS / language / "mastery_loop.yaml").read_text(encoding="utf-8")
            named = set(re.findall(r"`(mastery_[a-z_]+|workspace_[a-z_]+)`", text))
            self.assertEqual(named - offered - {"mastery_status"}, set(), language)

    async def test_no_card_is_offered_when_nothing_is_left_to_ask(self):
        self.build(MEMORY)
        await self.finish_module()
        self.assertFalse(set(STEP_CARD_TOOLS) & set(self.policy().offered_tools))
        self.assertFalse(set(STEP_CARD_TOOLS) & set(self.policy("outline").offered_tools))

    def test_a_topic_may_read_the_folder(self):
        # Also one with materials of its own: the lesson brief names files that
        # nobody chose, and pages of a chosen book that have no text.
        self.build(MEMORY)
        offered = resolve_mastery_policy(self.progress).offered_tools
        self.assertLessEqual(set(WORKSPACE_READ_TOOLS), set(offered))

    def test_a_refused_call_names_what_is_possible(self):
        self.build(MEMORY)
        text = self.policy().refusal("mastery_explain")
        self.assertIn("mastery_quiz", text)
        self.assertIn("do_next", text)


class TheTurnFollowsTheStep(TurnCase):
    async def test_a_concept_can_follow_a_fact_mastered_in_the_same_turn(self):
        self.build(MEMORY, CONCEPT)
        for _ in range(2):
            await self.answer()
        await self.quiz()
        context = await self.turn("我选" + self.pick(True))
        shown = context.metadata["mastery_policy"].offered_tools
        self.assertIn("mastery_explain", shown)
        self.assertFalse(context.metadata["mastery_policy"].allows_tool("mastery_explain"))
        graded = json.loads(
            (await self.call(context, T.MasteryGradeTool(), answer=self.pick(True))).content
        )
        self.assertTrue(graded["mastered"])
        self.assertIn("mastery_explain", graded["instruction"])
        explain = T.MasteryExplainTool()
        old = await self.call(context, explain, knowledge_point_id="k0", prompt=PROMPT)
        self.assertFalse(old.success)
        new = await self.call(context, explain, knowledge_point_id="k1", prompt=PROMPT)
        self.assertTrue(new.success, new.content)

    async def test_a_wrong_answer_leads_to_its_correction(self):
        self.build(MEMORY)
        await self.quiz()
        context = await self.turn("我选" + self.pick(False))
        self.assertIn("mastery_reteach", context.metadata["mastery_policy"].offered_tools)
        await self.call(context, T.MasteryGradeTool(), answer=self.pick(False))
        result = await self.call(
            context,
            T.MasteryReteachTool(),
            knowledge_point_id="k0",
            remediation_text="胆固醇在高温限制磷脂运动，在低温防止磷脂堆积。",
        )
        self.assertTrue(result.success, result.content)

    async def test_setting_an_objective_aside_moves_the_turn_on(self):
        self.build(MEMORY, CONCEPT)
        context = await self.turn("这个先放一放")
        payload = json.loads(
            (await self.call(context, T.MasteryDeferObjectiveTool())).content
        )
        self.assertIn("mastery_explain", payload["instruction"])
        result = await self.call(
            context, T.MasteryExplainTool(), knowledge_point_id="k1", prompt=PROMPT
        )
        self.assertTrue(result.success, result.content)

    async def test_a_mastered_concept_that_is_due_gets_one_question(self):
        self.build(CONCEPT, MEMORY)
        await self.explain_card()
        await self.assess(True)
        self.assertEqual(self.policy().objective_id, "k1")
        self.due("k0", last_review_at=time.time() - 14 * 86400)
        state = self.policy()
        self.assertEqual((state.state_id, state.objective_id), ("study_quiz", "k0"))
        await self.answer(kp_id="k0")
        self.assertTrue(self.mastered("k0"))
        self.assertEqual(self.policy().objective_id, "k1", "the lessons go on")

    async def test_a_verdict_leaves_no_second_verdict_owed(self):
        for passed in (True, False):
            with self.subTest(passed=passed):
                self.build(CONCEPT, MEMORY, CONCEPT)
                self.change(qualitative_mastery={}, learning_evidence=[], control_state="")
                await self.explain_card()
                points = "" if passed else "低温 | wrong | 防止磷脂堆积"
                await self.assess(passed, points=points)
                self.assertNotEqual(self.progress.control_state, "assess")
                # Past the drill or past "k1", the next concept is taught first.
                self.change(micro_drill_queue=[])
                self.service.defer_objective(PATH, "k1")
                state = self.policy()
                self.assertEqual(state.state_id, "study_explain")
                self.assertEqual(state.objective_id, "k2" if passed else "k0")

    async def test_a_verdict_without_a_card_does_not_end_the_turn(self):
        for feedback, card in (("", False), ("低温的作用讲得很清楚。", True)):
            with self.subTest(feedback=feedback):
                self.build(CONCEPT, MEMORY)
                self.change(qualitative_mastery={}, learning_evidence=[], control_state="")
                await self.explain_card()
                context = await self.turn(EXPLANATION)
                result = await self.call(
                    context,
                    T.MasteryAssessTool(),
                    knowledge_point_id="k0",
                    passed=True,
                    feedback=feedback,
                )
                self.assertTrue(result.success, result.content)
                self.assertEqual(self.loop.final_text_override(context, "") is not None, card)
                self.assertEqual("do_next" in json.loads(result.content), not card)
                self.assertTrue(context.metadata["mastery_policy"].allows_tool("mastery_quiz"))

    async def test_an_outline_built_in_a_study_sitting_can_be_started(self):
        self.build(MEMORY)
        self.change(modules=[])
        context = await self.turn("教我细胞膜")
        self.assertEqual(context.metadata["mastery_policy"].mode, "outline")
        self.assertIn("mastery_quiz", context.metadata["mastery_policy"].offered_tools)
        modules = [
            {
                "name": "细胞膜",
                "objective": "能解释膜流动性",
                "knowledge_points": [{"name": "膜的组成", "type": "memory"}],
            }
        ]
        built = await self.call(context, T.MasteryBuildTool(), modules=modules)
        self.assertTrue(built.success, built.content)
        self.assertIn("mastery_quiz", json.loads(built.content)["do_next"])
        self.assertTrue(context.metadata["mastery_policy"].allows_tool("mastery_quiz"))

    async def test_a_drill_answered_in_the_conversation_is_recorded(self):
        self.build(MEMORY)
        await self.quiz()
        await self.grade(self.pick(False))
        self.change(control_state="micro_drill")
        context = await self.turn("给我一道微练习")
        posed = await self.call(
            context,
            T.MasteryMicroDrillTool(),
            question="低温时，胆固醇对膜的作用是什么？",
            options="A. 防止磷脂紧密堆积\nB. 使膜完全固化\nC. 分解磷脂\nD. 增加膜蛋白",
            expected_answer="A",
        )
        self.assertTrue(posed.success, posed.content)
        row = self.progress.micro_drill_queue[0]
        context = await self.turn("我选" + row["expected_answer"])
        result = await self.call(
            context, T.MasteryMicroDrillResultTool(), answer=row["expected_answer"]
        )
        self.assertTrue(result.success, result.content)
        self.assertIn("mastery_quiz", result.content)
        self.assertEqual(context.metadata["mastery_policy"].state_id, "study_quiz")


class StartingTheLessons(TurnCase):
    async def test_saying_so_leaves_the_outline(self):
        self.build(MEMORY)
        for message in ("可以", "把第二章删掉", "先不要开始学习"):
            context = await self.turn(message, mode="outline")
            self.assertEqual(context.metadata["mastery_policy"].state_id, "outline", message)
            self.assertEqual(context.metadata["mastery_session_mode"], "outline", message)
        context = await self.turn("可以，开始学习吧", mode="outline")
        self.assertEqual(context.metadata["mastery_session_mode"], "study")
        self.assertEqual(self.sessions.preferences["mastery_session_mode"], "study")
        self.assertTrue((await self.pose(context, "k0")).success)

    async def test_there_is_nothing_to_start_without_an_outline(self):
        self.build(MEMORY)
        self.change(modules=[])
        context = await self.turn("开始学习吧", mode="outline")
        self.assertEqual(context.metadata["mastery_session_mode"], "outline")


class FinishingATurn(TurnCase):
    async def test_a_question_about_the_open_card_is_not_replaced(self):
        for mode in ("study", "review"):
            with self.subTest(mode=mode):
                self.build(MEMORY)
                await self.quiz(mode=mode)
                context = await self.turn("这道题是什么意思？", mode)
                for reply in ("这道题在问膜的流动性。", "看这几个选项：\nA. 甲\nB. 乙\nC. 丙", "提示："):
                    self.assertIsNone(self.loop.finish_instruction(context, reply), reply)
                context = await self.turn("换一道题", mode)
                self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "好的。"))

    async def test_a_request_for_a_question_is_not_a_request_for_a_lecture(self):
        asked = "先出一道选择题，不要先讲解；答完再根据结果决定讲什么。"
        self.build(MEMORY)
        context = await self.turn(asked)
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "好的，我们来看。"))
        self.build(CONCEPT)
        context = await self.turn(asked)
        self.assertIn("mastery_explain", self.loop.finish_instruction(context, "好的，我们来看。"))

    async def test_only_a_lesson_is_checked_for_the_parts_of_a_lesson(self):
        self.build(CONCEPT)
        lesson = "胆固醇夹在磷脂之间。"
        for message, reply, noted in (
            ("继续", lesson, True),
            ("讲讲这个知识点", lesson, True),
            ("胆固醇是脂质吗？", "是的，它属于固醇类脂质。", False),
            ("继续", "Cholesterol sits between the phospholipids.", False),
        ):
            context = await self.turn(message)
            context.metadata["mastery_control_state"] = "study_explain"
            shown = self.loop.final_text_override(context, reply) or reply
            self.assertEqual("内容不完整" in shown, noted, message)

    async def test_nothing_is_demanded_that_the_step_does_not_have(self):
        self.build(MEMORY)
        await self.finish_module()
        for mode in ("study", "outline"):
            context = await self.turn("这一章我哪里最弱？给我讲讲", mode)
            self.assertIsNone(self.loop.finish_instruction(context, "来看这道题："), mode)


class EveryStepEndsOnACard(TurnCase):
    """How the tutor words a question never costs the learner the card."""

    def settled(self, context):
        cards = context.metadata.get("_settled_cards") or [{}]
        self.assertLessEqual(len(cards), 1)
        return cards[0].get("tool_name"), cards[0].get("metadata", {}).get("mastery_explain", {})

    async def test_a_refused_explanation_is_posed_by_the_program(self):
        for wrong in (
            {"prompt": "请解释这个概念。"},
            {"prompt": "某分子为什么会这样？"},
            {"prompt": ""},
            {"prompt": "Ask: 点0"},
        ):
            with self.subTest(**wrong):
                self.build(CONCEPT)
                self.change(control_state="")
                context = await self.turn("继续")
                explain = T.MasteryExplainTool()
                focus = "高温限制运动\n低温防止堆积"
                first = await self.call(context, explain, knowledge_point_id="k0", **wrong)
                self.assertFalse(first.success)
                self.assertFalse(context.extension("mastery").get("card_posted"))
                second = await self.call(
                    context, explain, knowledge_point_id="k0", focus=focus, **wrong
                )
                self.assertTrue(second.success, second.content)
                card = second.metadata["mastery_explain"]
                self.assertEqual(card["prompt"], "请用自己的话解释「点0」。")
                self.assertEqual(card["focus"], focus.splitlines())
                self.assertTrue(context.extension("mastery").get("card_posted"))
                # The answer to that card is judged like any other.
                self.assertTrue((await self.turn(EXPLANATION)).metadata["mastery_policy"].allows_tool("mastery_assess"))

    async def test_a_good_question_in_a_bad_shape_is_kept(self):
        self.build(CONCEPT)
        context = await self.turn("继续")
        for _ in range(2):
            result = await self.call(
                context, T.MasteryExplainTool(), knowledge_point_id="k0", prompt="解释机会成本。\n举一个例子。"
            )
        self.assertEqual(result.metadata["mastery_explain"]["prompt"], "解释机会成本。 举一个例子。")

    async def test_the_question_fits_the_objective_and_its_language(self):
        self.build(CONCEPT)

        def ask(name, module="模块", kind="explain"):
            progress = self.progress
            progress.modules[0].name = module
            progress.modules[0].knowledge_points[0].name = name
            return T._own_words_ask(progress, "k0", kind)

        self.assertEqual(ask("为什么需要氧气？"), "请用自己的话回答：为什么需要氧气？")
        self.assertEqual(ask("SN2"), "请用自己的话解释「SN2」。")
        self.assertEqual(ask("供需平衡", kind="restate"), "请不看资料，用自己的话复述「供需平衡」的要点。")
        self.assertEqual(ask("Opportunity cost", "Economics"), "Explain in your own words: Opportunity cost")

    async def test_a_lesson_without_its_card_gets_one(self):
        self.build(CONCEPT)
        context = await self.turn("继续")
        self.assertIsNone(self.loop.finish_instruction(context, "胆固醇夹在磷脂之间。"), "the lesson is kept")
        self.assertTrue(await self.loop.settle_finish(context))
        tool, card = self.settled(context)
        self.assertEqual((tool, card["prompt"]), ("mastery_explain", "请用自己的话解释「点0」。"))
        self.assertEqual(self.progress.control_state, "assess")
        # A question of their own is answered without a new card.
        context = await self.turn("为什么夹在中间？")
        self.assertIsNone(self.loop.finish_instruction(context, "因为它有羟基。"))
        self.assertFalse(await self.loop.settle_finish(context))
        self.assertIsNone(self.settled(context)[0])

    async def test_an_owed_explanation_names_its_objective(self):
        self.build(CONCEPT)
        self.change(control_state="study_restate", focus_objective_id="")
        self.assertEqual((self.policy().state_id, self.policy().objective_id), ("study_restate", "k0"))
        context = await self.turn("继续")
        self.assertIsNone(self.loop.finish_instruction(context, "我们来复述一下。"))
        self.assertTrue(await self.loop.settle_finish(context))
        self.assertEqual(self.settled(context)[1]["prompt"], "请不看资料，用自己的话复述「点0」的要点。")

    async def test_an_objective_taken_up_again_keeps_its_card(self):
        self.build(MEMORY, CONCEPT)
        await self.finish_module("k0")
        await self.call(await self.turn("先放一放"), T.MasteryDeferObjectiveTool(), knowledge_point_id="k1")
        self.change(modules=self.progress.modules[:1])
        context = await self.turn("继续")
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "k1")
        await self.call(context, T.MasteryExplainTool(), knowledge_point_id="k1", prompt=PROMPT)
        self.due("k0", last_review_at=time.time() - 3 * 86400)
        self.assertEqual(next_step(self.progress).knowledge_point_id, "k1", "the answer comes first")
        context = await self.turn("我懂了")
        await self.loop.pre_loop(context, None)
        self.assertIsNone(self.loop.finish_instruction(context, "很好。"))
        self.assertTrue(await self.loop.settle_finish(context))
        self.assertEqual(self.settled(context)[0], "mastery_explain")

    async def test_asking_to_be_taught_never_ends_without_the_card(self):
        self.build(CONCEPT)
        context = await self.turn("讲讲这个知识点")
        self.assertIn("mastery_explain", self.loop.finish_instruction(context, "好的。"))
        self.assertTrue(await self.loop.settle_finish(context))
        self.assertEqual(self.settled(context)[0], "mastery_explain")

    async def test_going_on_asks_for_the_card_of_any_step(self):
        self.build(MEMORY)
        self.assertIn("mastery_quiz", self.loop.finish_instruction(await self.turn("继续"), "好。"))
        await self.quiz()
        await self.grade(self.pick(False))
        self.assertIn("mastery_reteach", self.loop.finish_instruction(await self.turn("继续"), "好。"))
        self.change(control_state="micro_drill")
        for message in ("继续", "再来一个", "考我三道"):
            self.assertIn("mastery_micro_drill", self.loop.finish_instruction(await self.turn(message), "好。"), message)

    async def test_a_refused_drill_is_repaired(self):
        self.build(MEMORY)
        await self.quiz()
        await self.grade(self.pick(False))
        self.change(control_state="micro_drill")
        context = await self.turn("只补这个错点")
        drill = {
            "question": "杂合子 Aa 自交，隐性纯合子的基因型是？",
            "options": "A、AA\nB、Aa\nC、aa\nD、以上都对",
            "expected_answer": "C",
        }
        first = await self.call(context, T.MasteryMicroDrillTool(), **drill)
        self.assertFalse(first.success)
        self.assertIn("Rewrite it once", first.content)
        second = await self.call(context, T.MasteryMicroDrillTool(), **drill)
        self.assertTrue(second.success, second.content)
        self.assertEqual(second.metadata["mastery_explain"]["options"], ["A. AA", "B. Aa", "C. aa"])
        self.assertEqual(self.progress.micro_drill_queue[0]["expected_answer"], "C")

    async def test_a_card_sent_back_is_still_owed(self):
        """ "请作答。" with nothing to answer: the tutor stopped after the refusal."""
        lesson = TheLessonIsOnTheCard.LESSON
        for message, spoiled, replies, shown in (
            # The lesson was left out, and never written.
            ("先教我，不要诊断", {}, ("请作答。", "请作答。"), ""),
            # The lesson is in the reply, which nobody sees beside a card.
            ("先教我，不要诊断", {}, (lesson,), lesson),
            ("给我讲讲", {}, ("好的，请看。", lesson), lesson),
            ("给我讲讲", {}, ("请作答。", lesson, "请作答。"), lesson),
            # The question itself was sent back; an earlier one takes its place.
            ("给我讲讲", {"teaching_text": lesson, "expected_answer": "Z"}, ("请作答。", "请作答。"), lesson),
        ):
            with self.subTest(message=message, replies=replies):
                self.build(MEMORY)
                self.change(teaching_cache={})
                context = await self.turn(message)
                question = {
                    "knowledge_point_id": "k0",
                    "question": "胆固醇在膜里起什么作用？",
                    "question_type": "choice",
                    "options": [
                        {"label": "A", "body": "调节膜流动性"},
                        {"label": "B", "body": "把膜蛋白固定不动"},
                    ],
                    "expected_answer": "A",
                    **spoiled,
                }
                self.assertFalse((await self.call(context, T.MasteryQuizTool(), **question)).success)
                for reply in replies:
                    asked = self.loop.finish_instruction(context, reply)
                    if reply == lesson:
                        self.assertIsNone(asked, "a lesson is never taken back")
                    else:
                        self.assertIn("mastery_quiz", asked)
                self.assertTrue(await self.loop.settle_finish(context))
                card = context.metadata["_settled_cards"][0]["metadata"]["mastery_question"]
                self.assertEqual((card["prompt"], card["teaching_text"]), (question["question"], shown))
                left = self.loop.final_text_override(context, replies[-1])
                self.assertEqual(left == "", lesson in replies, "never shown twice")
                self.service.abandon_active_question(PATH)

    async def test_a_card_of_another_step_leaves_its_lesson(self):
        lesson = TheLessonIsOnTheCard.LESSON
        self.build(MEMORY)
        await self.quiz()
        self.service.abandon_active_question(PATH)
        context = await self.turn("给我讲讲吧")
        self.assertFalse(context.metadata["mastery_policy"].allows_tool("mastery_explain"))
        written = json.dumps({"prompt": PROMPT, "teaching_text": lesson})
        context.extension("mastery")["refused_calls"] = [("mastery_explain", written)]
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "讲完了，请复述。"))
        self.assertTrue(await self.loop.settle_finish(context))
        card = context.metadata["_settled_cards"][0]["metadata"]["mastery_question"]
        self.assertEqual(card["teaching_text"], lesson)
        # A lesson on another objective stays off this one's card.
        context = await self.turn("讲讲吧")
        other = {"knowledge_point_id": "k1", "teaching_text": lesson}
        context.extension("mastery")["refused_calls"] = [("mastery_explain", other), ("read_source", {})]
        self.loop.finish_instruction(context, "请复述。")
        self.assertEqual(context.extension("mastery").get("lesson_text"), "")

    async def test_an_answer_in_words_is_not_traded_for_a_card(self):
        self.build(MEMORY)
        context = await self.turn("为什么胆固醇夹在中间？")
        context.extension("mastery")["refused_calls"] = [("mastery_explain", {"prompt": PROMPT})]
        self.assertIsNone(self.loop.finish_instruction(context, "因为它有羟基。"))
        self.assertFalse(await self.loop.settle_finish(context))

    async def test_a_correction_in_words_moves_onto_its_card(self):
        """A model that corrects in prose left the learner on this step for good."""
        lesson = TheLessonIsOnTheCard.LESSON
        for message, graded in (("继续", False), ("B", True)):
            with self.subTest(message):
                self.build(MEMORY)
                self.change(control_state="", micro_drill_queue=[], teaching_cache={})
                await self.quiz()
                await self.grade(self.pick(False))
                context = await self.turn(message)
                context.extension("mastery")["quiz_graded"] = graded
                self.assertIsNone(self.loop.finish_instruction(context, lesson), "the lesson is kept")
                self.assertTrue(await self.loop.settle_finish(context))
                tool, card = self.settled(context)
                self.assertEqual((tool, card["kind"], card["prompt"]), ("mastery_reteach", "reteach", lesson))
                self.assertEqual(self.loop.final_text_override(context, lesson), "", "not shown twice")
                self.assertEqual(self.policy().pending_action, "micro_drill")

    async def test_a_correction_nobody_wrote_comes_from_what_is_known(self):
        lesson = TheLessonIsOnTheCard.LESSON
        for cached, shown in (({"k0": {"source_key": "", "text": lesson}}, lesson), ({}, "胆固醇调节膜的流动性。")):
            with self.subTest(shown):
                self.build(MEMORY)
                self.change(control_state="", micro_drill_queue=[], teaching_cache={})
                await self.quiz(explanation="胆固醇调节膜的流动性。")
                await self.grade(self.pick(False))
                self.change(teaching_cache=cached)
                context = await self.turn("继续")
                for _ in range(2):
                    self.assertIn("mastery_reteach", self.loop.finish_instruction(context, "好。"))
                self.assertTrue(await self.loop.settle_finish(context))
                self.assertEqual(self.settled(context)[1]["prompt"], shown)
                self.assertIsNone(self.loop.final_text_override(context, "好。"))

    async def test_a_drill_nobody_posed_is_posed_by_the_program(self):
        for written in (None, {"question": "胆固醇在低温下做什么？", "options": "A. 防止堆积\nB. 促进凝固", "expected_answer": "C"}):
            with self.subTest(written=written):
                self.build(MEMORY)
                self.change(control_state="", micro_drill_queue=[], teaching_cache={})
                await self.quiz()
                await self.grade(self.pick(False))
                self.change(control_state="micro_drill")
                context = await self.turn("只补这个错点")
                if written:
                    self.assertFalse((await self.call(context, T.MasteryMicroDrillTool(), **written)).success)
                self.assertIn("mastery_micro_drill", self.loop.finish_instruction(context, "好。"))
                self.assertTrue(await self.loop.settle_finish(context))
                tool, card = self.settled(context)
                self.assertEqual((tool, len(card["options"])), ("mastery_micro_drill", 4))
                self.assertEqual(self.progress.pending_question, None)

    async def test_a_drill_can_be_skipped_in_words(self):
        self.build(MEMORY)
        await self.quiz()
        await self.grade(self.pick(False))
        self.change(control_state="micro_drill")
        before = self.progress.mastery_levels
        context = await self.turn("跳过这题")
        self.assertEqual(self.policy().pending_action, "quiz")
        self.assertFalse([row for row in self.progress.micro_drill_queue if not row.get("covered")])
        self.assertEqual(self.progress.mastery_levels, before)
        self.assertTrue((await self.pose(context, "k0")).success)

    async def test_an_explanation_is_not_replaced_by_the_drill(self):
        self.build(MEMORY)
        await self.quiz()
        await self.grade(self.pick(False))
        self.change(control_state="micro_drill")
        lesson = TheLessonIsOnTheCard.LESSON
        for message in ("不知道", "给我讲讲"):
            context = await self.turn(message)
            self.assertIsNone(self.loop.finish_instruction(context, lesson), message)
            self.assertFalse(await self.loop.settle_finish(context), "the words stay")
            self.assertIn("mastery_micro_drill", self.loop.finish_instruction(context, "好。"), message)

    async def test_nothing_said_and_nothing_shown_is_no_turn(self):
        for message in ("给我讲讲", "跳过这题", "不知道"):
            with self.subTest(message):
                self.build(MEMORY)
                context = await self.turn(message)
                self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "我们继续。"))
                self.assertIsNone(self.loop.finish_instruction(context, TheLessonIsOnTheCard.LESSON))
        context = await self.turn("膜为什么是流动的？")
        self.assertIsNone(self.loop.finish_instruction(context, "因为磷脂会移动。"))
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "请作答。"))
        self.build(CONCEPT)
        context = await self.turn("膜为什么是流动的？")
        self.assertIsNone(self.loop.finish_instruction(context, "因为磷脂会移动。"))
        self.assertIn("mastery_explain", self.loop.finish_instruction(context, "因为磷脂会移动。请复述。"))

    async def test_a_right_answer_is_followed_by_the_next_question(self):
        self.build(MEMORY)
        await self.quiz()
        await self.grade(self.pick(True))
        context = await self.turn("A")
        context.extension("mastery")["quiz_graded"] = True
        self.assertIsNone(self.loop.finish_instruction(context, TheLessonIsOnTheCard.LESSON))
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "答得对。"))
        self.assertTrue(await self.loop.settle_finish(context))
        self.assertIsNone(self.settled(context)[0], "never the question they just answered")

    async def test_a_card_for_another_objective_is_still_owed(self):
        self.build(MEMORY, MEMORY)
        context = await self.turn("继续")
        context.metadata["mastery_next_kp_id"] = "k0"
        self.assertFalse((await self.pose(context, "k1")).success)
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "请作答。"))
        self.assertEqual(context.extension("mastery")["card_sent_back"], "mastery_quiz")

    async def test_a_practice_card_sent_back_is_still_owed_and_ends_the_turn(self):
        self.build(MEMORY)
        await self.finish_module()
        context = await self.turn("再练一道变式")
        practice = T.MasteryPracticeTool()
        first = await self.call(context, practice, knowledge_point_id="k0", prompt="解释膜的流动性。\n举例。")
        self.assertFalse(first.success)
        self.assertIn("mastery_practice", self.loop.finish_instruction(context, "请作答。"))
        second = await self.call(context, practice, knowledge_point_id="k0", prompt="解释膜的流动性。")
        self.assertTrue(second.success, second.content)
        self.assertEqual(self.loop.final_text_override(context, ""), "", "the card ends the turn")

    async def test_a_drill_beyond_repair_ends_the_turn_quietly(self):
        self.build(MEMORY)
        await self.quiz()
        await self.grade(self.pick(False))
        queue = [dict(row, question="", options=[]) for row in self.progress.micro_drill_queue]
        self.change(control_state="micro_drill", micro_drill_queue=queue)
        context = await self.turn("只补这个错点")
        for _ in range(2):
            result = await self.call(
                context, T.MasteryMicroDrillTool(), question="胆固醇在低温下做什么？", options="", expected_answer="A"
            )
        self.assertFalse(result.success)
        self.assertIn("do not tell the learner", result.content)
        self.assertIsNone(self.loop.finish_instruction(context, "我们再看一遍。"))


class TheLessonIsOnTheCard(TurnCase):
    """The desktop app shows the card alone, so the lesson has to be on it.

    An answer given with the lesson in view shows that the learner can read.
    """

    LESSON = (
        "胆固醇夹在磷脂分子之间。温度升高时，它的甾环挡住磷脂的尾部，膜不会变得过于松散；"
        "温度降低时，它又让尾部无法紧密排列，膜不会凝固。"
    )

    async def explain(self, message="继续", **arguments):
        context = await self.turn(message)
        result = await self.call(
            context, T.MasteryExplainTool(), knowledge_point_id="k0", prompt=PROMPT, **arguments
        )
        return context, result

    async def judge(self, message, **arguments):
        context = await self.turn(message)
        return await self.call(
            context, T.MasteryAssessTool(), knowledge_point_id="k0", passed=True, **arguments
        )

    async def quiz_card(self, message="继续", **arguments):
        context = await self.turn(message)
        self.asked += 1
        return await self.call(
            context,
            T.MasteryQuizTool(),
            knowledge_point_id="k0",
            question=f"第{self.asked}题：关于细胞膜流动性，哪一项说法是正确的？",
            question_type="choice",
            options=[
                {"label": "A", "body": "胆固醇调节膜流动性"},
                {"label": "B", "body": "膜蛋白完全固定不动"},
            ],
            expected_answer="A",
            **arguments,
        )

    async def test_the_lesson_stands_on_the_explanation_card(self):
        self.build(CONCEPT)
        _, result = await self.explain(teaching_text=self.LESSON)
        self.assertEqual(result.metadata["mastery_explain"]["teaching_text"], self.LESSON)

    async def test_a_lesson_written_beside_a_missing_card_moves_onto_it(self):
        self.build(CONCEPT)
        context = await self.turn("继续")
        self.assertIsNone(self.loop.finish_instruction(context, self.LESSON))
        self.assertTrue(await self.loop.settle_finish(context))
        card = context.metadata["_settled_cards"][0]["metadata"]["mastery_explain"]
        self.assertEqual(card["teaching_text"], self.LESSON)
        self.assertEqual(self.loop.final_text_override(context, self.LESSON), "", "not shown twice")

    async def test_asking_to_be_taught_brings_the_lesson(self):
        self.build(CONCEPT)
        context, result = await self.explain("讲讲这个知识点")
        self.assertFalse(result.success)
        self.assertIn("teaching_text", result.content)
        result = await self.call(
            context, T.MasteryExplainTool(), knowledge_point_id="k0", prompt=PROMPT
        )
        self.assertTrue(result.success, "asked for once, never a dead end")

    async def test_a_restatement_is_made_without_the_lesson(self):
        self.build(CONCEPT)
        self.change(control_state="study_restate", focus_objective_id="k0")
        _, result = await self.explain(kind="restate", teaching_text=self.LESSON)
        self.assertFalse(result.metadata["mastery_explain"].get("teaching_text"))

    async def test_a_copied_lesson_is_not_an_explanation(self):
        self.build(CONCEPT)
        await self.explain(teaching_text=self.LESSON)
        result = await self.judge(self.LESSON)
        self.assertFalse(result.success)
        self.assertIn("word for word", result.content)
        self.assertFalse(self.mastered())
        # The same words without the lesson in view come from memory.
        await self.explain()
        self.assertTrue((await self.judge(self.LESSON)).success)
        self.assertTrue(self.mastered())

    async def test_an_explanation_in_other_words_passes_under_the_lesson(self):
        self.build(CONCEPT)
        await self.explain(teaching_text=self.LESSON)
        self.assertTrue((await self.judge(EXPLANATION)).success)

    async def test_i_get_it_sent_from_the_card_explains_nothing(self):
        self.build(CONCEPT)
        await self.explain(teaching_text=self.LESSON)
        for message in ("我懂了", "明白了，继续", "好的", "我看懂了，继续下一步。", "再讲讲机会成本和沉没成本的区别"):
            with self.subTest(message):
                self.assertFalse((await self.judge(message)).success)
                self.assertFalse(self.mastered())
                context = await self.turn(message)
                self.loop.finish_instruction(context, "很好。")
                self.assertTrue(await self.loop.settle_finish(context))
                self.assertEqual(context.metadata["_settled_cards"][0]["tool_name"], "mastery_explain")

    async def test_a_request_to_be_taught_survives_a_refused_verdict(self):
        self.build(CONCEPT)
        await self.explain(teaching_text=self.LESSON)
        context = await self.turn("再讲讲这个知识点")
        verdict = await self.call(context, T.MasteryAssessTool(), knowledge_point_id="k0", passed=False)
        self.assertFalse(verdict.success)
        self.assertIn("mastery_explain", self.loop.finish_instruction(context, "好的。"))
        self.assertTrue(await self.loop.settle_finish(context))
        self.assertEqual(context.metadata["_settled_cards"][0]["tool_name"], "mastery_explain")

    async def test_answers_under_the_lesson_are_not_evidence(self):
        self.build(MEMORY)
        card = (await self.quiz_card(teaching_text=self.LESSON)).metadata["mastery_question"]
        self.assertEqual((card["teaching_text"], card["teaching_after"]), (self.LESSON, False))
        first = json.loads((await self.grade(self.pick(True))).content)
        self.assertIs(first["result"]["independent"], False, "the card says it does not count")
        for _ in range(3):
            self.assertFalse(self.mastered())
            card = (await self.quiz_card(teaching_text=self.LESSON)).metadata["mastery_question"]
            self.assertTrue(card["teaching_after"], "held back until the question is answered")
            graded = json.loads((await self.grade(self.pick(True))).content)
            self.assertIsNone(graded["result"].get("independent"))
        self.assertTrue(self.mastered())

    async def test_the_lesson_comes_back_when_asked_for(self):
        self.build(MEMORY)
        await self.quiz_card(teaching_text=self.LESSON)
        await self.grade(self.pick(True))
        card = (await self.quiz_card("再讲讲，然后出题")).metadata["mastery_question"]
        self.assertEqual((card["teaching_text"], card["teaching_after"]), (self.LESSON, False))
        graded = json.loads((await self.grade(self.pick(True))).content)
        self.assertIs(graded["result"]["independent"], False)


class ThroughTheHarness(TurnCase):
    """The desktop app runs study turns through the Harness bridge, not the native loop.

    The bridge resolves the same policy (``run_pipeline`` calls
    ``prepare_turn_policy``) and checks each call against it, so the step rules
    and the question check must hold there without help from the loop.
    """

    async def send(self, context, name, **arguments):
        from integration.harness_turn import _dispatch_surface_tool

        case = self

        class Pipeline:
            async def _dispatch_tool_calls(self, *, tool_calls, context, **_kwargs):
                call = tool_calls[0]
                tool = {"mastery_quiz": T.MasteryQuizTool, "mastery_explain": T.MasteryExplainTool}[call["name"]]()
                result = await tool.execute(
                    **case.loop.augment_kwargs(call["name"], json.loads(call["arguments"]), context)
                )
                return SimpleNamespace(
                    succeeded_tools=(call["name"],) if result.success else (),
                    tool_metadata_by_id={call["id"]: result.metadata or {}},
                    tool_messages=[{"role": "tool", "content": result.content}],
                    model_messages=[],
                    pause=None,
                    sources=[],
                    terminate=False,
                )

            def _capability_final_text_override(self, context, final_text):
                return case.loop.final_text_override(context, final_text)

        entry = {"pipeline": Pipeline(), "context": context, "stream": None, "calls": {}, "owner": "fixture"}
        return entry, await _dispatch_surface_tool(entry, name, arguments, "call-1")

    def question(self, stem, *bodies):
        return {
            "question": stem,
            "question_type": "choice",
            "options": [{"label": label, "body": body} for label, body in zip("ABCD", bodies)],
            "expected_answer": "A",
        }

    async def test_an_ordinary_question_of_any_subject_is_posed(self):
        self.build(MEMORY)
        for stem, *bodies in (
            ("安史之乱带来了什么后果？", "藩镇割据削弱了中央", "科举制度就此废除"),
            ("What does voltage measure?", "Energy per unit of charge", "Charge per second"),
            ("第 3 株豌豆表现隐性性状，它的基因型是？", "aa", "Aa", "AA"),
        ):
            with self.subTest(stem):
                entry, _ = await self.send(
                    await self.turn("出题吧"), "mastery_quiz", knowledge_point_id="k0", **self.question(stem, *bodies)
                )
                self.assertTrue(entry.get("mastery_quiz_posted"))
                self.assertEqual(self.progress.pending_question.prompt, stem)

    async def test_an_explanation_of_any_subject_is_asked_for_with_its_lesson(self):
        self.build(CONCEPT)
        lesson = "做一个选择就要放弃别的选择，被放弃的里面最有价值的那一个就是机会成本。"
        entry, _ = await self.send(
            await self.turn("继续"), "mastery_explain", knowledge_point_id="k0", prompt="什么是机会成本？", teaching_text=lesson
        )
        self.assertTrue(entry.get("mastery_explain_posted"))
        self.assertEqual(self.progress.control_state, "assess")

    async def test_a_lesson_on_a_card_of_another_step_is_asked_for_again(self):
        self.build(MEMORY)
        context = await self.turn("先教我，不要诊断")
        entry, answer = await self.send(
            context, "mastery_explain", knowledge_point_id="k0", prompt=PROMPT, teaching_text=TheLessonIsOnTheCard.LESSON
        )
        self.assertFalse(entry.get("mastery_explain_posted"))
        self.assertIn("not part of the current mastery step", answer["content"])
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "讲完了，请复述。"))
        question = self.question("胆固醇在膜里起什么作用？", "调节膜流动性", "把膜蛋白固定不动")
        entry, _ = await self.send(context, "mastery_quiz", knowledge_point_id="k0", **question)
        self.assertFalse(entry.get("mastery_quiz_posted"), "the lesson is still missing")
        self.assertIn("mastery_quiz", self.loop.finish_instruction(context, "请作答。"))
        self.assertTrue(await self.loop.settle_finish(context))
        card = context.metadata["_settled_cards"][0]["metadata"]["mastery_question"]
        self.assertEqual(card["teaching_text"], TheLessonIsOnTheCard.LESSON)

    async def test_extra_practice_is_given_once_the_target_is_reached(self):
        self.build(MEMORY)
        await self.finish_module("k0")
        self.service.open_next_module(PATH)
        await self.finish_module("later")
        question = self.question("安史之乱带来了什么后果？", "藩镇割据削弱了中央", "科举制度就此废除")
        entry, answer = await self.send(
            await self.turn("谢谢", mode="review"), "mastery_quiz", knowledge_point_id="k0", **question
        )
        self.assertFalse(entry.get("mastery_quiz_posted"), "nothing is due and nobody asked")
        self.assertIn("ack_review", answer["content"])
        entry, _ = await self.send(
            await self.turn("再练 3 题", mode="review"), "mastery_quiz", knowledge_point_id="k0", **question
        )
        self.assertTrue(entry.get("mastery_quiz_posted"))


class AnotherCourse(TurnCase):
    """The learner asks, in the conversation, for another course or for none."""

    def build_other(self):
        self.service.replace_modules_for_path(
            "other",
            [
                LearningModule(
                    id="n1",
                    name="另一门课",
                    order=0,
                    knowledge_points=[KnowledgePoint(id="n-k0", name="别的点", type=MEMORY, module_id="n1")],
                )
            ],
            identity_mode="explicit",
        )

    async def test_the_new_course_can_ask_its_own_question(self):
        self.build(MEMORY)
        self.build_other()
        context = await self.turn("换到另一门课")
        await self.call(context, T.MasteryStatusTool())
        self.assertEqual(self.sessions.preferences["mastery_next_kp_id"], "k0")
        await self.call(context, T.MasterySwitchTool(), path_id="other")
        remembered = self.sessions.preferences
        self.assertEqual(remembered["mastery_path_id"], "other")
        self.assertEqual(remembered["mastery_goal_id"], "other")
        self.assertEqual(remembered["mastery_group_id"], "other")
        self.assertEqual(remembered["mastery_objective_id"], "")
        self.assertEqual(remembered["mastery_next_kp_id"], "")
        # The rest of the same turn, in DeepTutor's own loop, is on the new course.
        self.assertEqual(context.metadata["mastery_policy"].objective_id, "n-k0")
        posed = await self.pose(context, "n-k0")
        self.assertTrue(posed.success, posed.content)

    async def test_the_same_course_again_forgets_nothing(self):
        self.build(MEMORY)
        context = await self.turn("回到这门课")
        self.sessions.preferences["mastery_path_id"] = PATH
        await self.call(context, T.MasteryStatusTool())
        await self.call(context, T.MasterySwitchTool(), path_id=PATH)
        self.assertEqual(self.sessions.preferences["mastery_next_kp_id"], "k0")

    async def test_leaving_keeps_the_progress_and_drops_the_course(self):
        self.build(MEMORY)
        context = await self.turn("先不学了")
        await self.call(context, T.MasteryStatusTool())
        await self.call(context, T.MasteryLeaveTool())
        self.assertEqual(self.sessions.preferences["mastery_path_id"], "")
        self.assertEqual(self.sessions.preferences["mastery_next_kp_id"], "")
        self.assertTrue(self.progress.modules)


class ThroughPlainChat(TurnCase):
    """A course conversation can run the chat action, which has the tutor's tools too."""

    async def offered(self, message):
        """What the chat pipeline shows the model for *message*, without calling one."""
        from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline

        seen = {}

        class Loop:
            def __init__(self, *, context, enabled_tools, **_kwargs):
                seen.update(policy=context.metadata.get("mastery_policy"), tools=set(enabled_tools))

            async def run(self):
                return {}

        with patch("deeptutor.agents.loop.pipeline.get_llm_config", lambda: SimpleNamespace(model="test")):
            pipeline = AgenticChatPipeline(language="zh")
        context = UnifiedContext(
            session_id="session",
            user_message=message,
            metadata={
                "mastery_mode": True,
                "mastery_path_id": PATH,
                "mastery_session_mode": "study",
                "learner_message": message,
            },
        )
        context.runtime.workspace = object()
        with (
            # Without the Host, DeepTutor's own loop runs the turn.
            patch("integration.harness_turn.enabled", return_value=False),
            patch("deeptutor.agents.loop.pipeline.AgentLoop", Loop),
            patch.object(pipeline, "_build_openai_client", lambda: None),
            patch.object(pipeline, "_can_use_native_tool_calling", lambda: True),
        ):
            await pipeline.run(context, None)
        return seen

    async def test_the_step_rules_hold_there(self):
        self.build(MEMORY)
        seen = await self.offered("继续")
        self.assertIn("mastery_quiz", seen["tools"])
        self.assertLessEqual(seen["tools"], set(seen["policy"].offered_tools))
        await self.finish_module()
        await self.pose(await self.turn("再练 3 题"), "k0")
        seen = await self.offered("够了，不练了")
        self.assertIsNone(self.progress.pending_question)
        self.assertEqual(seen["policy"].state_id, "module_summary")
        self.assertNotIn("mastery_quiz", seen["tools"])


class QuestionsOutsideTheMaterials(TurnCase):
    def excerpts(self, body, expected="A"):
        kwargs = {"_mastery_loop_state": {}, "_mastery_lesson_excerpts": "磷脂分子侧向扩散很快。"}
        options = [{"label": "A", "body": body}, {"label": "B", "body": "别的"}]
        return [
            T._answer_misses_the_excerpts(kwargs, self.progress, "k0", options, expected)
            for _ in range(2)
        ]

    def test_an_answer_the_book_lacks_is_questioned_once(self):
        self.build(MEMORY)
        self.assertEqual(self.excerpts("磷脂分子侧向扩散"), [False, False])
        self.assertEqual(self.excerpts("细胞周期分为三个阶段"), [True, False])

    def test_a_calculated_answer_is_not_looked_up(self):
        self.build(MEMORY)
        self.assertEqual(self.excerpts("28"), [False, False])
        self.assertFalse(answer_is_worded("28", "磷脂分子侧向扩散很快。"))


class WhatTheLearnerAsks(unittest.TestCase):
    def test_nothing_learned_yet(self):
        self.check(
            is_new_to_subject,
            ("完全从零", "0基础", "我是第一次学，高中学过一点生物", "没有任何生物基础", "没学过细胞生物学",
             "什么都不会", "无", "complete beginner", "no prior knowledge", "never studied it"),
            ("学过膜，没学过信号通路", "有高中生物基础", "不是零基础", "基础薄弱", "没系统学过，但看过视频",
             "从零散的笔记里学过", "not a beginner", "know the basics", ""),
        )
        self.check(
            asks_to_be_tested_first,
            ("先考我再讲", "希望先做题", "Quiz me first"),
            ("先讲再考", "不要先考我", "多做题", "先考虑例子"),
        )

    def check(self, asks, yes, no):
        for message in yes:
            self.assertTrue(asks(message), message)
        for message in no:
            self.assertFalse(asks(message), message)

    def test_explanations(self):
        self.check(
            asks_for_explanation,
            ("解释一下区别", "不要只讲解而不出卡，先讲清原理", "Teach me from one example"),
            (
                "先出一道选择题，不要先讲解",
                "考我「解释方差」",
                "Don't explain, just quiz me",
                "这解释了为什么流动性稳定",
            ),
        )

    def test_questions(self):
        self.check(
            asks_for_question,
            ("先出一道选择题，不要先讲解", "再来一道", "Quiz me on this", "给我出个小测验"),
            ("先别出题", "为什么选 B？", "我做错了一道题", "继续", "出一道问答题"),
        )
        self.check(
            asks_for_another_question,
            ("换一道题", "下一题", "给我另一道题", "Give me a different question"),
            ("这道题是什么意思？", "换个角度讲", "不要换题"),
        )

    def test_drills_and_practice(self):
        answer = "请调用 mastery_micro_drill_result，point_id=a，answer=B。不要重新出题。"
        self.assertTrue(answers_micro_drill(answer))
        self.check(
            asks_for_micro_drill,
            ("只补这个错点", "继续下一个错点，出一道单选微练习。"),
            (answer, "错点都练完了，继续下一步。", "what is a microtubule?"),
        )
        self.check(asks_for_practice, ("再练一道",), (answer, "in practice this never happens"))

    def test_how_many_more(self):
        for message, count in {
            "再练 3 题": 3,
            "给我出十道题": 10,
            "再来两道选择题": 2,
            "Give me 3 more practice questions.": 3,
            "多练几道题": 3,
            "再出二十道题": 10,
            "再来十五道题": 10,
            "考我三道": 3,
            "再来 3 道": 3,
            "再来两个吧": 2,
            "再来": 1,
            "继续练习": 1,
            "give me three more questions": 3,
            "Practice 3 more": 3,
            "two more please": 2,
            "ask me a few more questions": 3,
            "考我": 1,
            "再练第3题": 1,
            "再出 99 道题": 10,
            "第3题为什么错？": 0,
            "我练了三道题": 0,
            "别出题了": 0,
            "继续": 0,
            "再来一个例子": 0,
            "我多练了三道题": 0,
            "Can I ask you a question about osmosis?": 0,
            "I have two more questions": 0,
            "no more questions": 0,
            "这三道理由哪个对？": 0,
        }.items():
            self.assertEqual(asks_for_more_questions(message), count, message)

    def test_enough(self):
        self.check(
            asks_to_stop,
            (
                "够了", "不练了", "不想练了，今天到这里", "不要再出题了", "先休息一下", "stop", "enough for today",
                "no more questions", "够了 不练了", "我有点累了", "今天就先这样吧", "明天再继续", "I'm done for today",
                "ok, let's stop here", "选 A，够了",
            ),
            (
                "不要停", "还不够", "继续", "再练 3 题", "它停留在膜上吗？", "don't stop", "够了吗？",
                # Answers, and explanations, that contain the words.
                "stop codon", "翻译停止", "能量够了", "反应到这里结束", "There is enough ATP", "细胞停在 G1 期",
                "酶不做功", "结束",
            ),
        )
        self.check(
            just_stops,
            ("够了，不练了", "好的，今天先到这里，谢谢！", "I'm tired. Thanks!"),
            ("选 A，够了", "够了，开始下一模块", "谢谢", "胆固醇限制磷脂乱动，先到这里"),
        )
        self.check(
            just_leaves,
            ("够了", "开始下一模块。", "跳到下一章吧", "ok, go to the next module"),
            ("DNA 聚合酶加上下一个单元", "下一章讲什么？", "继续", "选 B，然后开始下一章"),
        )

    def test_lessons_instead_of_a_test(self):
        self.check(
            asks_for_lessons_first,
            (
                "先教我", "直接讲吧", "从头开始讲", "别考我了", "不要测试，先学", "我零基础", "跳过诊断",
                "不想做题", "Teach me first", "skip the quiz", "please don't test me",
            ),
            (
                "先出一道题，看看我已经会了什么", "解释一下胆固醇", "Teach me what osmosis is", "先不要讲，考我", "不要考虑温度", "不用测定浓度",
                "跳过这道题", "先学到这里", "不是零基础", "继续", "The answer is no test tube", "没学过",
            ),
        )
        self.check(
            just_passes,
            (
                "不会", "我不知道", "这个没学过", "不太清楚呢", "真的不会，跳过吧", "跳过这道题", "下一题",
                "I don't know", "no idea", "I never learned this", "skip this one", "Not sure",
            ),
            (
                "不会改变", "不知道是不是 A", "不会，讲解一下", "没有", "膜不会凝固", "跳过诊断", "懂了", "继续",
                "I don't know why the membrane moves", "",
            ),
        )
        self.check(
            just_skips,
            ("跳过", "跳过这道题", "这题跳过吧", "真的不会，跳过吧", "我想跳过这题", "Skip this question", "skip it please"),
            (
                "不会", "下一题", "跳过诊断", "跳过 G1 期直接进入 S 期", "细胞跳过这个检查点", "不要跳过这道题", "够了",
                "A，跳过", "skip the quiz", "exon skipping", "",
            ),
        )

    def test_the_same_words_again_and_again_take_no_time(self):
        words = "这题 不会 没学过 别 考 懂了 学会 那就 好 嗯 看懂 讲讲 我们 就 先 停 够了 不练了 下一章 今天 休息一下 谢谢 直接到 没有 完全 ok i the stop enough".split()
        asks = (
            is_explanation, just_goes_on, just_leaves, asks_to_stop, asks_for_more_questions, asks_for_question,
            asks_for_explanation, asks_for_practice, asks_for_micro_drill, asks_to_go_on, asks_to_start_studying,
            asks_for_lessons_first, just_passes, just_skips, is_new_to_subject, asks_to_be_tested_first,
        )
        for first in words:
            for second in words:
                started = time.perf_counter()
                for joint in ("", " "):
                    message = joint.join([first, second] * 12)
                    for ask in asks:
                        ask(message + "，酶")
                        ask(message + "酶")
                self.assertLess(time.perf_counter() - started, 2, first + second)

    def test_nothing_but_going_on(self):
        self.check(
            just_goes_on,
            (
                "继续", "好的，继续吧！", "那我们开始吧", "接着讲", "开始下一模块。", "我懂了",
                "我看懂了，继续下一步。", "错点都练完了，继续下一步。", "Next", "ok let's continue",
                "I understand. Let's continue.",
            ),
            ("下一步反应是什么？", "继续讲讲刚才的例子", "不要继续", "我不懂", "what is the next step?", "…", ""),
        )

    def test_moving_on(self):
        self.check(asks_to_go_on, ("继续", "我看懂了，下一章", "keep going"), ("先别继续", "讲讲这一章的重点", "谢谢"))
        self.check(
            asks_to_start_studying,
            ("可以，开始学习吧", "好，开始吧", "开始下一模块。", "Let's start"),
            ("开始调整第二章", "先不要开始学习", "什么时候开始学习？", "可以"),
        )


if __name__ == "__main__":
    unittest.main()
