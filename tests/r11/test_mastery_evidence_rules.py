"""An objective is marked mastered only on evidence the learner really gave.

Contract for ADR 0029. Every case drives the same tools a study turn uses, on a
real store in a temporary folder: how many correct answers a gate needs, what
does not count towards it, and which verdicts the engine refuses to record.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.capabilities.mastery import tools as T  # noqa: E402
from deeptutor.capabilities.mastery.loop import MasteryLoopCapability  # noqa: E402
from deeptutor.core.context import UnifiedContext  # noqa: E402
from deeptutor.learning import policy  # noqa: E402
from deeptutor.learning.control_plane import build_state  # noqa: E402
from deeptutor.learning.grading import (  # noqa: E402
    asks_for_help,
    gives_up,
    grade_answer,
    is_explanation,
    said_by_learner,
)
from deeptutor.learning.mastery import MASTERY_GATE, compute_mastery  # noqa: E402
from deeptutor.learning.mastery_policy import resolve_mastery_policy  # noqa: E402
from deeptutor.learning.models import (  # noqa: E402
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
)
from deeptutor.learning.pending import asks_about_options, is_typed_choice  # noqa: E402
from deeptutor.learning.service import LearningService  # noqa: E402
from deeptutor.learning.storage import LearningStore  # noqa: E402
from deeptutor.services.session.turns.learning_adapter import LearningTurnAdapter  # noqa: E402

MEMORY, CONCEPT = KnowledgeType.MEMORY, KnowledgeType.CONCEPT
PATH = "path"
EXPLANATION = "高温时胆固醇限制磷脂运动，低温时它防止磷脂紧密堆积"
OPTIONS = [
    {"label": "A", "body": "胆固醇调节膜流动性"},
    {"label": "B", "body": "膜蛋白完全固定不动"},
    {"label": "C", "body": "磷脂无法侧向扩散"},
    {"label": "D", "body": "温度不影响膜流动性"},
]


class _Adapter(LearningTurnAdapter):
    async def _publish_live_event(self, *_args):
        return {}


class _Execution:
    session_id = "session"
    turn_id = "turn"


class MasteryCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name) / "learning"
        root.mkdir()

        def init(store, root_arg=None):
            store._root = root

        for patcher in (
            patch.object(LearningStore, "__init__", init),
            patch.object(T, "_sync_mastery_attempt_to_question_bank", AsyncMock()),
            patch.object(T, "_sync_qualitative_to_question_bank", AsyncMock()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.asked = 0

    def build(self, *types):
        points = [
            KnowledgePoint(id=f"k{i}", name=f"点{i}", type=kind, module_id="m1")
            for i, kind in enumerate(types)
        ]
        self.service = LearningService(LearningStore())
        self.service.replace_modules_for_path(
            PATH,
            [
                LearningModule(id="m1", name="模块", order=0, knowledge_points=points),
                # Keeps the path unfinished, so review still has questions to ask.
                LearningModule(
                    id="m2",
                    name="下一模块",
                    order=1,
                    knowledge_points=[
                        KnowledgePoint(id="later", name="后面", type=MEMORY, module_id="m2")
                    ],
                ),
            ],
            identity_mode="explicit",
        )
        self.change(current_module_id="m1", diagnostic_state="done", chapter_test_passed=False)

    def change(self, **fields):
        def apply(tx):
            for name, value in fields.items():
                setattr(tx.progress, name, value)
            tx.touch()

        self.service.store.mutate(PATH, apply)

    @property
    def progress(self):
        return LearningStore().load(PATH)

    def policy(self, mode="study"):
        return resolve_mastery_policy(self.progress, mode=mode)

    def mastered(self, kp_id="k0"):
        return policy.is_mastered(
            self.progress, policy.find_knowledge_point(self.progress, kp_id)[0]
        )

    async def quiz(self, kp_id="k0", mode="study", question="", explanation=""):
        self.asked += 1
        result = await T.MasteryQuizTool().execute(
            _mastery_path_id=PATH,
            _mastery_session_mode=mode,
            knowledge_point_id=kp_id,
            question=question or f"第{self.asked}题：关于细胞膜流动性，哪一项说法是正确的？",
            question_type="choice",
            options=OPTIONS,
            expected_answer="A",
            explanation=explanation,
        )
        self.assertTrue(result.success, result.content)
        return self.progress.pending_question

    def pick(self, right):
        question = self.progress.pending_question
        return next(
            o.label for o in question.options if (o.label == question.expected_answer) == right
        )

    async def grade(self, answer="", **kwargs):
        return await T.MasteryGradeTool().execute(_mastery_path_id=PATH, answer=answer, **kwargs)

    async def answer(self, right=True, **quiz):
        await self.quiz(**quiz)
        result = await self.grade(self.pick(right))
        self.assertTrue(result.success, result.content)
        if not right:
            # Teaching and the drill are not what is under test.
            self.change(control_state="", micro_drill_queue=[])
        return json.loads(result.content)

    async def explain_card(self, mode="study", kind="explain"):
        result = await T.MasteryExplainTool().execute(
            _mastery_path_id=PATH,
            _mastery_session_mode=mode,
            _mastery_policy=self.policy(mode),
            _session_id="session",
            knowledge_point_id="k0",
            prompt="请用自己的话解释胆固醇如何调节细胞膜的流动性，并说明高温和低温下的不同作用。",
            kind=kind,
        )
        self.assertTrue(result.success, result.content)

    async def assess(self, passed, message=EXPLANATION, mode="study", **kwargs):
        policy_now = self.policy(mode)
        self.assertIn("mastery_assess", policy_now.allowed_tools)
        return await T.MasteryAssessTool().execute(
            _mastery_path_id=PATH,
            _mastery_session_mode=mode,
            _mastery_policy=policy_now,
            _mastery_learner_message=message,
            knowledge_point_id="k0",
            passed=passed,
            **kwargs,
        )


class QuantitativeGate(MasteryCase):
    def test_three_correct_in_a_row_open_the_gate(self):
        for history in ("", "R", "RR", "WR", "WRR", "RRW", "RRWRR"):
            self.assertLess(compute_mastery([c == "R" for c in history]), MASTERY_GATE, history)
        for history in ("RRR", "WRRR", "RWRRR", "WWWWRRR"):
            self.assertGreaterEqual(
                compute_mastery([c == "R" for c in history]), MASTERY_GATE, history
            )

    async def test_one_correct_answer_after_a_mistake_is_not_mastery(self):
        self.build(MEMORY, MEMORY)
        await self.answer(right=False)
        for needed in (2, 1):
            payload = await self.answer()
            self.assertFalse(payload["mastered"])
            self.assertEqual(payload["correct_still_needed"], needed)
            self.assertEqual(policy.next_objective(self.progress).knowledge_point_id, "k0")
        self.assertTrue((await self.answer())["mastered"])
        self.assertEqual(policy.next_objective(self.progress).knowledge_point_id, "k1")

    async def test_a_later_mistake_reopens_the_objective(self):
        self.build(MEMORY)
        for _ in range(3):
            await self.answer()
        self.assertTrue(self.mastered())
        await self.answer(right=False, mode="review")
        self.assertFalse(self.mastered())

    async def test_the_same_question_again_does_not_count(self):
        self.build(MEMORY, MEMORY)
        payloads = [await self.answer(question="关于细胞膜流动性，哪一项说法是正确的？") for _ in range(4)]
        self.assertEqual([p["counted"] for p in payloads], [True, False, False, False])
        self.assertFalse(self.mastered())

    async def test_an_answer_after_help_does_not_count(self):
        self.build(MEMORY, MEMORY)
        question = "关于细胞膜流动性，哪一项说法是正确的？"
        await self.quiz(question=question)
        context = UnifiedContext(
            session_id="session",
            user_message="[Workspace Context]\nnotes",
            metadata={
                "mastery_mode": True,
                "mastery_path_id": PATH,
                "learner_message": "给我一点提示",
            },
        )
        await MasteryLoopCapability().pre_loop(context, None)
        self.assertEqual(self.progress.pending_question.hints_used, 1)
        # Putting the same card back does not wash the help off it.
        payload = await self.answer(question=question)
        self.assertTrue(payload["is_correct"])
        self.assertFalse(payload["counted"])
        self.assertTrue((await self.answer())["counted"])

    async def test_asking_whether_an_option_is_right_is_help(self):
        # "是 B 吗" got a reply, and the next pick counted as if nothing had been said.
        for message, hints in (("是 B 吗", 1), ("B or C?", 1), ("我选 B，对吗？", 0), ("谢谢", 0)):
            self.build(MEMORY)
            await self.quiz()
            context = UnifiedContext(
                session_id="session",
                user_message=message,
                metadata={
                    "mastery_mode": True,
                    "mastery_path_id": PATH,
                    "learner_message": message,
                },
            )
            await MasteryLoopCapability().pre_loop(context, None)
            self.assertEqual(self.progress.pending_question.hints_used, hints, message)

    async def test_a_correct_answer_never_lowers_recorded_progress(self):
        self.build(MEMORY)
        self.change(mastery_levels={"k0": 0.95})
        await self.answer(mode="review")
        self.assertEqual(self.progress.mastery_levels["k0"], 0.95)

    async def test_the_module_stays_open_until_every_gate_is_cleared(self):
        self.build(MEMORY)
        for _ in range(2):
            await self.answer()
        self.assertEqual(self.progress.mastery_levels["k0"], 0.8)
        self.assertEqual(build_state(self.progress).state_id, "study_quiz")
        await self.answer()
        # The answer that finishes the module opens its test; it does not sit it.
        self.assertFalse(self.progress.chapter_test_passed)
        self.assertEqual(build_state(self.progress).state_id, "chapter_test")


class QualitativeGate(MasteryCase):
    async def test_choice_answers_alone_never_master_a_concept(self):
        self.build(CONCEPT, MEMORY)
        self.service.set_review_focus(PATH, "k0")
        await self.answer(mode="review")
        self.assertFalse(self.mastered())
        self.assertEqual(build_state(self.progress, mode="review").state_id, "study_restate")

    async def test_an_explanation_can_be_assessed_in_both_modes(self):
        for mode, kind in (("study", "explain"), ("review", "restate")):
            with self.subTest(mode=mode):
                self.build(CONCEPT, MEMORY)
                self.change(
                    qualitative_mastery={},
                    mastery_levels={},
                    learning_evidence=[],
                    control_state="study_restate" if mode == "review" else "",
                    focus_objective_id="k0",
                )
                await self.explain_card(mode, kind)
                self.assertTrue((await self.assess(True, mode=mode)).success)
                self.assertTrue(self.mastered())

    async def test_nothing_is_recorded_when_nothing_was_explained(self):
        self.build(CONCEPT, MEMORY)
        await self.explain_card()
        for message in ("继续", "我懂了，下一题", "ok next", "胆固醇是什么？为什么能调节？"):
            for passed in (True, False):
                result = await self.assess(passed, message)
                self.assertFalse(result.success, message)
        self.assertEqual(self.progress.qualitative_mastery, {})
        self.assertEqual(self.progress.learning_evidence, [])
        # The learner still owes the explanation, and can still give it.
        self.assertEqual(self.policy().objective_id, "k0")

    async def test_giving_up_is_a_fail_and_never_a_pass(self):
        self.build(CONCEPT, MEMORY)
        await self.explain_card()
        self.assertFalse((await self.assess(True, "我不知道")).success)
        self.assertTrue((await self.assess(False, "我不知道")).success)
        self.assertIs(self.progress.qualitative_mastery["k0"], False)

    async def test_a_pass_must_agree_with_its_own_rubric(self):
        for passed, points in (
            ("false", ""),
            (True, "高温 | correct |\n低温 | wrong | 防止堆积"),
            (True, "高温 | partial |\n低温 | partial |"),
        ):
            with self.subTest(passed=passed, points=points):
                self.build(CONCEPT, MEMORY)
                self.change(qualitative_mastery={}, learning_evidence=[], control_state="")
                await self.explain_card()
                payload = json.loads((await self.assess(passed, points=points)).content)
                self.assertFalse(payload["passed"])
                self.assertFalse(self.mastered())

    async def test_only_the_explained_objective_is_assessed(self):
        self.build(CONCEPT, CONCEPT)
        await self.explain_card()
        result = await T.MasteryAssessTool().execute(
            _mastery_path_id=PATH,
            _mastery_policy=self.policy(),
            _mastery_learner_message=EXPLANATION,
            knowledge_point_id="k1",
            passed=True,
        )
        self.assertFalse(result.success)
        self.assertFalse(self.mastered("k1"))

    async def test_the_finish_guard_waits_for_an_explanation(self):
        self.build(CONCEPT, MEMORY)
        await self.explain_card()
        for message, demanded in (("什么是磷脂？", False), (EXPLANATION, True)):
            context = UnifiedContext(
                session_id="session",
                user_message=message,
                metadata={"mastery_mode": True, "mastery_path_id": PATH},
            )
            capability = MasteryLoopCapability()
            await capability.pre_loop(context, None)
            asked = capability.finish_instruction(context, "好的。") or ""
            self.assertEqual("mastery_assess" in asked, demanded, message)


class LearnerAnswers(MasteryCase):
    async def test_a_typed_answer_is_graded_as_the_learner_wrote_it(self):
        self.build(MEMORY, MEMORY)
        self.assertNotIn("mastery_grade", self.policy().allowed_tools)
        await self.quiz()
        self.assertIn("mastery_grade", self.policy().allowed_tools)
        right, wrong = self.pick(True), self.pick(False)
        for message in (f"为什么{wrong}不对？", f"不是{right}", "这题什么意思"):
            result = await self.grade(right, _mastery_learner_message=message)
            self.assertFalse(result.success, message)
        self.assertEqual(self.progress.quiz_attempts, [])
        # The model relays the right key, the learner typed the wrong one.
        result = await self.grade(right, _mastery_learner_message=f"我选{wrong}")
        self.assertFalse(json.loads(result.content)["is_correct"])

    async def test_an_ungraded_answer_is_not_thrown_away(self):
        self.build(MEMORY, MEMORY)
        question = await self.quiz()
        self.service.record_question_answer(
            PATH, question.expected_answer, interaction_id=question.question_id
        )
        result = await T.MasteryQuizTool().execute(
            _mastery_path_id=PATH,
            knowledge_point_id="k0",
            question="另一道题：关于细胞膜流动性，哪一项说法是正确的？",
            question_type="choice",
            options=OPTIONS,
            expected_answer="A",
        )
        self.assertFalse(result.success)
        payload = json.loads((await self.grade(question_id=question.question_id)).content)
        self.assertTrue(payload["is_correct"])

    async def test_the_skip_button_drops_the_question_without_credit(self):
        self.build(MEMORY)
        question = await self.quiz()
        payload = await _Adapter()._skip_card_question(
            _Execution(), path_id=PATH, skip={"question_id": question.question_id}
        )
        self.assertTrue(payload["skipped"])
        self.assertIsNone(self.progress.pending_question)
        self.assertEqual(self.progress.quiz_attempts, [])
        self.assertFalse(self.mastered())

    async def test_enough_closes_the_card_of_an_extra_question_only(self):
        self.build(MEMORY)
        await self.quiz()
        for extra, message, dropped in (
            (0, "够了，不练了", False),
            (2, "够了吗？", False),
            (2, "选 A，够了", False),
            (2, "够了，不练了", True),
        ):
            self.change(extra_questions=extra)
            question_id = self.progress.pending_question.question_id
            payload = await _Adapter()._skip_card_question(
                _Execution(), path_id=PATH, skip={}, message=message
            )
            self.assertEqual(self.progress.pending_question is None, dropped, message)
            self.assertEqual((payload or {}).get("question_id"), question_id if dropped else None)
        self.assertEqual(self.progress.quiz_attempts, [])

    async def test_not_knowing_closes_the_card_of_the_opening_diagnosis_only(self):
        self.build(MEMORY)
        await self.quiz()
        for state, message, dropped in (
            ("done", "不知道", False),
            ("running", "为什么？", False),
            ("running", "不知道", True),
        ):
            self.change(diagnostic_state=state)
            payload = await _Adapter()._skip_card_question(
                _Execution(), path_id=PATH, skip={}, message=message
            )
            self.assertEqual(bool(payload), dropped, message)
        self.assertEqual((self.progress.diagnostic_asked, self.progress.quiz_attempts), (["k0"], []))

    async def test_the_tutor_cannot_skip_on_its_own(self):
        self.build(MEMORY)
        await self.quiz()
        result = await T.MasterySkipQuestionTool().execute(
            _mastery_path_id=PATH, _mastery_card_skip={}
        )
        self.assertFalse(result.success)
        self.assertIsNotNone(self.progress.pending_question)

    async def test_a_review_answer_does_not_pass_the_chapter_test(self):
        self.build(MEMORY)
        self.change(mastery_levels={"k0": 1.0})
        question = await self.quiz(mode="review")
        payload = await _Adapter()._grade_submitted_card_answer(
            _Execution(),
            path_id=PATH,
            answer={"question_id": question.question_id, "text": question.expected_answer},
            session_mode="review",
        )
        self.assertTrue(payload["is_correct"])
        self.assertFalse(self.progress.chapter_test_passed)

    async def test_a_new_key_takes_the_mistake_back_without_credit(self):
        self.build(MEMORY, MEMORY)
        for _ in range(2):
            await self.answer()
        question = await self.quiz()
        picked = self.pick(False)
        await self.grade(picked)
        result = await T.MasteryRepairQuestionTool().execute(
            _mastery_path_id=PATH,
            action="correct",
            expected_answer=picked,
            question_id=question.question_id,
            reason="the key was wrong",
        )
        self.assertTrue(result.success, result.content)
        self.assertEqual(self.progress.mastery_levels["k0"], 0.8)
        self.assertEqual(build_state(self.progress).state_id, "study_quiz")

    async def test_a_question_from_long_ago_counts_again(self):
        self.build(MEMORY)
        question = "关于细胞膜流动性，哪一项说法是正确的？"
        await self.answer(question=question)

        def age(tx):
            tx.progress.quiz_attempts[0].timestamp = time.time() - 24 * 3600
            tx.touch()

        self.service.store.mutate(PATH, age)
        self.assertTrue((await self.answer(question=question))["counted"])


class Wording(unittest.TestCase):
    def test_short_answers_that_mean_something_else_are_wrong(self):
        for user, expected in (
            ("DNA聚合酶不需要引物", "DNA聚合酶需要引物"),
            ("38个ATP分子每葡萄糖", "36个ATP分子每葡萄糖"),
            ("激活蛋白激酶A的信号通路过程", "抑制蛋白激酶A的信号通路过程"),
            ("is not reversible", "is reversible"),
        ):
            self.assertFalse(grade_answer(user, expected, "short"), user)
        self.assertTrue(grade_answer("线粒体基质中", "线粒体基质", "short"))
        self.assertTrue(grade_answer("mitochondrial matrx", "mitochondrial matrix", "short"))

    def test_a_denied_keyword_is_not_an_open_answer(self):
        self.assertTrue(grade_answer("它需要引物和模板", "需要引物；模板", "open"))
        self.assertFalse(grade_answer("它不需要引物", "需要引物", "open"))

    def test_messages_are_told_apart(self):
        self.assertTrue(is_explanation(EXPLANATION))
        self.assertTrue(is_explanation("是因为胆固醇限制了磷脂的运动吗？"))
        self.assertTrue(is_explanation("cholesterol limits how lipids move"))
        self.assertTrue(is_explanation("渗透压可以解释为什么细胞会吸水"))
        for message in (
            "", "懂了", "我已经完全理解了，继续吧", "酶是什么？", "I got it, next please",
            "我看懂了，继续下一步。", "请出一道同考点的变式题，只练习，不计分。", "再讲讲机会成本和沉没成本的区别",
        ):
            self.assertFalse(is_explanation(message), message)
        self.assertTrue(gives_up("不会"))
        self.assertFalse(gives_up("继续"))
        for message in ("给点提示", "这题选哪个？", "I need a hint"):
            self.assertTrue(asks_for_help(message), message)
        for message in ("C", "我选C", "答案是C", "answer is C"):
            self.assertFalse(asks_for_help(message), message)
        self.assertTrue(said_by_learner("线粒体基质", "应该是线粒体基质吧"))
        self.assertFalse(said_by_learner("需要引物", "不需要引物"))
        options = {o["label"]: o["body"] for o in OPTIONS}
        for message in ("C", "我选C", "答案：C", "应该是 c 吧", "磷脂无法侧向扩散"):
            self.assertTrue(is_typed_choice(message, options), message)
        for message in ("C为什么错", "不选C", "我不会选C", "应该别选 C", "I wouldn't pick C", "A和C", "讲讲C"):
            self.assertFalse(is_typed_choice(message, options), message)

    def test_a_letter_that_begins_a_question_is_no_answer(self):
        options = {o["label"]: o["body"] for o in OPTIONS}
        for message in (
            "C. 磷脂无法侧向扩散", "C、因为磷脂不会动", "C：它不是蛋白质", "C 磷脂无法侧向扩散", "(C)",
            "我选C，对吗？", "选C对吗", "C，对吧？", "I pick C, right?", "选C，再讲讲", "之前没学过，选C",
        ):
            self.assertTrue(is_typed_choice(message, options), message)
            self.assertFalse(asks_about_options(message, options), message)
        for message in (
            "D-氨基酸是什么", "D-氨基酸", "C. 是什么意思", "C：讲一下", "B、C 有什么区别", "C、不对",
            "是C吗", "答案是C吗", "应该选C吗", "C对吗", "如果选C会怎样", "上一题选C", "C?", "C or D?",
            "磷脂无法侧向扩散对吗", "是膜蛋白完全固定不动吗？",
        ):
            self.assertFalse(is_typed_choice(message, options), message)
            self.assertTrue(asks_about_options(message, options), message)
        for message in ("I pick a harder question", "give me a break", "今天天气怎么样？", "是吗", "继续"):
            self.assertFalse(is_typed_choice(message, options), message)
            self.assertFalse(asks_about_options(message, options), message)
        started = time.perf_counter()
        for message in ("对吗" * 3000, "，" * 6000 + "x", "选C" * 2000, "是" * 6000 + "吗", " " * 6000 + "x"):
            asks_about_options(message, options)
        self.assertLess(time.perf_counter() - started, 5)

    def test_a_choice_inside_a_sentence_is_read_and_a_ruled_out_one_is_not(self):
        from deeptutor.learning.pending import is_readable_choice_answer, resolve_choice_submission

        options = {"A": "细胞核", "B": "核糖体", "C": "高尔基体"}
        for message in (
            "B，因为它合成蛋白质", "B because that is how protein is made", "没学过，选B吧",
            "我不确定，选B", "排除A，选B", "选B，不选C", "not sure but I pick B", "I'd go with B",
        ):
            with self.subTest(picks=message):
                self.assertTrue(is_readable_choice_answer(message, options))
                self.assertEqual(resolve_choice_submission(message, options), "B")
        for message in (
            "不选B", "我不选 B", "肯定不是选B", "应该不是B", "B 是错的", "排除B", "not B",
            "I don't pick B", "I wouldn't pick B", "选A还是选B", "B，因为它合成蛋白质吗？", "A和B",
        ):
            with self.subTest(picks_nothing=message):
                self.assertFalse(is_readable_choice_answer(message, options))


if __name__ == "__main__":
    unittest.main()
