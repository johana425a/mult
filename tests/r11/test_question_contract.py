from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.learning.question_contract import (  # noqa: E402
    ContractIssue,
    ContractResult,
    infer_question_type,
    validate_question,
)
from deeptutor.capabilities.mastery.tools import _contract_reject_result  # noqa: E402
from deeptutor.capabilities.mastery.loop import _looks_like_plain_choice_quiz  # noqa: E402
from deeptutor.capabilities.mastery.tools import choice_shape_error  # noqa: E402
from deeptutor.capabilities.mastery.tools import review_card_contract_error  # noqa: E402
from deeptutor.capabilities.mastery.tools import split_rubric_points  # noqa: E402
from deeptutor.capabilities.mastery.tools import _card_already_result  # noqa: E402
from deeptutor.capabilities.mastery.tools import _restate_needs_context  # noqa: E402
from deeptutor.capabilities.mastery.tools import _next_kp_refusal  # noqa: E402
from deeptutor.capabilities.mastery import tools as mastery_tools  # noqa: E402


class QuestionContractTests(unittest.TestCase):
    def test_rejection_can_only_retry_once(self):
        import tempfile

        contract = ContractResult(
            ok=False,
            issues=[ContractIssue(code="unnamed-object", message="缺少对象")],
        )
        with tempfile.TemporaryDirectory() as root:
            state = {}
            kwargs = {
                "_workspace_root": root,
                "_mastery_loop_state": state,
            }
            first = _contract_reject_result(kwargs, contract, question_type="choice")
            second = _contract_reject_result(kwargs, contract, question_type="choice")
        self.assertIn("Rewrite it once", first.content)
        self.assertIn("rejected twice", second.content)
        self.assertTrue(kwargs["_mastery_loop_state"].get("quiz_blocked"))

    def test_micro_tool_refuses_unnamed_question(self):
        import asyncio
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        queue = [{"point_id": "p1", "point": "四类非共价相互作用", "covered": False}]
        progress = SimpleNamespace(
            modules=[],
            micro_drill_queue=queue,
            pending_question=None,
            control_state="",
            control_revision=0,
            review_queue=[],
        )
        with tempfile.TemporaryDirectory() as root:
            with patch.object(mastery_tools, "_new_service", lambda: SimpleNamespace()), \
                 patch.object(mastery_tools, "_load_path", lambda service, path_id: progress), \
                 patch.object(mastery_tools, "_resolve_path_id", lambda kwargs: "path_1"):
                result = asyncio.run(
                    mastery_tools.MasteryMicroDrillTool().execute(
                        knowledge_point_id="kp_1",
                        question="某分子上四个可解离基团的 pKa 为 2.2、4.25、9.7、10.53，净电荷为零的 pH 区间是？",
                        options=["A. 4.25-9.7", "B. 4.25-10.53", "C. 2.2-4.25", "D. 9.7-10.53"],
                        expected_answer="A",
                        _workspace_root=root,
                        _mastery_loop_state={},
                    )
                )
        self.assertFalse(result.success)
        self.assertIn("quality contract", result.content)
        self.assertIn("Rewrite it once", result.content)

    def test_plain_text_choice_quiz_is_detected_after_grading(self):
        text = (
            "单选题（每题只有一个最佳答案）\n"
            "关于 rRNA、mRNA、tRNA，下列叙述正确的是：\n"
            "A. 23S rRNA 具有肽基转移酶活性\n"
            "B. 该反应必须由核糖体蛋白协同\n"
            "C. 真核 mRNA 为多顺反子\n"
            "D. tRNA 的二级结构是倒 L 形\n"
            "请直接回复所选字母。"
        )
        self.assertTrue(_looks_like_plain_choice_quiz(text))

    def test_choice_shape_requires_options_and_matching_key(self):
        options = [
            {"label": "A", "body": "甲"},
            {"label": "B", "body": "乙"},
        ]
        self.assertIsNone(choice_shape_error(options, "B"))
        self.assertIsNotNone(choice_shape_error(options, "C"))
        self.assertIsNotNone(choice_shape_error(options[:1], "A"))
        self.assertIsNotNone(choice_shape_error([], "A"))

    def test_lowercase_choice_key_grades_correctly(self):
        from deeptutor.learning.grading import grade_answer

        self.assertTrue(grade_answer("b", "B", "choice"))
        self.assertTrue(grade_answer(" B ", "b", "choice"))
        self.assertFalse(grade_answer("A", "B", "choice"))

    def test_review_quiz_requires_choice_and_real_key(self):
        self.assertIsNotNone(
            review_card_contract_error("short", "（沿用原题的标准答案）", "review")
        )
        self.assertIsNotNone(review_card_contract_error("short", "A", "review"))
        self.assertIsNone(review_card_contract_error("choice", "A", "review"))
        self.assertIsNone(review_card_contract_error("short", "x", "study"))
        for marker in ("沿用原题", "原题答案", "同上", "见原题", "原题的标准答案"):
            self.assertIsNotNone(
                review_card_contract_error("choice", marker, "review"), marker
            )
        self.assertIsNotNone(
            review_card_contract_error("choice", "B. tRNA 三叶草", "review")
        )
        self.assertIsNone(review_card_contract_error("choice", "b", "review"))

    def test_rubric_points_split_covered_and_missing(self):
        covered, missing = split_rubric_points(
            "定义 | correct |\n"
            "0.34 nm | wrong | 记成 0.34 µm\n"
            "每圈 10 对 | partial | 写成 10.5"
        )
        self.assertEqual(covered, ["定义"])
        self.assertEqual(len(missing), 2)
        self.assertIn("0.34 nm", missing[0])
        self.assertIn("10.5", missing[1])

    def test_bulleted_choice_quiz_is_detected(self):
        text = (
            "题目：关于 rRNA、mRNA、tRNA，下列叙述正确的是（ ）\n"
            "• A. tRNA 二级结构呈三叶草形\n"
            "• B. mRNA 5' 端有帽子\n"
            "• C. rRNA 含量最少\n"
            "• D. mRNA 带有反密码子"
        )
        self.assertTrue(_looks_like_plain_choice_quiz(text))

    def test_restate_prompt_must_be_self_contained(self):
        self.assertTrue(
            _restate_needs_context("请结合上面讲的框架，用自己的话复述三种机制。")
        )
        self.assertFalse(
            _restate_needs_context(
                "诱导调节的对象是酶的合成量：诱导物解除阻遏，使酶量增加；"
                "阻遏则使酶量减少。请复述诱导与阻遏的区别。"
            )
        )

    def test_second_card_is_idempotent(self):
        result = _card_already_result({"_mastery_card_already": True})
        self.assertIsNotNone(result)
        self.assertTrue(result.success)
        self.assertIn("already open", result.content)
        self.assertIn("no second card", result.content)

    def test_phage_titre_question_names_an_entity(self):
        result = validate_question(
            prompt="下列关于噬菌体效价与噬菌斑的叙述，正确的是",
            question_type="choice",
            options=[
                {"label": "A", "body": "噬菌斑可用于计数噬菌体"},
                {"label": "B", "body": "效价单位是 CFU/mL"},
            ],
            expected="A",
        )
        self.assertTrue(result.ok, result.issues)

    def test_non_next_kp_is_refused(self):
        refused = _next_kp_refusal(
            {
                "_mastery_next_kp_id": "kp_next",
                "knowledge_point_id": "kp_other",
            },
            "mastery_quiz",
        )
        self.assertIsNotNone(refused)
        self.assertFalse(refused.success)
        self.assertIn("kp_next", refused.content)
        allowed = _next_kp_refusal(
            {
                "_mastery_next_kp_id": "kp_next",
                "knowledge_point_id": "kp_next",
            },
            "mastery_quiz",
        )
        self.assertIsNone(allowed)
        review_allowed = _next_kp_refusal(
            {
                "_mastery_next_kp_id": "kp_next",
                "knowledge_point_id": "kp_other",
                "_mastery_session_mode": "review",
            },
            "mastery_quiz",
        )
        self.assertIsNone(review_allowed)

    def test_infers_long_answer_types(self):
        self.assertEqual(infer_question_type("比较细菌与病毒的结构差异"), "comparison")
        self.assertEqual(infer_question_type("请设计一个对照实验验证该假设"), "experiment")
        self.assertEqual(infer_question_type("计算 2 mol 葡萄糖完全氧化产生的 ATP 数量"), "calculation")
        self.assertEqual(infer_question_type("酶的定义是什么"), "definition")
        self.assertEqual(infer_question_type("请论述该调控机制的生理意义"), "essay")
    def test_rejects_unnamed_molecule(self):
        result = validate_question(
            prompt="某分子上四个可解离基团的 pKa 依次为 2.2、4.25、9.7、10.53，净电荷为零的 pH 区间是哪一段？",
            question_type="choice",
            options=["A. 4.25-9.7", "B. 4.25-10.53", "C. 2.2-4.25", "D. 9.7-10.53"],
            expected="A",
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.issues[0].code, "unnamed-object")

    def test_accepts_self_contained_choice(self):
        result = validate_question(
            prompt="谷氨酸的 α-羧基、α-氨基和侧链羧基 pKa 分别为 2.19、9.67、4.25，其净电荷为零的 pH 区间是？",
            question_type="choice",
            options=[
                {"label": "A", "body": "2.19-4.25"},
                {"label": "B", "body": "4.25-9.67"},
                {"label": "C", "body": "9.67-12"},
                {"label": "D", "body": "1-2.19"},
            ],
            expected="A",
        )
        self.assertTrue(result.ok, result.issues)

    def test_rejects_duplicate_and_vague_options(self):
        result = validate_question(
            prompt="关于酶促反应，下列说法正确的是？",
            question_type="choice",
            options=["A. 酶降低活化能", "B. 酶降低活化能", "C. 以上都对", "D. 酶不参与反应"],
            expected="E",
        )
        codes = {issue.code for issue in result.issues}
        self.assertIn("choice-duplicate", codes)
        self.assertIn("choice-vague", codes)
        self.assertIn("choice-expected-missing", codes)

    def test_rejects_unsupported_type(self):
        result = validate_question(prompt="请说明细胞膜的结构。", question_type="fill_blank")
        self.assertFalse(result.ok)
        self.assertFalse(result.covered)
        self.assertEqual(result.issues[0].code, "unsupported-type")

    def test_calculation_requires_conditions_and_ask(self):
        result = validate_question(
            prompt="请计算该反应的产物量。",
            question_type="calculation",
        )
        codes = {issue.code for issue in result.issues}
        self.assertIn("calculation-values", codes)

    def test_comparison_names_both_sides(self):
        result = validate_question(
            prompt="比较细菌与病毒的结构差异。",
            question_type="comparison",
        )
        self.assertTrue(result.ok, result.issues)

    def test_essay_requires_answerable_length(self):
        result = validate_question(prompt="请论述。", question_type="essay")
        codes = {issue.code for issue in result.issues}
        self.assertIn("essay-short", codes)


if __name__ == "__main__":
    unittest.main()
