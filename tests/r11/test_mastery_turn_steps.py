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
from deeptutor.capabilities.mastery.guidance import next_action  # noqa: E402
from deeptutor.capabilities.mastery.loop import MasteryLoopCapability  # noqa: E402
from deeptutor.capabilities.mastery.turn_policy import prepare_turn_policy  # noqa: E402
from deeptutor.core.context import UnifiedContext  # noqa: E402
from deeptutor.learning.control_plane import (  # noqa: E402
    STATE_ACTIONS,
    ControlState,
    build_state,
    next_step,
)
from deeptutor.learning.lesson_brief import answer_is_worded  # noqa: E402
from deeptutor.learning.mastery_policy import (  # noqa: E402
    SHARED_TOOLS,
    STEP_CARD_TOOLS,
    WORKSPACE_READ_TOOLS,
    resolve_mastery_policy,
    tools_for_actions,
)
from deeptutor.learning.requests import (  # noqa: E402
    answers_micro_drill,
    asks_for_another_question,
    asks_for_explanation,
    asks_for_micro_drill,
    asks_for_practice,
    asks_for_question,
    asks_to_go_on,
    asks_to_start_studying,
)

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

    async def pose(self, context, kp_id):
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

    async def test_a_miss_in_the_diagnostic_owes_no_drill(self):
        self.build(CONCEPT, MEMORY)
        self.change(diagnostic_state="running", diagnostic_total=0)
        for _ in range(3):
            await self.quiz()
            await self.grade(self.pick(False))
        self.assertEqual(self.progress.diagnostic_state, "done")
        self.assertEqual(self.progress.micro_drill_queue, [])
        self.assertIn(self.policy().state_id, {"study_explain", "study_quiz"})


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
        self.assertNotIn("No review is due", next_action(state))
        await self.answer(kp_id="k1", mode="review")
        state = build_state(self.progress, mode="review")
        self.assertEqual((state.objective_id, state.summary["due_count"]), ("k0", 0))
        self.assertIn("No review is due", next_action(self.policy("review")))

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

    def test_a_topic_without_materials_may_read_the_folder(self):
        self.build(MEMORY)
        for has_materials in (True, False):
            offered = resolve_mastery_policy(self.progress, has_materials=has_materials)
            self.assertEqual("workspace_read" in offered.offered_tools, not has_materials)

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

    async def test_nothing_is_demanded_that_the_step_does_not_have(self):
        self.build(MEMORY)
        await self.finish_module()
        for mode in ("study", "outline"):
            context = await self.turn("这一章我哪里最弱？给我讲讲", mode)
            self.assertIsNone(self.loop.finish_instruction(context, "来看这道题："), mode)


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
            asks_for_micro_drill, ("只补这个错点",), (answer, "what is a microtubule?")
        )
        self.check(asks_for_practice, ("再练一道",), (answer, "in practice this never happens"))

    def test_moving_on(self):
        self.check(asks_to_go_on, ("继续", "我看懂了，下一章", "keep going"), ("先别继续", "讲讲这一章的重点", "谢谢"))
        self.check(
            asks_to_start_studying,
            ("可以，开始学习吧", "好，开始吧", "Let's start"),
            ("开始调整第二章", "先不要开始学习", "什么时候开始学习？", "可以"),
        )


if __name__ == "__main__":
    unittest.main()
