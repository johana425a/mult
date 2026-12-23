"""The page gets the whole open question, and never its answer (ADR 0038)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.api.routers import mastery_path as router  # noqa: E402
from deeptutor.learning.models import (  # noqa: E402
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    PendingQuestion,
)
from deeptutor.learning.service import LearningService  # noqa: E402
from deeptutor.learning.storage import LearningStore  # noqa: E402

PATH = "topic_open_card"


class OpenCard(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name) / "learning"
        root.mkdir()

        def init(store, root_arg=None):
            store._root = root

        patcher = patch.object(LearningStore, "__init__", init)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = LearningStore()
        LearningService(self.store).replace_modules_for_path(
            PATH,
            [
                LearningModule(
                    id="m1",
                    name="糖酵解",
                    order=0,
                    knowledge_points=[
                        KnowledgePoint(
                            id="k0", name="糖酵解的场所", type=KnowledgeType.MEMORY, module_id="m1"
                        )
                    ],
                )
            ],
            identity_mode="explicit",
        )

    def change(self, **fields):
        def apply(tx):
            for name, value in fields.items():
                setattr(tx.progress, name, value)
            tx.touch()

        self.store.mutate(PATH, apply)

    def test_the_card_carries_the_lesson_but_no_key(self):
        question = PendingQuestion(
            question_id="q1",
            knowledge_point_id="k0",
            prompt="糖酵解在哪里进行？",
            question_type="choice",
            expected_answer="A",
            explanation="KEY-EXPLANATION",
            accepted_answers=["KEY-ACCEPTED"],
            options=[
                {"label": "A", "body": "细胞质基质"},
                {"label": "B", "body": "线粒体基质"},
            ],
            teaching_text="糖酵解不需要线粒体。",
            source_footer="- 教材 第 4 页",
            lead_in="先回忆一下。",
        )
        card = router._open_question_card(self.store.load(PATH), question)
        self.assertEqual(card["question_id"], "q1")
        self.assertEqual(card["teaching_text"], "糖酵解不需要线粒体。")
        self.assertEqual(card["source_footer"], "- 教材 第 4 页")
        self.assertEqual(card["lead_in"], "先回忆一下。")
        self.assertEqual(card["objective"], {"id": "k0", "name": "糖酵解的场所"})
        self.assertEqual([o["body"] for o in card["options"]], ["细胞质基质", "线粒体基质"])
        self.assertTrue(all(option["id"] for option in card["options"]))
        text = json.dumps(card, ensure_ascii=False)
        for secret in ("expected_answer", "accepted_answers", "KEY-"):
            self.assertNotIn(secret, text)

    def test_a_lesson_question_is_no_old_review_card(self):
        """Looking at the reviews said that the open question could not be answered."""

        def ask(expected):
            service = LearningService(self.store)
            service.abandon_active_question(PATH)
            service.register_question(
                PATH,
                PendingQuestion(
                    question_id=f"q-{expected}",
                    knowledge_point_id="k0",
                    prompt="糖酵解在哪里进行？",
                    question_type="short",
                    expected_answer=expected,
                ),
            )
            return router._topic_payload(self.store, PATH, "review")["pending_question"]

        self.assertNotIn("invalid_reason", ask("细胞质基质"))
        # Written by an old version: there is no answer to grade it with.
        self.assertEqual(
            ask("（沿用原题的标准答案）")["invalid_reason"], "legacy_non_choice_review_card"
        )

    async def test_a_drill_key_is_sent_only_after_its_answer(self):
        row = {"question": "?", "options": ["A. x", "B. y"], "expected_answer": "B"}
        self.change(
            control_state="micro_drill",
            micro_drill_queue=[
                {**row, "point_id": "p1", "covered": True, "correct": False, "answer": "A"},
                {**row, "point_id": "p2", "covered": False},
            ],
        )
        status = await router.micro_drill_status(PATH)
        self.assertEqual((status["covered"], status["total"]), (1, 2))
        first, second = status["points"]
        self.assertEqual((first["answer"], first["correct_answer"]), ("A", "B"))
        self.assertEqual((second["covered"], second["correct_answer"]), (False, ""))

        answered = await router.submit_micro_drill_result(PATH, {"point_id": "p2", "answer": "B"})
        self.assertTrue(answered["success"], answered)
        self.assertTrue(answered["correct"])
        self.assertEqual(answered["correct_answer"], "B")
        self.assertEqual((answered["covered"], answered["total"]), (2, 2))

    def test_conversations_of_two_goals_do_not_share_a_name(self):
        def rename(tx):
            tx.progress.name = "细胞呼吸"
            tx.touch()

        self.store.mutate(PATH, rename)
        progress = self.store.load(PATH)
        with patch.object(router, "get_response_language", return_value="zh"):
            title = router._study_session_title
            self.assertEqual(title(progress, "outline", ""), "大纲 · 细胞呼吸")
            self.assertEqual(title(progress, "study", ""), "细胞呼吸")
            self.assertEqual(title(progress, "study", "糖酵解的场所"), "糖酵解的场所")
            self.assertEqual(title(None, "study", ""), "")

    async def test_the_opening_diagnosis_carries_the_name_of_the_goal(self):
        def diagnose(tx):
            tx.progress.name = "细胞呼吸"
            tx.progress.diagnostic_state = "running"
            tx.touch()

        progress, _ = self.store.mutate(PATH, diagnose)
        step = router.next_step(progress.model_copy(update={"pending_question": None}))
        body = router.SetSessionContextRequest(
            objective_id=step.knowledge_point_id, objective_name=step.knowledge_point_name
        )
        sessions = SimpleNamespace(
            get_session=AsyncMock(return_value={"title": "New conversation"}),
            update_session_preferences=AsyncMock(),
            update_session_title=AsyncMock(),
        )
        with patch("deeptutor.services.session.get_session_store", return_value=sessions):
            result = await router.set_session_context(PATH, "session", body)
            self.assertEqual((result["title"], result["mastery_objective_id"]), ("细胞呼吸", ""))
            self.store.mutate(PATH, lambda tx: setattr(tx.progress, "diagnostic_state", "done") or tx.touch())
            result = await router.set_session_context(PATH, "session", body)
        self.assertEqual(result["mastery_objective_id"], step.knowledge_point_id)


if __name__ == "__main__":
    unittest.main()
