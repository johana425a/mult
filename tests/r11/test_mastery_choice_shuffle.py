from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.capabilities.mastery.tools import (  # noqa: E402
    _remap_option_label_mentions,
    _shuffle_choice_options,
)


class ChoiceShuffleTests(unittest.TestCase):
    def test_expected_follows_the_body(self):
        options = [
            {"label": "A", "body": "alpha"},
            {"label": "B", "body": "beta"},
            {"label": "C", "body": "gamma"},
            {"label": "D", "body": "delta"},
        ]
        shuffled, expected = _shuffle_choice_options(options, "C", random.Random(1))
        self.assertEqual(next(o["body"] for o in shuffled if o["label"] == expected), "gamma")

    def test_text_labels_are_remapped(self):
        mapping = {"A": "C", "B": "A", "C": "D", "D": "B"}
        self.assertEqual(
            _remap_option_label_mentions("正确答案是 A，选项 C 错误", mapping),
            "正确答案是 C，选项 D 错误",
        )


if __name__ == "__main__":
    unittest.main()
