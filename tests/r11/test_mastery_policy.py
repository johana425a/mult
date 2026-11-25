import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from deeptutor.learning.control_plane import STATE_ACTIONS
from deeptutor.learning.mastery_policy import (
    BASE_TOOLS,
    MasteryTurnPolicy,
    resolve_mastery_policy,
    tools_for_actions,
)
from deeptutor.runtime.agentic.tool_dispatch import partition_mastery_calls
from test_control_plane import progress


class MasteryPolicyMatrixTests(unittest.TestCase):
    def test_every_state_has_a_tool_set(self):
        for state in STATE_ACTIONS:
            tools = tools_for_actions(STATE_ACTIONS[state])
            self.assertIn("mastery_status", tools, state)
            self.assertEqual(len(tools), len(set(tools)), state)
            for forbidden in ("exec", "grep", "read", "write", "glob"):
                self.assertNotIn(forbidden, tools, state)

    def test_state_action_to_tool_mapping(self):
        cases = {
            "diagnostic": "mastery_quiz",
            "review_due": "mastery_quiz",
            "study_explain": "mastery_explain",
            "study_quiz": "mastery_quiz",
            "variant_practice": "mastery_practice",
            "wrong_reteach": "mastery_reteach",
            "micro_drill": "mastery_micro_drill",
            "study_restate": "mastery_explain",
            "chapter_test": "mastery_quiz",
            "assess": "mastery_assess",
        }
        for state, tool in cases.items():
            tools = tools_for_actions(STATE_ACTIONS[state])
            self.assertIn(tool, tools, state)

    def test_no_action_state_is_status_only(self):
        for state in ("module_summary", "next_module"):
            tools = tools_for_actions(STATE_ACTIONS[state])
            self.assertEqual(tools, BASE_TOOLS, state)

    def test_resolve_uses_control_state_and_mode(self):
        p = progress("memory")
        p.control_state = "review_due"
        policy = resolve_mastery_policy(p, mode="review")
        self.assertIsInstance(policy, MasteryTurnPolicy)
        self.assertEqual(policy.mode, "review")
        self.assertIn("mastery_quiz", policy.allowed_tools)
        self.assertTrue(policy.allows_tool("mastery_quiz"))
        self.assertFalse(policy.allows_tool("mastery_explain"))
        self.assertFalse(policy.allows_tool("grep"))

    def test_dispatch_blocks_tools_outside_policy(self):
        p = progress("memory")
        p.control_state = "review_due"
        policy = resolve_mastery_policy(p, mode="review")
        allowed, blocked = partition_mastery_calls(
            [
                {"id": "1", "name": "mastery_quiz"},
                {"id": "2", "name": "grep"},
                {"id": "3", "name": "exec"},
                {"id": "4", "name": "read_source"},
            ],
            policy,
        )
        self.assertEqual([call["name"] for call in allowed], ["mastery_quiz", "read_source"])
        self.assertEqual([call["name"] for call in blocked], ["grep", "exec"])

    def test_every_state_resolves_to_a_policy(self):
        for state in STATE_ACTIONS:
            p = progress("memory")
            p.control_state = state
            policy = resolve_mastery_policy(p, mode="study")
            self.assertTrue(policy.allowed_tools, state)
            self.assertIn("mastery_status", policy.allowed_tools, state)
            self.assertNotIn("grep", policy.allowed_tools, state)

    def test_assess_state_allows_only_assess(self):
        for mode in ("study", "review"):
            p = progress("concept")
            p.control_state = "assess"
            policy = resolve_mastery_policy(p, mode=mode)
            self.assertEqual(policy.state_id, "assess", mode)
            self.assertIn("mastery_assess", policy.allowed_tools, mode)
            self.assertNotIn("mastery_quiz", policy.allowed_tools, mode)
            allowed, blocked = partition_mastery_calls(
                [
                    {"id": "1", "name": "mastery_assess"},
                    {"id": "2", "name": "mastery_quiz"},
                ],
                policy,
            )
            self.assertEqual([call["name"] for call in allowed], ["mastery_assess"])
            self.assertEqual([call["name"] for call in blocked], ["mastery_quiz"])

    def test_policy_serializes_without_secrets(self):
        p = progress("memory")
        p.control_state = "study_restate"
        payload = resolve_mastery_policy(p).to_dict()
        self.assertEqual(payload["state_id"], "study_restate")
        self.assertIn("mastery_explain", payload["allowed_tools"])
        self.assertNotIn("grep", payload["allowed_tools"])


if __name__ == "__main__":
    unittest.main()
