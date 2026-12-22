"""A conversation without a title is listed by its first words, not as "New conversation"."""

import asyncio
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from deeptutor.services.session.naming import title_from_message  # noqa: E402
from deeptutor.services.session.sqlite_store import SQLiteSessionStore  # noqa: E402


class UnfinishedConversationName(unittest.TestCase):
    def listed(self, *messages, title=None):
        async def run():
            with tempfile.TemporaryDirectory() as folder:
                store = SQLiteSessionStore(Path(folder) / "chat.db")
                session = await store.create_session(title=title)
                for role, content in messages:
                    await store.add_message(session["id"], role, content)
                rows = await store.list_sessions()
                found = await store.search_sessions("糖酵解")
                return rows[0], found["sessions"]

        return asyncio.run(run())

    def test_a_stopped_first_question_names_the_conversation(self):
        row, found = self.listed(("user", "糖酵解在哪里\n进行？"))
        self.assertEqual(row["title"], "糖酵解在哪里 进行？")
        self.assertEqual(found[0]["title"], "糖酵解在哪里 进行？")
        self.assertNotIn("first_message", row)

    def test_the_first_question_counts_not_the_last(self):
        row, _ = self.listed(("user", "糖酵解在哪里进行？"), ("assistant", "细胞质基质"), ("user", "为什么？"))
        self.assertEqual(row["title"], "糖酵解在哪里进行？")

    def test_a_title_stays(self):
        row, _ = self.listed(("user", "糖酵解在哪里进行？"), title="呼吸作用")
        self.assertEqual(row["title"], "呼吸作用")

    def test_nothing_written_yet_keeps_the_placeholder(self):
        row, _ = self.listed()
        self.assertEqual(row["title"], "New conversation")

    def test_long_text_is_cut(self):
        self.assertEqual(title_from_message("长" * 60), "长" * 50 + "...")


if __name__ == "__main__":
    unittest.main()
