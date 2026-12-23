"""When a long conversation is summarized for the model, and which summary it gets.

The store, the branches and the ContextBuilder are real. The model that writes the
summary is a fixture that counts how often it is asked.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for place in (ROOT, ROOT / "upstream/DeepTutor"):
    if str(place) not in sys.path:
        sys.path.insert(0, str(place))

from deeptutor.services.session import context_builder  # noqa: E402
from deeptutor.services.session.context_builder import ContextBuilder  # noqa: E402
from deeptutor.services.session.sqlite_store import SQLiteSessionStore  # noqa: E402

ANSWER = "酶促反应的速率受底物浓度、温度和 pH 影响。" * 60
WHOLE_BOOK = "这一章讲糖酵解的十步反应。" * 4000


class LongConversations(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = SQLiteSessionStore(Path(folder.name) / "chat.db")
        self.builder = ContextBuilder(self.store)
        self.llm = SimpleNamespace(
            model="fixture", max_tokens=1024, context_window=8000, binding=None
        )
        self.asked = 0
        for fixture in (
            patch.object(ContextBuilder, "_summarize", self.summarize),
            patch.object(context_builder, "count_tokens", lambda text: len(text or "") // 2),
        ):
            fixture.start()
            self.addCleanup(fixture.stop)
        self.run_(self.store.create_session(session_id="s"))

    def run_(self, work):
        return asyncio.run(work)

    async def summarize(self, **_):
        self.asked += 1
        return f"第 {self.asked} 次总结", []

    def say(self, question: str, answer: str, **place) -> int:
        """One turn, stored with what the model saw."""
        exchange = [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ]

        async def both():
            asked = await self.store.add_message("s", "user", question, **place)
            seen = {"model_turn": {"version": 1, "messages": exchange}}
            return await self.store.add_message(
                "s", "assistant", answer, metadata=seen, parent_message_id=asked
            )

        return self.run_(both())

    def build(self, leaf: int | None = None):
        return self.run_(
            self.builder.build(session_id="s", llm_config=self.llm, leaf_message_id=leaf)
        )

    def test_one_very_long_message_costs_no_extra_model_calls(self):
        self.say(WHOLE_BOOK, "这一章有三个重点。")
        for _ in range(3):
            result = self.build()
        self.assertEqual(self.asked, 0)
        self.assertIn("十步反应", result.context_text)
        self.assertEqual(result.conversation_summary, "")

    def test_a_summary_is_written_once_for_the_turns_that_are_left_out(self):
        for turn in range(30):
            self.say(f"第 {turn} 个问题", ANSWER)
        self.assertTrue(self.build().conversation_summary)
        self.say(WHOLE_BOOK, "这一章有三个重点。")
        latest = self.build().conversation_summary
        asked = self.asked
        for _ in range(3):
            self.assertEqual(self.build().conversation_summary, latest)
        self.assertEqual(self.asked, asked)

    def test_a_long_message_of_one_version_is_not_told_in_the_other(self):
        self.build(self.say(WHOLE_BOOK, "这一章有三个重点。"))
        other = self.build(self.say("换个问法。", "好的。", parent_message_id=None))
        self.assertEqual(other.conversation_summary, "")
        self.assertNotIn("总结", other.context_text)

    def test_a_deleted_turn_does_not_live_on_in_the_summary(self):
        kept = self.say("我叫小明，住在北京路 1 号。", "你好。")
        for turn in range(30):
            self.say(f"第 {turn} 个问题", ANSWER)
        self.assertEqual(self.build().conversation_summary, "第 1 次总结")
        self.run_(self.store.delete_turn_by_message("s", kept))
        with patch.object(ContextBuilder, "_summarize", side_effect=OSError("offline")):
            self.assertEqual(self.build().conversation_summary, "")
        self.assertEqual(self.build().conversation_summary, "第 2 次总结")


if __name__ == "__main__":
    unittest.main()
