from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.learning.models import (  # noqa: E402
    KnowledgePoint,
    LearningModule,
    LearningProgress,
)
from deeptutor.learning.module_summary import build_module_summary  # noqa: E402


def make_progress(mastered: bool, with_next: bool = True) -> LearningProgress:
    modules = [
        LearningModule(
            id="m1",
            name="模块一",
            order=0,
            knowledge_points=[
                KnowledgePoint(id="k1", name="点一", type="memory", module_id="m1")
            ],
        )
    ]
    if with_next:
        modules.append(
            LearningModule(
                id="m2",
                name="模块二",
                order=1,
                knowledge_points=[
                    KnowledgePoint(id="k2", name="点二", type="memory", module_id="m2")
                ],
            )
        )
    progress = LearningProgress(book_id="b", modules=modules)
    progress.current_module_id = "m1"
    progress.mastery_levels = {"k1": 1.0 if mastered else 0.3}
    return progress


class ModuleSummaryTests(unittest.TestCase):
    def test_complete_module_has_bridge(self):
        summary = build_module_summary(make_progress(True))
        self.assertTrue(summary["complete"])
        self.assertEqual(summary["bridge_text"], "你刚掌握的《模块一》，是下一模块《模块二》的前提。")
        self.assertEqual(summary["next_objectives"], ["点二"])

    def test_unmastered_blocks_summary(self):
        summary = build_module_summary(make_progress(False))
        self.assertFalse(summary["complete"])
        self.assertIn("unmastered-objectives", summary["blockers"])
        self.assertFalse(summary["checkpoint_passed"])
        self.assertEqual(summary["retained_risks"][0]["name"], "点一")

    def test_last_module_reports_route_complete(self):
        summary = build_module_summary(make_progress(True, with_next=False))
        self.assertTrue(summary["route_complete"])
        self.assertEqual(summary["next_module_id"], "")
        self.assertEqual(summary["bridge_text"], "")


if __name__ == "__main__":
    unittest.main()
