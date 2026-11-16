from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.capabilities.mastery.tools import _normalize_lead_in  # noqa: E402


class LeadInValidationTests(unittest.TestCase):
    def test_valid_inline_text(self):
        self.assertEqual(_normalize_lead_in("这一问也对了，再练一个数值型老考点。"), ("这一问也对了，再练一个数值型老考点。", None))
        self.assertEqual(_normalize_lead_in(""), ("", None))

    def test_too_long_is_rejected(self):
        _, error = _normalize_lead_in("x" * 501)
        self.assertIn("500", error or "")

    def test_newlines_and_structure_are_rejected(self):
        for value in ("第一行\n第二行", "# 标题", "- 列表", "1. 列表", "```\ncode\n```"):
            _, error = _normalize_lead_in(value)
            self.assertTrue(error, value)


if __name__ == "__main__":
    unittest.main()
