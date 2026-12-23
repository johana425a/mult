"""The definitions of a mode's operations stand in its fixed rules (ADR 0110).

Without them the tutor looked each operation up before using it: a question after
reopening a lesson took eleven requests, nine of them only to read definitions.
"""

from __future__ import annotations

import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
from deeptutor.capabilities.mastery.loop import MasteryLoopCapability
from deeptutor.capabilities.reading.capability import ReadingCapability
from deeptutor.core.context import UnifiedContext
from deeptutor.learning import mastery_policy
from deeptutor.learning.control_plane import STATE_ACTIONS, ControlState
from deeptutor.learning.models import KnowledgePoint, LearningModule, LearningProgress
from deeptutor.runtime.registry.tool_registry import get_tool_registry
from integration import harness_turn


def a_course(*, outlined=True, question=False):
    points = [KnowledgePoint(id="k0", name="Point", type="concept", module_id="m1")] if outlined else []
    progress = LearningProgress(book_id="path", modules=[
        LearningModule(id="m1", name="Module", order=1, knowledge_points=points)])
    if question:
        progress.pending_question = NS(question_id="q", kp_id="k0", learner_answer="", status="open")
    return progress


def steps(mode):
    """The policy of every step there is, with and without a question left open."""
    for state_id, actions in STATE_ACTIONS.items():
        for question in (False, True):
            control = ControlState(state_id, mode, "k0", actions[0] if actions else "", tuple(actions))
            with patch.object(mastery_policy, "build_state", return_value=control), \
                    patch.object(mastery_policy, "awaits_explanation", return_value=False):
                yield mastery_policy.resolve_mastery_policy(a_course(question=question), mode=mode)


class OperationsInTheRules(unittest.TestCase):
    def setUp(self):
        self.pipeline = pipeline = AgenticLoopPipeline.__new__(AgenticLoopPipeline)
        pipeline.registry, pipeline._tool_view, pipeline._prompts = get_tool_registry(), None, {}
        self.capability = MasteryLoopCapability()
        pipeline._active_loop_capabilities = lambda context: (self.capability,) if self.capability else ()

    def rules(self, policy=None, **settings):
        context = UnifiedContext(session_id="s", metadata={"mastery_mode": True, "mastery_policy": policy}, **settings)
        return harness_turn._teaching_prompt(self.pipeline, context, [{"role": "system", "content": "RULES"}])

    @staticmethod
    def defined(rules):
        return {row["name"]: row for line in rules.splitlines() if line.startswith('{"name"')
                for row in [json.loads(line)]}

    def test_every_step_of_a_mode_has_the_same_rules_and_finds_its_operations_there(self):
        for mode in ("study", "review"):
            rules = set()
            for policy in steps(mode):
                shown = self.rules(policy)
                rules.add(shown)
                offered = set(policy.offered_tools) - harness_turn.HOST_ACTIONS
                self.assertLessEqual(offered, set(self.defined(shown)), (mode, policy.state_id))
            self.assertEqual(len(rules), 1, f"The rules of {mode} change with the step.")
            self.assertIn("mastery_quiz", rules.pop())

    def test_the_outline_has_its_own_operations(self):
        empty = a_course(outlined=False)
        outline = mastery_policy.resolve_mastery_policy(a_course(), mode="outline")
        defined = self.defined(self.rules(outline))
        self.assertLessEqual({"mastery_build", "mastery_revise", "mastery_materials", "read_source"}, set(defined))
        self.assertNotIn("mastery_quiz", defined)
        # A study sitting can build the outline and go straight on to the first card.
        self.assertIn("mastery_quiz", self.defined(self.rules(mastery_policy.resolve_mastery_policy(empty))))

    def test_a_definition_is_complete(self):
        defined = self.defined(self.rules(next(steps("study"))))
        expected = {schema["function"]["name"]: schema["function"]
                    for schema in self.pipeline._build_llm_tool_schemas(list(defined), UnifiedContext())}
        for name, definition in defined.items():
            self.assertEqual(definition, {key: expected[name][key] for key in ("name", "description", "parameters")})

    def test_what_the_host_does_itself_is_not_among_them(self):
        policy = next(steps("study"))
        self.assertIn("workspace_read", policy.offered_tools)
        self.assertFalse(set(self.defined(self.rules(policy))) & harness_turn.HOST_ACTIONS)

    def test_an_operation_that_was_not_granted_is_not_described(self):
        policy = next(steps("study"))
        self.assertIn("rag", self.defined(self.rules(policy)))
        defined = self.defined(self.rules(policy, allowed_builtin_tools=["read_memory"]))
        self.assertIn("read_memory", defined)
        self.assertNotIn("rag", defined)
        self.assertIn("mastery_quiz", defined, "The course itself is not a grant.")

    def test_reading_has_the_operations_of_the_reader(self):
        self.capability = ReadingCapability()
        rules = self.rules()
        self.assertEqual(set(self.defined(rules)), set(ReadingCapability.owned_tools))
        self.assertNotIn("do_next", rules)

    def test_an_ordinary_chat_is_not_made_longer(self):
        self.capability = None
        rules = self.rules()
        self.assertEqual(self.defined(rules), {})
        self.assertIn("invoke_surface_tool", rules)


if __name__ == "__main__":
    unittest.main()
