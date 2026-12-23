"""A quiz is shown on cards, so the messages after it have to be told what it asked (ADR 0089)."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deeptutor.agents.question.history import load_session_quiz_history
from deeptutor.agents.question.pipeline import QuestionPipeline, QuizPair
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.session.ask_user_trace import filter_card_events, quiz_questions
from deeptutor.services.session.context_builder import expand_message_context
from deeptutor.services.session.source_inventory import _load_history_session
from deeptutor.services.session.sqlite_store import SQLiteSessionStore

FIRST = QuizPair("q_1", "酶的本质是？", "choice", "A", "多数酶是蛋白质。", {"A": "蛋白质", "B": "糖"}, "酶", "easy")
SECOND = QuizPair("q_2", "说明诱导契合。", "short_answer", "底物结合后酶变形。", "长" * 400, None, "酶", "easy")
SHOWN = (
    "[Quiz shown to the learner on cards, each answer hidden until they have answered]\n"
    "1. 酶的本质是？\n   A. 蛋白质\n   B. 糖\n   Reference answer: A\n   Explanation: 多数酶是蛋白质。\n"
    f"2. 说明诱导契合。\n   Reference answer: 底物结合后酶变形。\n   Explanation: {'长' * 300}…"
)


def events_of(*pairs):
    """The events that a quiz leaves behind, as the pipeline writes them."""
    pipeline, stream = QuestionPipeline.__new__(QuestionPipeline), StreamBus()
    pipeline.language, pipeline._prompts = "zh", {}

    async def show():
        for at, pair in enumerate(pairs):
            await pipeline._emit_quiz_question(stream=stream, qa_pair=pair, index=at, total=len(pairs))

    asyncio.run(show())
    return [event.to_dict() for event in stream._history]


class TheQuizOfAnEarlierMessage(unittest.TestCase):
    def test_a_later_message_knows_every_question_by_its_number(self):
        row = {"role": "assistant", "content": "下面是 2 道题。", "events": events_of(FIRST, SECOND)}
        self.assertEqual(
            expand_message_context(row),
            [{"role": "assistant", "content": f"下面是 2 道题。\n\n{SHOWN}"}],
        )
        self.assertEqual(expand_message_context({**row, "events": []})[0]["content"], "下面是 2 道题。")
        self.assertEqual(filter_card_events(row["events"]), row["events"])

    def test_the_store_hands_the_questions_out_and_they_count_as_asked(self):
        preface = {"type": "content", "source": "deep_question", "content": "前言", "metadata": {}}
        events = [preface, *events_of(FIRST, SECOND)]

        async def walk(store):
            await store.create_session(title="t", session_id="s")
            await store.add_message("s", "user", "出两道题", capability="deep_question")
            turn = await store.create_turn("s", capability="deep_question")
            for event in events:
                await store.append_turn_event(turn["id"], event)
            answer = await store.add_message("s", "assistant", "前言", capability="deep_question")
            await store.link_turn_message(turn["id"], answer)
            unanswered = await load_session_quiz_history("s")
            await store.upsert_notebook_entries("s", [{
                "turn_id": turn["id"], "question_id": "q_1", "question": FIRST.question,
                "user_answer": "B", "correct_answer": "A", "is_correct": False,
            }])
            rows = await store.get_messages_for_context("s")
            attached, _ = await _load_history_session(store, "s", language="zh")
            return rows, unanswered, await load_session_quiz_history("s"), attached

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            store = SQLiteSessionStore(db_path=Path(folder) / "chat.db")
            where = "deeptutor.services.session.sqlite_store.get_sqlite_session_store"
            with patch(where, lambda: store):
                rows, unanswered, answered, attached = asyncio.run(walk(store))
        self.assertEqual([len(quiz_questions(row["events"])) for row in rows], [0, 2])
        self.assertIn("1. 酶的本质是？", expand_message_context(rows[1])[0]["content"])
        # Also when the whole conversation is attached to another one.
        self.assertTrue(attached.endswith(f"## 用户\n出两道题\n\n## Assistant\n前言\n\n{SHOWN}"), attached)
        self.assertEqual(
            [(row.question, row.is_correct) for row in unanswered],
            [(FIRST.question, None), (SECOND.question, None)],
        )
        # An answered one is known from its result, and only once.
        self.assertEqual(
            [(row.question, row.is_correct) for row in answered],
            [(FIRST.question, False), (SECOND.question, None)],
        )


if __name__ == "__main__":
    unittest.main()
