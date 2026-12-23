import unittest

from deeptutor.learning.teaching_structure import (
    teaching_structure_missing,
    teaching_structure_note,
)


class TeachingStructureTests(unittest.TestCase):
    def test_complete_lesson_has_no_missing_sections(self):
        text = (
            "诱导酶的定义是指只有在诱导物存在时才合成的酶。"
            "机制上，诱导物解除阻遏蛋白对操纵基因的结合，因此转录开始。"
            "例如乳糖操纵子。"
            "易混点是诱导与阻遏的区别。"
            "答题时要先写定义，再写机制，最后写例子，卷面分点作答。"
        )
        self.assertEqual(teaching_structure_missing(text), [])

    def test_missing_sections_are_reported_in_order(self):
        missing = teaching_structure_missing("这是一个很短的定义。")
        self.assertEqual(
            missing, ["mechanism", "example", "confusion", "exam"]
        )
        note = teaching_structure_note(missing)
        self.assertIn("内容不完整", note)
        self.assertIn("机制", note)
        self.assertIn("例子", note)

    def test_the_usual_words_for_a_part_count(self):
        # A lesson with its own heading "例子：" was said to have no example.
        self.assertEqual(teaching_structure_missing(
            "蓝标签的意思是“看重量再分”，不是“去西边”。\n\n"
            "**例子：** 箱子重 5 kg，规则写的是“5 kg 或以下”，所以放西边。\n\n"
            "注意和红标签的不同。"), ["exam"])
        for text in ("**例：** 甲重 7 kg。", "举个最简单的情形：甲重 7 kg。", "打个比方，标签像路标。"):
            self.assertNotIn("example", teaching_structure_missing(text), text)

    def test_empty_text_is_missing_everything(self):
        self.assertEqual(
            teaching_structure_missing(""),
            ["definition", "mechanism", "example", "confusion", "exam"],
        )


if __name__ == "__main__":
    unittest.main()
