"""Which texts can be compared word by word (ADR 0060): a lesson is often given in
another language than its textbook, and then finding no common word means nothing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.learning.lesson_brief import answer_is_worded  # noqa: E402
from deeptutor.learning.text_languages import comparable  # noqa: E402

CHINESE = "米氏常数是反应速率达到最大反应速率一半时的底物浓度，它是酶的特征常数，与酶的浓度无关。"
TRADITIONAL = "米氏常數是反應速率達到最大反應速率一半時的受質濃度，它是酵素的特徵常數，與酵素濃度無關。"
JAPANESE = "ミカエリス定数は、反応速度が最大反応速度の半分になるときの基質濃度であり、酵素に固有の定数である。"
KOREAN = "미카엘리스 상수는 반응 속도가 최대 반응 속도의 절반이 될 때의 기질 농도이며 효소에 고유한 값이다."
ENGLISH = "The Michaelis constant is the substrate concentration at which the reaction reaches half of its maximal velocity, and it is characteristic of the enzyme."
FRENCH = "La constante de Michaelis est la concentration du substrat pour laquelle la vitesse est la moitié de la vitesse maximale ; elle dépend des enzymes et du milieu dans une cellule."
GERMAN = "Die Michaelis-Konstante ist die Konzentration, bei der die Reaktion mit der halben Geschwindigkeit abläuft, und sie ist nicht von der Menge des Enzyms abhängig."
RUSSIAN = "Константа Михаэлиса — это концентрация субстрата, при которой скорость реакции равна половине максимальной, и она не зависит от количества фермента, как и на графике."
UKRAINIAN = "Константа Міхаеліса — це концентрація субстрату, при якій швидкість реакції дорівнює половині максимальної, і вона не залежить від кількості ферменту, як і на графіку з точками."
TEXTS = {name: text for name, text in list(globals().items()) if name.isupper() and isinstance(text, str)}


class Languages(unittest.TestCase):
    def test_every_language_is_compared_with_itself_alone(self):
        for name, words in TEXTS.items():
            for other, text in TEXTS.items():
                # The two ways of writing Chinese are one language.
                same = {name, other} <= {"CHINESE", "TRADITIONAL"} or name == other
                self.assertEqual(comparable(words, text * 5), same, (name, other))

    def test_a_term_is_told_by_the_characters_that_only_one_country_writes(self):
        for term, chinese, japanese in (
            ("酶的催化机制", True, False),
            ("酵素反応速度論", False, True),
            ("ミカエリス・メンテン式", False, True),
            ("競合阻害", True, True),
            ("解糖系", True, True),
            ("K_m = 0.5", True, True),
            ("Km 值", True, True),
            ("", True, True),
        ):
            self.assertEqual((comparable(term, CHINESE), comparable(term, JAPANESE)), (chinese, japanese), term)

    def test_terms_of_another_language_do_not_change_that_of_a_text(self):
        notes = "米氏常数（ミカエリス定数）是反应速率达到最大反应速率一半时的底物浓度（基質濃度のこと）。" * 5
        self.assertTrue(comparable(CHINESE, notes))
        self.assertFalse(comparable(JAPANESE, notes))
        lesson = f"{CHINESE}这个常数叫 Michaelis constant，对应的图叫 Lineweaver plot，抑制剂叫 competitive inhibitor。"
        self.assertTrue(comparable(lesson, CHINESE))
        self.assertFalse(comparable(lesson, ENGLISH))

    def test_a_text_in_two_languages_is_compared_with_both(self):
        both = f"{ENGLISH}\n{CHINESE}\n" * 5
        for words, expected in ((CHINESE, True), (ENGLISH, True), (JAPANESE, False), (FRENCH, False)):
            self.assertEqual(comparable(words, both), expected, words)

    def test_a_few_words_with_the_same_letters_may_be_of_any_language(self):
        self.assertTrue(comparable("Michaelis constant", FRENCH))
        self.assertTrue(comparable("Константа", UKRAINIAN))

    def test_an_answer_is_only_looked_up_in_its_own_language(self):
        for answer, excerpts, expected in (
            ("与酶的浓度无关", CHINESE, True),
            ("与酶的浓度无关", JAPANESE, False),
            ("基質濃度である", JAPANESE, True),
            ("substrate concentration", ENGLISH, True),
            ("substrate concentration", CHINESE, False),
            ("28", CHINESE, False),
        ):
            self.assertEqual(answer_is_worded(answer, excerpts), expected, answer)


if __name__ == "__main__":
    unittest.main()
