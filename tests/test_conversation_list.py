"""The list of all conversations, which the page reads after every answer."""
from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from deeptutor.services.workspace import navigation


class ConversationList(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="conversation-list-")
        self.addCleanup(folder.cleanup)
        self.store = SQLiteSessionStore(Path(folder.name) / "chat.db")

    def chat(self, *messages: tuple[str, str], title: str = "", at: float = 0.0) -> str:
        async def make():
            session_id = (await self.store.create_session(title=title or None))["id"]
            for role, content in messages:
                await self.store.add_message(session_id, role, content)
            return session_id

        session_id = asyncio.run(make())
        with contextlib.closing(sqlite3.connect(self.store.db_path)) as db, db:
            db.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (at, session_id))
        return session_id

    def rows(self, limit: int = 50, offset: int = 0) -> list[dict]:
        return asyncio.run(self.store.list_sessions(limit=limit, offset=offset))

    def index(self, limit: int, offset: int = 0, query: str | None = None) -> list[dict]:
        catalog = mock.Mock()
        catalog.return_value.list_workspaces.return_value = []
        with (mock.patch.object(navigation, "get_content_workspace_service", catalog),
              mock.patch.object(navigation, "workspace_context", lambda _id: contextlib.nullcontext()),
              mock.patch("deeptutor.services.session.get_session_store", lambda: self.store)):
            return asyncio.run(navigation.session_index(limit, offset, query))["sessions"]

    def test_every_row_tells_about_its_own_conversation(self):
        empty = self.chat(title="空的", at=1)
        long = self.chat(("system", "规则"), ("user", "什么是 Km？"), ("assistant", "底物浓度。" * 900), at=3)
        short = self.chat(("user", "问"), ("assistant", "答"), ("user", "  "), title="短的", at=2)
        rows = self.rows()
        self.assertEqual([row["id"] for row in rows], [long, short, empty])
        self.assertEqual([row["message_count"] for row in rows], [2, 3, 0])
        self.assertEqual([row["last_message"][:5] for row in rows], ["底物浓度。", "答", ""])
        self.assertEqual([row["status"] for row in rows], ["idle"] * 3)
        self.assertEqual(rows[0]["first_message"], "什么是 Km？")
        self.assertEqual([row["id"] for row in self.rows(1, 1)], [short])

    def test_a_row_carries_the_beginning_of_the_last_answer_only(self):
        # 1,300 conversations brought 12 MB after every answer.
        self.chat(("user", "问"), ("assistant", "\n\n" + "很长的回答。" * 5_000), at=1)
        [row] = self.index(1000)
        self.assertTrue(row["last_message"].startswith("很长的回答。"))
        self.assertLess(len(json.dumps(row, ensure_ascii=False)), 1_000)
        # A learning goal takes over up to 4,000 characters of it.
        [row] = self.rows()
        self.assertEqual(len(row["last_message"]), 4_000)

    def test_a_page_reads_the_messages_of_its_own_rows_only(self):
        for number in range(30):
            self.chat(("user", f"问 {number}"), ("assistant", "答"), title=f"对话 {number}", at=number)
        steps = []
        connect = self.store._connect

        @contextlib.contextmanager
        def counted():
            with connect() as db:
                db.set_progress_handler(lambda: steps.append(1), 10)
                yield db
                db.set_progress_handler(None, 0)

        with mock.patch.object(self.store, "_connect", counted):
            self.rows(2)
            few = len(steps)
            steps.clear()
            self.rows(30)
        self.assertLess(few * 3, len(steps))

    def test_the_index_of_all_workspaces_is_complete_and_in_order(self):
        made = [self.chat(("user", f"问 {number}"), title=f"对话 {number}", at=number) for number in range(230)]
        with contextlib.closing(sqlite3.connect(self.store.db_path)) as db, db:
            db.execute("UPDATE sessions SET compressed_summary = ?", ("以前谈过的内容" * 500,))
        rows = self.index(1000)
        self.assertEqual([row["id"] for row in rows], made[::-1])
        self.assertEqual([row["id"] for row in self.index(100, 200)], made[::-1][200:])
        self.assertNotIn("以前谈过的内容", json.dumps(rows, ensure_ascii=False))

    def test_a_search_finds_all_and_reads_the_text_once(self):
        made = [self.chat(("user", f"问 {number}"), ("assistant", "前面的话。" * 100 + "Michaelis 常数" + "后面的话。" * 100),
                          ("user", "谢谢"), title=f"对话 {number}", at=number) for number in range(120)]
        self.chat(("user", "别的"), at=500)
        statements = []
        connect = self.store._connect

        @contextlib.contextmanager
        def told():
            with connect() as db:
                db.set_trace_callback(lambda sql: statements.append(sql) if "candidate" in sql else None)
                yield db
                db.set_trace_callback(None)

        with mock.patch.object(self.store, "_connect", told):
            rows = self.index(1000, 0, "michaelis")
        self.assertEqual([row["id"] for row in rows], made[::-1])
        self.assertEqual(len(statements), 1)
        self.assertIn("Michaelis 常数", rows[0]["match_excerpt"])
        self.assertEqual((rows[0]["match_role"], rows[0]["message_count"], rows[0]["last_message"]),
                         ("assistant", 3, "谢谢"))
        found = asyncio.run(self.store.search_sessions("michaelis", limit=50, offset=100))
        self.assertEqual((len(found["sessions"]), found["total"]), (20, 120))
        self.assertEqual(asyncio.run(self.store.search_sessions("对话 11", limit=50))["total"], 11)


if __name__ == "__main__":
    unittest.main()
