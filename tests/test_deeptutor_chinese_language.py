"""DeepTutor keeps its Chinese prompts and its Chinese input rules (ADR 0028).

The October public source edition translated these files to English, so a
learner who works in Chinese got English instructions behind the scenes and
answers such as "选B" could no longer be read. English is the default language;
it is not the only one. A `zh` file therefore stays Chinese, and code that
recognises what a learner types keeps recognising Chinese.
"""
from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEEPTUTOR = ROOT / "upstream" / "DeepTutor"
SOURCE = DEEPTUTOR / "deeptutor"
if str(DEEPTUTOR) not in sys.path:
    sys.path.insert(0, str(DEEPTUTOR))

CJK = re.compile(r"[\u4e00-\u9fff]")


def zh_prompt_files() -> list[Path]:
    return sorted(
        path
        for path in SOURCE.rglob("*")
        if path.suffix in {".yaml", ".md"}
        and "zh" in path.relative_to(SOURCE).parts
        and "node_modules" not in path.parts
    )


class ChinesePromptTests(unittest.TestCase):
    def test_every_zh_prompt_is_chinese(self):
        files = zh_prompt_files()
        self.assertGreater(len(files), 60)
        english = [
            str(path.relative_to(SOURCE))
            for path in files
            if not CJK.search(path.read_text("utf-8"))
        ]
        self.assertEqual(english, [], "these zh prompts have no Chinese text")

    def test_every_zh_prompt_has_the_keys_of_its_english_twin(self):
        import yaml

        def shape(value, prefix=""):
            if not isinstance(value, dict):
                return {prefix}
            return {key for k, v in value.items() for key in shape(v, f"{prefix}/{k}")}

        for path in zh_prompt_files():
            twin = Path(*("en" if part == "zh" else part for part in path.parts))
            if path.suffix != ".yaml" or not twin.is_file():
                continue
            with self.subTest(prompt=str(path.relative_to(SOURCE))):
                missing = shape(yaml.safe_load(twin.read_text("utf-8"))) - shape(
                    yaml.safe_load(path.read_text("utf-8"))
                )
                self.assertEqual(missing, set())


class ChineseInputTests(unittest.TestCase):
    def test_a_chinese_choice_answer_is_read(self):
        from deeptutor.learning.pending import is_readable_choice_answer, resolve_choice_submission

        options = {"A": "线粒体", "B": "核糖体", "C": "溶酶体"}
        for reply in ("选B", "我选 B", "答案是B", "B"):
            with self.subTest(reply=reply):
                self.assertEqual(resolve_choice_submission(reply, options), "B")
                self.assertTrue(is_readable_choice_answer(reply, options))
        self.assertFalse(is_readable_choice_answer("为什么 B 不对？", options))

    def test_a_chinese_quiz_request_reaches_the_quiz(self):
        from deeptutor.runtime.capability_routing import route_explicit_quiz_request

        for text in ("给我出一份糖酵解测验", "生成十道细胞膜的考试题"):
            with self.subTest(text=text):
                route = route_explicit_quiz_request(text, "chat", enabled=True)
                self.assertEqual(route.capability if route else None, "deep_question")
        self.assertIsNone(route_explicit_quiz_request("什么是测验效应？", "chat", enabled=True))

    def test_chinese_numerals_name_a_chapter(self):
        from deeptutor.learning.navigation import _position_in

        self.assertEqual(_position_in("第一课"), _position_in("第1课"))
        self.assertIsNotNone(_position_in("第一课"))

    def test_a_chinese_question_sheet_imports(self):
        from deeptutor.services.practice.importing import preview

        sheet = (
            "题型,题目,选项A,选项B,答案,解析\n"
            "单选题,糖酵解发生在哪里？,细胞质基质,线粒体基质,A,酶都在细胞质基质。\n"
            "判断题,糖酵解需要氧气。,,,错,无氧也能进行。\n"
        ).encode("utf-8")
        result = preview(sheet, "questions.csv")
        self.assertEqual(result["errors"], [])
        self.assertEqual(
            [(q["question_type"], q["correct_answer"]) for q in result["questions"]],
            [("single_choice", "A"), ("true_false", "F")],
        )

    def test_chapter_headings_are_read_in_both_languages(self):
        from deeptutor.textbook_struct.chapter_rebuild import CHAPTER_RE
        from deeptutor.textbook_struct.page_headers import normalize_header_chapter

        self.assertTrue(CHAPTER_RE.match("第三章 糖代谢"))
        self.assertTrue(CHAPTER_RE.match("Chapter 3 Glycolysis"))
        self.assertEqual(normalize_header_chapter("集合第1章"), "第1章 集合")
        self.assertEqual(normalize_header_chapter("Sets Chapter 1"), "Chapter 1 Sets")

    def test_a_chinese_title_label_is_removed(self):
        from deeptutor.services.session._turn_runtime_shared import _sanitize_session_title

        self.assertEqual(_sanitize_session_title("标题：糖酵解复习"), "糖酵解复习")

    @unittest.skipUnless(importlib.util.find_spec("llama_index"), "needs llama_index")
    def test_a_numbered_exercise_is_looked_up(self):
        from deeptutor.services.rag.pipelines.llamaindex.exercise_lookup import requested_exercises

        self.assertEqual(requested_exercises("讲一下第三章第12题")[0], [(3, 12)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
