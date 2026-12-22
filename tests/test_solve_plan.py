"""A plan and its steps are read however the model wrote them (ADR 0039)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.capabilities.solve.session import get_session  # noqa: E402
from deeptutor.capabilities.solve.tools import (  # noqa: E402
    SolveFinishStepTool,
    SolvePlanTool,
    SolveReplanTool,
)


class SolvePlan(unittest.TestCase):
    def setUp(self):
        self.session = get_session(self.id())

    def call(self, tool, **arguments):
        return asyncio.run(tool().execute(_solve_session_id=self.id(), **arguments))

    def goals(self):
        return [step.goal for step in self.session.steps]

    def test_the_steps_are_read_in_every_form_models_use(self):
        wanted = ["求导", "令导数为零"]
        for steps in (
            [{"goal": "求导"}, {"goal": "令导数为零"}],
            ["求导", "令导数为零"],
            ["1. 求导", "2. 令导数为零"],
            ["步骤一：求导", "第二步：令导数为零"],
            [{"title": "求导"}, {"description": "令导数为零"}],
            [{"id": 1, "step": "求导"}, {"id": 2, "step": "令导数为零"}],
            json.dumps([{"goal": "求导"}, {"goal": "令导数为零"}], ensure_ascii=False),
            {"steps": [{"goal": "求导"}, {"goal": "令导数为零"}]},
            "1. 求导\n2. 令导数为零\n",
        ):
            with self.subTest(steps=steps):
                self.assertTrue(self.call(SolvePlanTool, analysis="", steps=steps).success)
                self.assertEqual(self.goals(), wanted)
        for steps in (None, "", [], [{}], [{"id": 3}]):
            self.assertFalse(self.call(SolvePlanTool, steps=steps).success, steps)
        self.assertEqual(self.goals(), wanted, "a refused plan replaces nothing")

    def test_a_goal_that_starts_with_a_number_keeps_it(self):
        goals = ["2 mol 气体的体积", "3x + 1 = 0 的根", "一元二次方程求根", "1.5 mol 的质量"]
        self.call(SolvePlanTool, steps=goals)
        self.assertEqual(self.goals(), goals)

    def test_a_long_plan_loses_no_step(self):
        self.call(SolvePlanTool, steps=[f"第{n}问的解" for n in range(1, 16)])
        self.assertEqual(len(self.session.steps), 12)
        for n in range(1, 16):
            self.assertIn(f"第{n}问的解", "; ".join(self.goals()))

    def test_a_step_is_closed_by_whatever_names_it(self):
        for name in ("S1", "s1", "1", "Step 1", "步骤1", ""):
            with self.subTest(name=name):
                self.call(SolvePlanTool, steps=["求导", "令导数为零"])
                result = self.call(SolveFinishStepTool, step_id=name, summary="2x")
                self.assertTrue(result.success, result.content)
                self.assertEqual(json.loads(result.content)["completed"], "S1")
                self.assertEqual(json.loads(result.content)["next"]["id"], "S2")
        self.assertFalse(self.call(SolveFinishStepTool, step_id="S9", summary="").success)

    def test_what_is_left_survives_when_the_messages_of_a_step_are_folded(self):
        self.call(SolvePlanTool, steps=["求导", "令导数为零", "代回"])
        for done, left in (("S1", ("令导数为零", "代回")), ("S2", ("代回",)), ("S3", ())):
            result = self.call(SolveFinishStepTool, step_id=done, summary="好")
            summary = result.metadata["_context_checkpoint"]["summary"]
            for goal in left:
                self.assertIn(goal, summary.split("Still to do")[1])
        self.assertIn("All steps are done", summary)

    def test_only_the_steps_themselves_are_required(self):
        for tool, required in (
            (SolvePlanTool, ["steps"]),
            (SolveFinishStepTool, []),
            (SolveReplanTool, ["steps"]),
        ):
            parameters = tool().get_definition().parameters
            self.assertEqual([p.name for p in parameters if p.required], required)

    def test_a_new_plan_is_limited_and_the_old_one_stays(self):
        self.session.max_replans = 1
        self.call(SolvePlanTool, steps=["求导"])
        self.assertTrue(self.call(SolveReplanTool, reason="错", steps='["配方"]').success)
        self.assertFalse(self.call(SolveReplanTool, reason="又错", steps=["画图"]).success)
        self.assertEqual(self.goals(), ["配方"])


if __name__ == "__main__":
    unittest.main()
