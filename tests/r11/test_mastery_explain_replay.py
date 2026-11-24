from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.capabilities.mastery.tools import _replayed_explanation_result  # noqa: E402


class ExplainReplayTests(unittest.TestCase):
    def test_replays_the_posted_card_instead_of_failing(self):
        state = {
            "mastery_explain_payload": {
                "knowledge_point_id": "kp_1",
                "prompt": "Explain the gate",
                "kind": "explain",
            }
        }
        result = _replayed_explanation_result({"_mastery_loop_state": state})
        self.assertTrue(result.success)
        self.assertEqual(result.metadata["mastery_explain"]["prompt"], "Explain the gate")
        self.assertIn("already on screen", result.content)

    def test_still_rejects_a_second_card_without_a_payload(self):
        result = _replayed_explanation_result({"_mastery_loop_state": {}})
        self.assertFalse(result.success)
        self.assertNotIn("mastery_explain", result.metadata)


if __name__ == "__main__":
    unittest.main()
