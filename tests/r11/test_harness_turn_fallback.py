from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from integration.harness_turn import (
    _continuation_prompt,
    _empty_final_note,
    _empty_final_prompt,
    _is_compaction_summary,
    _mastery_grade_fallback,
    _needs_visible_finish,
    _unstreamed_suffix,
)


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

    def test_read_then_empty_assistant_needs_visible_finish(self):
        self.assertTrue(_needs_visible_finish({
            "tool_result_pending": True,
            "last_tool_name": "read",
            "assistant_after_tool": True,
            "last_assistant_empty": True,
        }))

    def test_read_without_assistant_message_needs_visible_finish(self):
        self.assertTrue(_needs_visible_finish({
            "tool_result_pending": True,
            "last_tool_name": "read",
            "assistant_after_tool": False,
        }))

    def test_read_then_text_is_complete(self):
        self.assertFalse(_needs_visible_finish({
            "tool_result_pending": True,
            "last_tool_name": "read",
            "assistant_after_tool": True,
            "last_assistant_empty": False,
        }))

    def test_terminal_quiz_is_not_retried(self):
        self.assertFalse(_needs_visible_finish({
            "tool_result_pending": True,
            "last_tool_name": "mastery_quiz",
            "assistant_after_tool": False,
        }))

    def test_continuation_prompt_is_localized(self):
        self.assertIn("直接", _continuation_prompt("zh"))
        self.assertIn("answer", _continuation_prompt("en").lower())

    def test_empty_final_prompt_and_note_are_localized(self):
        self.assertIn("可见回答", _empty_final_prompt("zh"))
        self.assertIn("visible answer", _empty_final_prompt("en").lower())
        self.assertIn("中断", _empty_final_note("zh"))
        self.assertIn("no visible answer", _empty_final_note("en").lower())

    def test_compaction_summary_is_filtered(self):
        summary = (
            "## Primary Request and Intent\n"
            "- Learner is preparing for a practice exam.\n\n"
            "## Key Technical Concepts\n- mastery quiz\n\n"
            "## Files and Code\n- textbook.md\n\n"
            "## Errors and Fixes\n- none\n\n"
            "## Pending Jobs\n- none\n\n"
            "## Current Work\n- review\n\n"
            "## Next Step\n- pose a question\n\n"
            "## Critical Context\n- profile"
        )
        self.assertTrue(_is_compaction_summary(summary))

    def test_normal_teaching_text_is_not_compaction(self):
        text = "这道题的关键在于竞争性抑制的动力学特征。"
        self.assertFalse(_is_compaction_summary(text))
        self.assertFalse(_is_compaction_summary("Primary Request and Intent 只是普通引用"))


if __name__ == "__main__":
    unittest.main()
