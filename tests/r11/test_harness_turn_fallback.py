from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from integration.harness_turn import _mastery_grade_fallback, _unstreamed_suffix


class MasteryGradeFallbackTests(unittest.TestCase):
    def payload(self, *, correct=True, mastered=True, next_name="细胞壁与细胞膜"):
        return {
            "is_correct": correct,
            "mastered": mastered,
            "result": {"is_correct": correct},
            "next": {"knowledge_point_name": next_name},
        }

    def test_correct_mastered_has_visible_text_and_next_step(self):
        text = _mastery_grade_fallback(self.payload(), "zh")
        self.assertIn("答对了", text)
        self.assertIn("细胞壁与细胞膜", text)

    def test_incorrect_has_visible_text(self):
        text = _mastery_grade_fallback(self.payload(correct=False, mastered=False), "zh")
        self.assertIn("还没答对", text)

    def test_english(self):
        text = _mastery_grade_fallback(self.payload(), "en")
        self.assertIn("Correct", text)
        self.assertIn("细胞壁与细胞膜", text)

    def test_missing_payload_is_unchanged(self):
        self.assertIsNone(_mastery_grade_fallback(None, "zh"))

    def test_payload_without_next_still_returns_text(self):
        text = _mastery_grade_fallback(self.payload(next_name=""), "zh")
        self.assertIn("继续", text)

    def test_unstreamed_suffix_returns_only_missing_tail(self):
        streamed = "第一段完整文字。\n\n第二段写到一半"
        final = streamed + "，这里是补上的结尾。"
        self.assertEqual(_unstreamed_suffix(final, streamed), "，这里是补上的结尾。")

    def test_unstreamed_suffix_empty_when_already_complete(self):
        text = "已经完整显示的文字。"
        self.assertEqual(_unstreamed_suffix(text, text), "")
        self.assertEqual(_unstreamed_suffix(text, ""), "")
        self.assertEqual(_unstreamed_suffix("", text), "")

    def test_unstreamed_suffix_does_not_guess_when_prefix_differs(self):
        self.assertEqual(_unstreamed_suffix("完全不同的最终文本", "旧文本"), "")


if __name__ == "__main__":
    unittest.main()
