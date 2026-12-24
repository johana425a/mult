"""What the read-aloud button says must be what is written in the answer."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'upstream' / 'DeepTutor'))

from deeptutor.services.voice.base import strip_markdown_for_speech  # noqa: E402


def spoken(text: str) -> str:
    return ' '.join(strip_markdown_for_speech(text).split())


class ReadAloudText(unittest.TestCase):
    def test_a_comparison_keeps_the_words_between_the_two_signs(self) -> None:
        for text in (
            '当 pH<pKa 时以质子化形式为主，pH>pKa 时以去质子化形式为主。',
            '若 a<b 且 c>d，结论成立。',
            '温度<37 ℃ 时慢，>42 ℃ 时失活。',
        ):
            with self.subTest(text=text):
                self.assertEqual(spoken(text), text)

    def test_a_comparison_in_a_formula_keeps_both_formulas(self) -> None:
        said = spoken('若 $V<V_{max}$，则 $[S]>K_m$。')
        self.assertIn('V<V sub max', said)
        self.assertIn('[S]>K sub m', said)

    def test_tags_and_comments_are_not_read(self) -> None:
        self.assertEqual(spoken('H<sub>2</sub>O 和 CO<sub>2</sub>'), 'H2O 和 CO2')
        self.assertEqual(
            spoken('<details open><summary>答案</summary>选 B</details><!-- 提示 -->'), '答案选 B'
        )
        self.assertEqual(spoken('<a href="https://example.com/?a=1&b=2">教材</a>'), '教材')

    def test_a_line_break_tag_separates_the_two_lines(self) -> None:
        self.assertEqual(spoken('第一步<br/>第二步<br>第三步'), '第一步 第二步 第三步')

    def test_a_price_does_not_turn_the_rest_of_the_line_into_a_formula(self) -> None:
        self.assertEqual(
            spoken('The book costs $20, so open my_notes_file and read **chapter two**.'),
            'The book costs 20, so open my_notes_file and read chapter two.',
        )
        self.assertEqual(spoken('价格是$5，请打开 my_notes_file'), '价格是5，请打开 my_notes_file')
        self.assertEqual(spoken('It costs 5 and $x_i$'), 'It costs 5 and x sub i')

    def test_spaces_in_a_formula_are_not_read_as_punctuation(self) -> None:
        for formula, said in (
            (r'$\int_0^1 f(x)\,dx$', 'integral from 0 to 1 f(x) dx'),
            (r'$P(A)\;=\;0.5$', 'P(A) = 0.5'),
            (r'$x\:\text{if}\:y$', 'x if y'),
            (r'$1\,000\,000$', '1,000,000'),
        ):
            with self.subTest(formula=formula):
                self.assertEqual(spoken(formula), said)


if __name__ == '__main__':
    unittest.main()
