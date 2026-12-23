"""The correction card says "back in learning" only when a mastered point was taken back.

Contract for ADR 0081. Every wrong answer used to carry that sentence, also the
first answer to a point nobody had mastered.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mastery_evidence_rules import CONCEPT, MEMORY, PATH, MasteryCase  # noqa: E402

from deeptutor.capabilities.mastery import tools as T  # noqa: E402


class CorrectionCard(MasteryCase):
    async def wrong_answer(self, mode="study"):
        """Answer wrongly and return the feedback of the correction card that follows."""
        await self.quiz(mode=mode)
        self.assertTrue((await self.grade(self.pick(False))).success)
        result = await T.MasteryReteachTool().execute(
            _mastery_path_id=PATH,
            _mastery_session_mode=mode,
            knowledge_point_id="k0",
            remediation_text="胆固醇在高温下限制磷脂运动，在低温下防止磷脂紧密堆积。",
        )
        self.assertTrue(result.success, result.content)
        return result.metadata["mastery_explain"]["feedback"]

    async def test_a_point_never_mastered_does_not_go_back(self):
        self.build(MEMORY, MEMORY)
        self.assertIs((await self.wrong_answer())["backInLearning"], False)

    async def test_two_right_answers_are_not_yet_mastery(self):
        self.build(MEMORY, MEMORY)
        for _ in range(2):
            await self.answer()
        self.assertIs((await self.wrong_answer())["backInLearning"], False)

    async def test_a_mastered_point_goes_back(self):
        self.build(MEMORY)
        for _ in range(3):
            await self.answer()
        self.assertTrue(self.mastered())
        self.assertIs((await self.wrong_answer("review"))["backInLearning"], True)

    async def test_an_explanation_follows_the_same_rule(self):
        self.build(CONCEPT, MEMORY)

        async def explain(passed):
            # The drill after a wrong answer is not what is under test.
            self.change(control_state="", micro_drill_queue=[], focus_objective_id="k0")
            await self.explain_card()
            points = f"高温 | correct |\n低温 | {'correct' if passed else 'wrong'} | 防止堆积"
            result = await self.assess(passed, points=points, feedback="看低温那一半。")
            self.assertTrue(result.success, result.content)
            return result.metadata["mastery_explain"]["feedback"]["backInLearning"]

        self.assertIs(await explain(False), False)
        self.assertIs(await explain(True), False)
        self.assertTrue(self.mastered())
        await self.answer(right=False, mode="review")
        self.assertFalse(self.mastered())
        self.assertIs(await explain(False), True)


if __name__ == "__main__":
    unittest.main()
