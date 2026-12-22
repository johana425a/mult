"""A mastery turn that needs a card always ends with a valid card, never an error.

Covers HANDOFF known issue 1: a model that fails the question contract twice
used to end the turn with no card and was told to say "the card could not be
generated". Now the second failure makes the server pose a repaired card (or
an earlier question on the same objective), and the finish guard settles an
unmet card requirement instead of failing the turn.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.capabilities.mastery import tools as mastery_tools  # noqa: E402
from deeptutor.capabilities.mastery.loop import MasteryLoopCapability  # noqa: E402
from deeptutor.capabilities.mastery.tools import (  # noqa: E402
    QUIZ_CONTRACT_ATTEMPTS,
    MasteryBuildTool,
    MasteryQuizTool,
    _contract_error_code,
    repair_choice_card,
)
from deeptutor.learning.question_card import QUESTION_CARD_KEY  # noqa: E402
from deeptutor.learning.question_contract import (  # noqa: E402
    record_card_recovery,
)
from deeptutor.learning.service import LearningService  # noqa: E402
from deeptutor.learning.storage import LearningStore  # noqa: E402


class RepairChoiceCardTests(unittest.TestCase):
    def test_decorated_labels_and_key_are_normalized(self):
        repaired = repair_choice_card(
            "choice", ["a) ATP synthase", "b) Hexokinase", "c) Pyruvate kinase"], "(B)"
        )
        self.assertEqual(
            [o["body"] for o in repaired["options"]],
            ["ATP synthase", "Hexokinase", "Pyruvate kinase"],
        )
        self.assertEqual(repaired["expected_answer"], "B")
        self.assertEqual(repaired["question_type"], "choice")

    def test_option_label_words_and_answer_lead(self):
        options = [
            {"label": "Option A", "body": "Glycolysis"},
            {"label": "Option B", "body": "Krebs cycle"},
        ]
        for key in ("Option B", "答案：B", "answer is b", "B. Krebs cycle", "Krebs cycle"):
            repaired = repair_choice_card(None, options, key)
            self.assertIsNotNone(repaired, key)
            self.assertEqual(repaired["expected_answer"], "B", key)

    def test_short_type_with_options_becomes_choice(self):
        repaired = repair_choice_card("short", ["DNA", "RNA"], "RNA")
        self.assertEqual(repaired["question_type"], "choice")
        self.assertEqual(repaired["expected_answer"], "B")

    def test_placeholder_vague_and_duplicate_options_are_dropped(self):
        repaired = repair_choice_card(
            "choice",
            [
                {"label": "A", "body": "NADH"},
                {"label": "B", "body": "FADH2"},
                {"label": "C", "body": "..."},
                {"label": "D", "body": "以上都对"},
                {"label": "E", "body": "nadh"},
                {"label": "F", "body": "ATP"},
            ],
            "F",
        )
        self.assertEqual([o["body"] for o in repaired["options"]], ["NADH", "FADH2", "ATP"])
        self.assertEqual(repaired["expected_answer"], "C")

    def test_more_than_four_options_keep_the_key_inside_a_to_d(self):
        repaired = repair_choice_card("choice", ["ATP", "ADP", "AMP", "GTP", "CTP"], "E")
        self.assertEqual(len(repaired["options"]), 4)
        self.assertIn(repaired["expected_answer"], "ABCD")
        key = next(o for o in repaired["options"] if o["label"] == repaired["expected_answer"])
        self.assertEqual(key["body"], "CTP")

    def test_hyphenated_bodies_are_not_read_as_labels(self):
        repaired = repair_choice_card("choice", ["A-T pairs", "B-DNA", "C-G pairs"], "B-DNA")
        self.assertEqual([o["body"] for o in repaired["options"]], ["A-T pairs", "B-DNA", "C-G pairs"])
        self.assertEqual(repaired["expected_answer"], "B")

    def test_unrecoverable_intent_returns_none(self):
        self.assertIsNone(repair_choice_card("choice", ["A. 1", "B. 2"], "沿用原题答案"))
        self.assertIsNone(repair_choice_card("choice", ["A", "B"], "A"))
        self.assertIsNone(repair_choice_card("choice", ["only one"], "only one"))
        self.assertIsNone(repair_choice_card("choice", ["Lipid", "Protein"], "Sugar"))


class RejectionMessageTests(unittest.TestCase):
    def test_error_codes_name_the_field(self):
        self.assertEqual(_contract_error_code("mastery_quiz expected_answer is a placeholder.")[1], "expected_answer")
        self.assertEqual(
            _contract_error_code("A review quiz must be a choice question with options.")[0],
            "question-type",
        )
        self.assertEqual(_contract_error_code("Choice option labels must run A, B, C…")[1], "options")

    def test_recovery_log_is_bounded_and_never_raises(self):
        with tempfile.TemporaryDirectory() as root:
            for index in range(60):
                record_card_recovery(root, outcome="fallback_posted", requirement=f"r{index}")
            path = Path(root) / ".deeptutor" / "data" / "reports" / "mastery_card_recovery.json"
            entries = json.loads(path.read_text("utf-8"))
        self.assertEqual(len(entries), 50)
        self.assertEqual(entries[-1]["requirement"], "r59")
        record_card_recovery("", outcome="x")  # no workspace: silently skipped


def _isolated_store(root: Path):
    def _init(self, root_arg=None):
        self._root = root / "learning"
        self._root.mkdir(parents=True, exist_ok=True)

    return patch.object(LearningStore, "__init__", _init)


class QuizToolRecoveryTests(unittest.TestCase):
    """Drive the real MasteryQuizTool against an isolated SQLite store."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._patch = _isolated_store(self.root)
        self._patch.start()
        self.path_id = "recovery_path"
        built = asyncio.run(
            MasteryBuildTool().execute(
                _mastery_path_id=self.path_id,
                mode="replace",
                modules=[
                    {
                        "name": "Metabolism",
                        "knowledge_points": [
                            {"name": "ATP yield of glycolysis", "type": "memory"},
                            {"name": "NADH shuttle", "type": "memory"},
                        ],
                    }
                ],
            )
        )
        self.assertTrue(built.success, built.content)
        payload = json.loads(built.content)
        self.kp_id = payload["map"]["modules"][0]["knowledge_points"][0]["id"]
        self.state: dict = {}
        self.ended: list[bool] = []

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def kwargs(self, **overrides):
        base = {
            "_mastery_path_id": self.path_id,
            "_mastery_loop_state": self.state,
            "_mastery_session_mode": "review",
            "_end_turn_on_card": lambda: self.ended.append(True),
            "knowledge_point_id": self.kp_id,
            "question": "How many net ATP molecules does glycolysis yield per glucose molecule?",
        }
        base.update(overrides)
        return base

    def quiz(self, **overrides):
        return asyncio.run(MasteryQuizTool().execute(**self.kwargs(**overrides)))

    def test_options_sent_as_text_are_read(self):
        for text in (
            "A. 2 ATP\nB. 4 ATP\n\nC. 36 ATP",
            "2 ATP\n4 ATP\n36 ATP",
            json.dumps([{"label": "A", "body": "2 ATP"}, {"label": "B", "body": "4 ATP"}, {"label": "C", "body": "36 ATP"}]),
            json.dumps({"A": "2 ATP", "B": "4 ATP", "C": "36 ATP"}),
        ):
            with self.subTest(text):
                result = self.quiz(options=text, expected_answer="A", question_type="choice")
                self.assertTrue(result.success, result.content)
                pending = LearningStore().load(self.path_id).pending_question
                bodies = {o.label: o.body for o in pending.options}
                self.assertEqual(sorted(bodies.values()), ["2 ATP", "36 ATP", "4 ATP"])
                self.assertEqual(bodies[pending.expected_answer], "2 ATP")
        self.assertFalse(self.quiz(options="just one thing", expected_answer="A", question_type="choice").success)

    def test_first_failure_is_machine_correctable_and_not_terminal(self):
        result = self.quiz(
            options=["a) 2 ATP", "b) 4 ATP", "c) 36 ATP"],
            expected_answer="(A)",
            question_type="short",
        )
        self.assertFalse(result.success)
        self.assertIn("[mastery_quiz contract]", result.content)
        block = json.loads(result.content.split("[mastery_quiz contract] ", 1)[1].splitlines()[0])
        self.assertEqual(block["field"], "question_type")
        self.assertEqual(block["attempts_left"], QUIZ_CONTRACT_ATTEMPTS - 1)
        self.assertIn("Do not mention this rejection", result.content)
        self.assertFalse(self.state.get("quiz_blocked"))
        self.assertEqual(self.ended, [])

    def test_second_failure_posts_a_repaired_card_instead_of_an_error(self):
        bad = {
            "options": ["a) 2 ATP", "b) 4 ATP", "c) 36 ATP", "d) 38 ATP"],
            "expected_answer": "(A)",
            "question_type": "short",
        }
        self.quiz(**bad)
        result = self.quiz(**bad)
        self.assertTrue(result.success, result.content)
        card = result.metadata[QUESTION_CARD_KEY]
        self.assertTrue(card)
        self.assertEqual(self.ended, [True], "the recovered card must end the turn")
        self.assertNotIn("could not", result.content.lower())
        self.assertIn("Do not mention", result.content)
        self.assertFalse(self.state.get("quiz_blocked"))
        progress = LearningStore().load(self.path_id)
        pending = progress.pending_question
        self.assertEqual(pending.question_type, "choice")
        bodies = {o.label: o.body for o in pending.options}
        self.assertEqual(bodies[pending.expected_answer], "2 ATP")
        self.assertEqual(sorted(bodies), ["A", "B", "C", "D"])

    def test_unrepairable_payload_falls_back_to_an_earlier_question(self):
        # An earlier, valid question on the same objective is in the history.
        first = self.quiz(
            options=[
                {"label": "A", "body": "2 ATP"},
                {"label": "B", "body": "4 ATP"},
                {"label": "C", "body": "36 ATP"},
            ],
            expected_answer="A",
            question_type="choice",
        )
        self.assertTrue(first.success, first.content)
        LearningService(LearningStore()).abandon_active_question(self.path_id)
        self.state.clear()
        self.ended.clear()
        bad = {"options": ["A", "B"], "expected_answer": "沿用原题答案", "question_type": "choice"}
        self.quiz(**bad)
        result = self.quiz(**bad)
        self.assertTrue(result.success, result.content)
        self.assertIn(QUESTION_CARD_KEY, result.metadata)
        pending = LearningStore().load(self.path_id).pending_question
        bodies = {o.label: o.body for o in pending.options}
        self.assertEqual(bodies[pending.expected_answer], "2 ATP")
        self.assertEqual(self.ended, [True])

    def test_nothing_to_recover_ends_quietly_without_learner_error(self):
        bad = {"options": ["A", "B"], "expected_answer": "沿用原题答案", "question_type": "choice"}
        with tempfile.TemporaryDirectory() as workspace:
            self.quiz(**bad, _workspace_root=workspace)
            result = self.quiz(**bad, _workspace_root=workspace)
            log = json.loads(
                (Path(workspace) / ".deeptutor/data/reports/mastery_card_recovery.json").read_text("utf-8")
            )
        self.assertFalse(result.success)
        self.assertTrue(self.state.get("quiz_blocked"))
        self.assertIn("do not tell the learner", result.content.lower())
        self.assertEqual(log[-1]["outcome"], "card_missing")

    def test_an_unnamed_object_is_the_last_resort(self):
        options = [{"label": "A", "body": "2 ATP"}, {"label": "B", "body": "4 ATP"}]
        named = {"options": options, "expected_answer": "A", "question_type": "choice"}
        unnamed = {**named, "question": "某分子净生成多少 ATP？"}
        self.quiz(**unnamed)
        self.assertTrue(self.quiz(**unnamed).success)
        self.assertIn("某分子", LearningStore().load(self.path_id).pending_question.prompt)

        LearningService(LearningStore()).abandon_active_question(self.path_id)
        self.state.clear()
        self.assertTrue(self.quiz(**named).success)
        LearningService(LearningStore()).abandon_active_question(self.path_id)
        self.state.clear()
        self.quiz(**unnamed)
        self.assertTrue(self.quiz(**unnamed).success)
        self.assertIn("glycolysis", LearningStore().load(self.path_id).pending_question.prompt)

    def test_recovered_card_may_carry_only_soft_quality_issues(self):
        # "no-entity" judges the wording: a model card carrying it is sent
        # back, a recovered card is not left unposed because of it.
        bad = {
            "question": "下面哪一个说法是正确的？",
            "options": [
                {"label": "A", "body": "两个"},
                {"label": "B", "body": "四个"},
                {"label": "C", "body": "六个"},
            ],
            "expected_answer": "A",
            "question_type": "choice",
        }
        first = self.quiz(**bad)
        self.assertFalse(first.success)
        self.assertIn("quality:no-entity", first.content)
        result = self.quiz(**bad)
        self.assertTrue(result.success, result.content)
        self.assertIn(QUESTION_CARD_KEY, result.metadata)


class FinishSettlementTests(unittest.TestCase):
    def context(self, extensions, **metadata):
        meta = {"mastery_mode": True, "mastery_path_id": "p1", "mastery_session_mode": "review"}
        meta.update(metadata)
        return SimpleNamespace(
            metadata=meta,
            user_message="复习",
            knowledge_bases=[],
            session_id="",
            extension=lambda name: extensions.setdefault(name, {}),
            runtime=SimpleNamespace(turn_id="t1", workspace=None),
        )

    def test_review_forced_finish_is_settled_with_a_server_card(self):
        extensions: dict = {}
        context = self.context(extensions)
        cap = MasteryLoopCapability()
        self.assertIn("review turn", cap.finish_instruction(context, ""))
        self.assertIsNone(cap.finish_instruction(context, "more prose"))
        posted = []

        async def fake_fallback(kwargs, *, requirement):
            posted.append(requirement)
            kwargs["_end_turn_on_card"]()
            return SimpleNamespace(success=True)

        with patch.object(mastery_tools, "post_fallback_quiz", fake_fallback):
            self.assertTrue(asyncio.run(cap.settle_finish(context)))
        self.assertEqual(posted, ["review_quiz"])
        state = extensions["mastery"]
        self.assertTrue(state["fallback_card_posted"])
        self.assertTrue(state["card_posted"])
        # Settled once: re-evaluating the same answer accepts it.
        self.assertIsNone(cap.finish_instruction(context, "more prose"))
        self.assertTrue(asyncio.run(cap.settle_finish(context)))
        self.assertEqual(posted, ["review_quiz"])

    def test_non_card_requirement_is_waived_not_failed(self):
        extensions: dict = {}
        context = self.context(extensions, mastery_control_state="assess", mastery_session_mode="study")
        context.user_message = "胆固醇在高温时限制磷脂运动，低温时防止磷脂紧密堆积。"
        cap = MasteryLoopCapability()
        self.assertIn("mastery_assess", cap.finish_instruction(context, "prose"))
        self.assertIn("mastery_assess", cap.finish_instruction(context, "prose"))
        with patch.object(mastery_tools, "post_fallback_quiz") as fallback:
            self.assertTrue(asyncio.run(cap.settle_finish(context)))
        fallback.assert_not_called()
        self.assertIsNone(cap.finish_instruction(context, "prose"))

    def test_nothing_unmet_means_nothing_to_settle(self):
        extensions: dict = {}
        context = self.context(extensions, mastery_session_mode="study")
        cap = MasteryLoopCapability()
        self.assertIsNone(cap.finish_instruction(context, "A short teaching reply."))
        self.assertFalse(asyncio.run(cap.settle_finish(context)))

    def test_requirement_met_later_is_not_stale(self):
        extensions: dict = {}
        context = self.context(extensions)
        cap = MasteryLoopCapability()
        cap.finish_instruction(context, "")
        extensions["mastery"]["card_posted"] = True
        self.assertIsNone(cap.finish_instruction(context, "The card is below."))
        self.assertFalse(asyncio.run(cap.settle_finish(context)))

    def test_settlement_failure_still_accepts_the_finish(self):
        extensions: dict = {}
        context = self.context(extensions)
        cap = MasteryLoopCapability()
        cap.finish_instruction(context, "")
        cap.finish_instruction(context, "")

        async def broken(kwargs, *, requirement):
            raise RuntimeError("store down")

        with patch.object(mastery_tools, "post_fallback_quiz", broken):
            self.assertTrue(asyncio.run(cap.settle_finish(context)))

    def test_prose_quiz_is_stripped_under_a_server_card(self):
        extensions: dict = {"mastery": {"fallback_card_posted": True, "card_posted": True}}
        context = self.context(extensions, mastery_session_mode="study")
        text = (
            "Glycolysis splits glucose into two pyruvate.\n\n"
            "Which of the following is the net ATP yield?\n"
            "A. 2\nB. 4\nC. 36\nD. 38"
        )
        out = MasteryLoopCapability().final_text_override(context, text)
        self.assertEqual(out, "Glycolysis splits glucose into two pyruvate.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
