"""A written answer is judged by its meaning, and never called wrong for its words.

Contract for ADR 0058. The tutor registers a whole sentence as the reference
answer, the learner says the same in their own words. Every case drives the
tools a study turn uses on a real store; only the model's reply is scripted.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
from deeptutor.learning.control_plane import build_state  # noqa: E402
from deeptutor.learning.models import PendingQuestion  # noqa: E402
from deeptutor.learning.written_answer import judge_written_answer  # noqa: E402

QUESTION = "半透膜隔开清水和浓糖水，水分子会怎样移动？为什么要说“净移动”？"
REFERENCE = (
    "水分子可以双向穿过半透膜，但从清水侧到浓糖水侧的多于反向的，所以净移动方向是由清水侧到"
    "浓糖水侧；称为净移动，是因为另一方向也仍有水分子通过。"
)
OWN_WORDS = "两边的水都在动，都有水穿过去，只是清水那边过来的更多，两边一抵消，水总的是往糖水那边走。"


def reply(verdict, note="你说清了两边都在动，只是一边更多。"):
    return AsyncMock(return_value=json.dumps({"note": note, "verdict": verdict}, ensure_ascii=False))


def written(kind="open", **fields):
    return PendingQuestion(
        question_id="q", knowledge_point_id="k0", prompt=QUESTION, question_type=kind,
        expected_answer=REFERENCE, **fields,
    )


class Judge(unittest.IsolatedAsyncioTestCase):
    async def test_the_model_gets_both_texts_and_little_to_think_about(self):
        model = reply("correct")
        with patch("deeptutor.services.llm.complete", model):
            ruling = await judge_written_answer(written(explanation="膜两侧都有碰撞。"), OWN_WORDS)
        self.assertEqual((ruling.result, ruling.note), ("correct", "你说清了两边都在动，只是一边更多。"))
        sent = model.await_args.kwargs
        for text in (QUESTION, REFERENCE, "膜两侧都有碰撞。", OWN_WORDS):
            self.assertIn(text, sent["prompt"])
        self.assertIn("只看意思", sent["system_prompt"])
        self.assertEqual(sent["reasoning_effort"], "low")

    async def test_an_english_question_is_judged_in_english(self):
        model = reply("partial", "Right direction, but say why.")
        question = written().model_copy(update={"prompt": "Which way does water move?"})
        with patch("deeptutor.services.llm.complete", model):
            await judge_written_answer(question, "to the sugar side")
        self.assertIn("Judge the meaning", model.await_args.kwargs["system_prompt"])

    async def test_a_matching_phrase_needs_no_model(self):
        model = reply("incorrect")
        question = written("short").model_copy(update={"expected_answer": "线粒体基质"})
        with patch("deeptutor.services.llm.complete", model):
            self.assertEqual((await judge_written_answer(question, "线粒体基质中")).result, "correct")
        model.assert_not_awaited()

    async def test_matching_words_do_not_settle_a_sentence(self):
        question = written().model_copy(update={"expected_answer": "从清水侧，到糖水侧"})
        answer = "从清水侧出来的少，所以是从糖水侧到清水侧"
        with patch("deeptutor.services.llm.complete", reply("incorrect")):
            self.assertEqual((await judge_written_answer(question, answer)).result, "incorrect")

    async def test_no_usable_reply_is_no_verdict(self):
        for model in (
            AsyncMock(side_effect=RuntimeError("offline")),
            AsyncMock(return_value=""),
            AsyncMock(return_value="我觉得挺好的"),
            AsyncMock(return_value='{"note": "好", "verdict": "maybe"}'),
        ):
            with self.subTest(model=model), patch("deeptutor.services.llm.complete", model):
                self.assertIsNone(await judge_written_answer(written(), OWN_WORDS))

    async def test_a_faulty_question_leaves_the_answer_without_a_verdict(self):
        with patch("deeptutor.services.llm.complete", reply("unsure", "题目没有说明温度。")):
            ruling = await judge_written_answer(written(), OWN_WORDS)
        self.assertEqual((ruling.result, ruling.note), ("ungraded", "题目没有说明温度。"))


class WrittenCard(MasteryCase):
    """The question that closes a chapter, right after the concept was mastered."""

    async def master_and_ask(self, *points):
        self.build(*(points or (CONCEPT,)))
        await self.explain_card()
        self.assertTrue((await self.assess(True)).success)
        self.assertTrue(self.mastered())
        self.assertEqual(build_state(self.progress).state_id, "chapter_test")
        result = await T.MasteryQuizTool().execute(
            _mastery_path_id=PATH, _mastery_session_mode="study", _session_id="session",
            knowledge_point_id="k0", question=QUESTION, question_type="open",
            expected_answer=REFERENCE, explanation="两个方向都有水分子通过。",
        )
        self.assertTrue(result.success, result.content)
        return self.progress.pending_question.question_id

    async def submit(self, question_id, model, answer=OWN_WORDS):
        """Send the card the way the page does: graded before the tutor starts."""
        with patch("deeptutor.services.llm.complete", model):
            return await _Adapter()._grade_submitted_card_answer(
                _Execution(), path_id=PATH, answer={"question_id": question_id, "text": answer}
            )

    def seed(self, payload):
        context = SimpleNamespace(metadata={"mastery_card_grade": payload, "mastery_policy": self.policy()})
        return MasteryLoopCapability()._grade_seed(context)

    async def test_a_right_answer_in_other_words_closes_the_chapter(self):
        payload = await self.submit(await self.master_and_ask(), reply("correct"))
        self.assertTrue(payload["is_correct"])
        self.assertEqual(payload["result"]["result"], "correct")
        self.assertEqual(payload["result"]["note"], "你说清了两边都在动，只是一边更多。")
        self.assertEqual(payload["result"]["correct_label"], REFERENCE)
        self.assertTrue(self.mastered())
        self.assertTrue(self.progress.chapter_test_passed)
        self.assertIn("already graded it: correct", self.seed(payload))

    async def test_a_wrong_answer_says_what_is_wrong(self):
        note = "方向说反了：总的来说水是进到糖水里的。"
        payload = await self.submit(
            await self.master_and_ask(), reply("incorrect", note), "水总的是从糖水往清水走。"
        )
        self.assertFalse(payload["is_correct"])
        self.assertEqual(payload["result"]["note"], note)
        self.assertFalse(self.mastered())
        self.assertEqual(build_state(self.progress).state_id, "wrong_reteach")
        self.assertIn(note, self.seed(payload))

    async def test_a_partly_right_answer_is_called_that(self):
        payload = await self.submit(
            await self.master_and_ask(), reply("partial", "方向对了，但没有说为什么叫净移动。"), "往糖水那边走"
        )
        self.assertFalse(payload["is_correct"])
        self.assertEqual(payload["result"]["result"], "partial")
        self.assertEqual(self.progress.learning_evidence[-1].result, "partial")
        self.assertIn("partly right", self.seed(payload))

    async def test_an_unreachable_judge_decides_nothing(self):
        question_id = await self.master_and_ask()
        attempts = len(self.progress.quiz_attempts)
        failing = AsyncMock(side_effect=RuntimeError("offline"))
        self.assertIsNone(await self.submit(question_id, failing))
        self.assertTrue(self.mastered())
        self.assertEqual(self.progress.pending_question.question_id, question_id)

        # The tutor asks again in its own turn. Now there is a judgement …
        with patch("deeptutor.services.llm.complete", reply("correct")):
            result = await self.grade(
                OWN_WORDS, question_id=question_id, _mastery_loop_state={},
                _mastery_learner_message=OWN_WORDS,
            )
        self.assertTrue(json.loads(result.content)["is_correct"])
        self.assertEqual(len(self.progress.quiz_attempts), attempts + 1)

    async def test_an_answer_that_nobody_can_judge_is_no_mistake(self):
        question_id = await self.master_and_ask()
        attempts = len(self.progress.quiz_attempts)
        with patch("deeptutor.services.llm.complete", AsyncMock(return_value="")):
            result = await self.grade(
                OWN_WORDS, question_id=question_id, _mastery_loop_state={},
                _mastery_learner_message=OWN_WORDS,
            )
        payload = json.loads(result.content)
        self.assertEqual(payload["result"]["result"], "ungraded")
        self.assertIn("no verdict", payload["instruction"])
        self.assertIn("no verdict", self.seed(payload))
        self.assertTrue(self.mastered())
        self.assertEqual(len(self.progress.quiz_attempts), attempts)
        self.assertEqual(self.progress.error_records, [])
        self.assertEqual(build_state(self.progress).state_id, "chapter_test")

    async def test_a_graded_answer_is_not_judged_twice(self):
        question_id = await self.master_and_ask()
        await self.submit(question_id, reply("correct"))
        again = reply("incorrect")
        payload = await self.submit(question_id, again)
        again.assert_not_awaited()
        self.assertTrue(payload["is_correct"])
        self.assertTrue(payload["replayed"])

    async def test_a_corrected_key_is_judged_by_meaning_too(self):
        question_id = await self.master_and_ask()
        await self.submit(question_id, reply("incorrect"))
        self.assertFalse(self.mastered())
        repair = dict(
            _mastery_path_id=PATH, action="correct", question_id=question_id,
            expected_answer="净移动是两个方向抵消后剩下的那部分", reason="参考答案写错了",
        )
        with patch("deeptutor.services.llm.complete", AsyncMock(return_value="")):
            result = await T.MasteryRepairQuestionTool().execute(**repair)
        self.assertFalse(result.success)
        self.assertFalse(self.progress.quiz_attempts[-1].is_correct)
        model = reply("correct")
        with patch("deeptutor.services.llm.complete", model):
            result = await T.MasteryRepairQuestionTool().execute(**repair)
        self.assertTrue(result.success, result.content)
        self.assertIn("两个方向抵消后", model.await_args.kwargs["prompt"])
        self.assertTrue(self.progress.quiz_attempts[-1].is_correct)
        self.assertEqual(self.progress.quiz_attempts[-1].independent, False)

    async def test_a_picked_option_never_asks_the_model(self):
        self.build(MEMORY, MEMORY)
        model = reply("incorrect")
        with patch("deeptutor.services.llm.complete", model):
            self.assertTrue((await self.answer(True))["is_correct"])
        model.assert_not_awaited()


class CardOfAnExplanation(MasteryCase):
    async def test_a_drill_is_offered_only_for_a_point_to_put_right(self):
        for passed, second, offered in ((True, "correct", False), (False, "partial", True)):
            with self.subTest(second=second):
                self.build(CONCEPT, MEMORY)
                self.change(qualitative_mastery={}, learning_evidence=[], control_state="")
                await self.explain_card()
                points = f"高温 | correct | 限制运动\n低温 | {second} | 防止堆积"
                result = await self.assess(passed, points=points, feedback="两种温度都说到了。")
                self.assertTrue(result.success, result.content)
                actions = result.metadata["mastery_explain"]["feedback"]["nextActions"]
                self.assertEqual("micro_drill" in actions, offered)
                self.assertEqual(actions[-2:], ["variant", "continue"])


class DrillOfAnUnknownPoint(MasteryCase):
    async def test_the_next_waiting_point_is_posed(self):
        self.build(CONCEPT, MEMORY)
        row = {"expected_answer": "", "options": [], "question": "", "knowledge_point_id": "k0", "posed": False}
        self.change(
            control_state="micro_drill",
            micro_drill_queue=[
                {**row, "point_id": "k0:0", "point": "双向", "covered": True},
                {**row, "point_id": "k0:1", "point": "净移动", "covered": False},
            ],
        )
        for point_id in ("k0_净移动", "k0:0"):
            result = await T.MasteryMicroDrillTool().execute(
                _mastery_path_id=PATH, knowledge_point_id="k0", point_id=point_id,
                question="清水和浓糖水之间，水总的往哪边走？",
                options="A. 往清水\nB. 往糖水\nC. 不动\nD. 只朝一个方向穿膜",
                expected_answer="B",
            )
            self.assertTrue(result.success, result.content)
            self.assertEqual(result.metadata["mastery_explain"]["point_id"], "k0:1")


if __name__ == "__main__":
    unittest.main()
