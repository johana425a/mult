"""When a long conversation is summarized for the model, and which summary it gets.

The store, the branches and the ContextBuilder are real. The model that writes the
summary is a fixture that counts how often it is asked.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import re
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
for place in (ROOT, ROOT / "upstream/DeepTutor"):
    if str(place) not in sys.path:
        sys.path.insert(0, str(place))

from deeptutor.services.llm.exceptions import (  # noqa: E402
    LLMAPIError,
    ProviderContextWindowError,
)
from deeptutor.services.session import context_builder  # noqa: E402
from deeptutor.services.session.context_builder import ContextBuilder  # noqa: E402
from deeptutor.services.session.sqlite_store import SQLiteSessionStore  # noqa: E402
from integration import harness_execution, harness_turn  # noqa: E402
from integration.harness_bridge import HarnessError  # noqa: E402
from integration.mastery_history import topic_history  # noqa: E402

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
        self.requests = []
        for fixture in (
            patch.object(ContextBuilder, "_summarize", self.summarize),
            patch.object(context_builder, "count_tokens", lambda text: len(text or "") // 2),
        ):
            fixture.start()
            self.addCleanup(fixture.stop)
        self.run_(self.store.create_session(session_id="s"))

    def run_(self, work):
        return asyncio.run(work)

    async def summarize(self, **request):
        self.asked += 1
        self.requests.append(request)
        return f"第 {self.asked} 次总结", []

    def say(self, question: str, answer: str, system: str | None = None, **place) -> int:
        """One turn, stored with what the model saw."""
        exchange = [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ]

        async def both():
            asked = await self.store.add_message("s", "user", question, **place)
            turn = {"version": 1, "messages": exchange, **({"system": system} if system else {})}
            seen = {"model_turn": turn}
            return await self.store.add_message(
                "s", "assistant", answer, metadata=seen, parent_message_id=asked
            )

        return self.run_(both())

    def import_(self, count: int, answer: str = ANSWER):
        """A long conversation from elsewhere: nothing of it has ever been summarized."""
        rows = [
            {"role": role, "content": f"第 {turn} 个{'问题' if role == 'user' else '回答'}。" + text}
            for turn in range(count)
            for role, text in (("user", ""), ("assistant", answer))
        ]
        self.run_(self.store.import_session("s2", "旧对话", 1.0, 2.0, {}, rows))

    def build_imported(self):
        return self.run_(self.builder.build(session_id="s2", llm_config=self.llm))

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

    def test_a_conversation_longer_than_any_window_is_summarized_in_one_request(self):
        self.import_(400)
        self.assertEqual(self.build_imported().conversation_summary, "第 1 次总结")
        [asked] = self.requests
        self.assertLessEqual(
            context_builder.count_tokens(asked["source_text"]) + asked["summary_budget"], 8000
        )
        self.assertIn("characters left out here", asked["source_text"])
        # The next question finds the summary and asks for no other one.
        self.build_imported()
        self.assertEqual(self.asked, 1)

    def test_short_messages_stay_whole_when_long_ones_are_shortened(self):
        rows = [
            {"role": "user", "content": "以后都用表格回答。"},
            {"role": "assistant", "content": "开头。" + ANSWER * 20 + "结尾。"},
            {"role": "user", "content": "再说说糖酵解。"},
            {"role": "assistant", "content": "开头。" + ANSWER * 40 + "结尾。"},
        ]
        told = context_builder.shortened_transcript(rows, 2000)
        self.assertLessEqual(context_builder.count_tokens(told), 2100)
        for kept in ("User: 以后都用表格回答。", "User: 再说说糖酵解。"):
            self.assertIn(kept, told)
        self.assertEqual((told.count("Assistant: 开头。"), told.count("结尾。")), (2, 2))
        self.assertEqual(
            context_builder.shortened_transcript(rows, 10**6),
            context_builder.format_messages_as_transcript(rows),
        )

    def test_of_thousands_of_messages_the_newest_are_told(self):
        rows = [{"role": "user", "content": f"第{turn}条。" + "酶" * 200} for turn in range(5000)]
        told = context_builder.shortened_transcript(rows, 4000)
        self.assertLessEqual(context_builder.count_tokens(told), 4400)
        self.assertRegex(told, r"^\[\.\.\. \d+ earlier messages left out here")
        self.assertIn("第4999条。", told)
        self.assertNotIn("第0条。", told)

    def test_a_model_that_reads_less_than_its_settings_say_is_asked_with_less(self):
        """However a provider words it, and also below the most that is ever sent at once."""
        self.llm.max_tokens, self.llm.context_window = 16384, 10**6
        self.import_(400)
        for limit, refusal in (
            (60_000, ProviderContextWindowError("maximum context length is 60000 tokens")),
            (60_000, LLMAPIError("prompt is too long: 131072 tokens > 60000 maximum", 400)),
            (20_000, LLMAPIError("Range of input length should be [1, 20000]", 400)),
            (50_000, LLMAPIError("Input is too long for requested model.", 400)),
        ):
            asked = []

            async def narrow(_self, **request):
                asked.append(
                    context_builder.count_tokens(request["source_text"]) + request["summary_budget"]
                )
                if asked[-1] > limit:
                    raise refusal
                return "写成的总结", []

            with self.subTest(refusal=refusal), patch.object(ContextBuilder, "_summarize", narrow):
                self.run_(self.store.update_summary("s2", "", 0))
                self.assertEqual(self.build_imported().conversation_summary, "写成的总结")
                self.assertEqual(len(asked), 2)

    def test_another_failure_is_not_tried_again_with_less(self):
        self.import_(400)
        asked = []

        async def offline(_self, **request):
            asked.append(request)
            raise OSError("offline")

        with patch.object(ContextBuilder, "_summarize", offline):
            self.assertEqual(self.build_imported().conversation_summary, "")
        self.assertEqual(len(asked), 1)

    def test_a_long_conversation_never_holds_up_the_program(self):
        """400 messages without a summary were counted again for each one that was left out."""
        self.import_(200)
        counted = {"characters": 0, "on the event loop": 0}

        def counts(text):
            counted["characters"] += len(text or "")
            if threading.current_thread() is threading.main_thread():
                counted["on the event loop"] += len(text or "")
            return len(text or "") // 2

        with (
            patch.object(ContextBuilder, "_summarize", side_effect=OSError("offline")),
            patch.object(context_builder, "count_tokens", counts),
        ):
            result = self.build_imported()
        self.assertIn("第 199 个回答", result.context_text)
        self.assertLessEqual(result.token_count, result.budget)
        self.assertEqual(counted["on the event loop"], 0)
        self.assertLess(counted["characters"], 12 * 200 * len(ANSWER))

    def test_a_replayed_conversation_that_is_too_long_is_told_as_text(self):
        for turn in range(5):
            self.say(f"第 {turn} 个问题", ANSWER, system="你是老师。")
        self.build()
        self.assertIn("replay_request", self.requests[-1])
        self.say("读完整本书。", WHOLE_BOOK, system="你是老师。")
        self.say("谢谢。", "不客气。", system="你是老师。")
        self.build()
        self.assertNotIn("replay_request", self.requests[-1])
        self.assertIn("读完整本书。", self.requests[-1]["source_text"])

    def test_no_summary_is_written_while_the_model_remembers_the_conversation(self):
        """Every tenth answer waited for one, and it read the whole conversation once more."""
        summarised = []

        def build(remembers):
            async def remembered(count):
                summarised.append(count)
                return remembers

            return self.run_(
                self.builder.build(session_id="s", llm_config=self.llm, remembered=remembered)
            )

        self.say("以后都用表格回答。", ANSWER)
        build(True)
        self.assertEqual(summarised, [], "a short conversation asks nobody")
        for turn in range(30):
            self.say(f"第 {turn} 个问题", ANSWER)
            told = build(True)
            self.assertLessEqual(told.token_count, told.budget)
            self.assertIn(f"第 {turn} 个问题", told.context_text)
        self.assertEqual((self.asked, told.conversation_summary, told.summary_covers), (0, "", 0))
        self.assertEqual(len(told.learner_messages), 31, "what the learner wrote stays complete")

        # A session that begins anew has not seen the first questions.
        told = build(False)
        self.assertEqual((self.asked, told.conversation_summary), (1, "第 1 次总结"))
        self.assertGreater(told.summary_covers, 20)
        for turn in range(30, 60):
            self.say(f"第 {turn} 个问题", ANSWER)
            build(True)
        self.assertEqual((self.asked, summarised[-1]), (1, told.summary_covers))

    def test_a_lesson_inside_a_long_chat_is_summarized_once(self):
        """The view of a lesson kept no summary: every one of its answers waited for a new one."""
        lesson = {"workspaceMode": "mastery_path", "masteryPathId": "enzymes"}
        chat = {"workspaceMode": "", "capability": "chat"}

        def said(turn, snapshot, **place):
            return self.say(
                f"第 {turn} 个问题", ANSWER, metadata={"request_snapshot": snapshot}, **place
            )

        def build(leaf, path="enzymes"):
            view = self.run_(topic_history(self.store, "s", leaf, path))
            self.assertIsNot(view, self.store)
            return self.run_(
                ContextBuilder(view).build(
                    session_id="s", llm_config=self.llm, leaf_message_id=leaf
                )
            )

        for turn in range(30):
            before = said(turn, chat)
        leaf = said(30, lesson)
        first = build(leaf)
        self.assertEqual((self.asked, first.conversation_summary), (1, "第 1 次总结"))
        leaf = said(31, lesson)
        second = build(leaf)
        self.assertEqual((self.asked, second.conversation_summary), (1, "第 1 次总结"))
        self.assertEqual(second.summary_covers, first.summary_covers)
        self.assertIn("第 31 个问题", second.context_text)
        # It is the summary of this lesson, never the one of the whole chat.
        self.assertFalse(self.run_(self.store.get_session("s"))["compressed_summary"])
        self.assertEqual(self.build(leaf).conversation_summary, "第 2 次总结")
        self.assertEqual(build(leaf).conversation_summary, "第 1 次总结")
        for turn in range(32, 62):
            leaf = said(turn, lesson)
        self.assertEqual(build(leaf).conversation_summary, "第 3 次总结")
        # Another course that begins in the same chat hears nothing of this one.
        other = said(62, {**lesson, "masteryPathId": "cells"}, parent_message_id=before)
        self.assertEqual(build(other, "cells").conversation_summary, "第 4 次总结")
        # Neither does a turn that was deleted live on.
        for _ in range(2):
            self.assertEqual(build(leaf).conversation_summary, "第 5 次总结")
        first_answer = self.run_(self.store.get_messages("s"))[1]["id"]
        self.run_(self.store.delete_turn_by_message("s", first_answer))
        self.assertEqual(build(leaf).conversation_summary, "第 6 次总结")

    def test_a_missing_token_table_does_not_make_chinese_look_short(self):
        self.doCleanups()
        with patch.dict(sys.modules, {"tiktoken": None}):
            self.assertGreaterEqual(context_builder.count_tokens("酶" * 3000), 3000)
            self.assertGreaterEqual(context_builder.count_tokens("enzyme " * 1000), 1000)


class WhoRemembersTheConversation(unittest.TestCase):
    """The question to the Host that comes before a summary."""

    BRANCH = {"turn": "next", "path": "b", "parent_turn": "last", "parent_path": "a"}

    def asks(self, capability="chat", workspace="ws", branch=None, answer=None, **metadata):
        host = AsyncMock(side_effect=[answer if answer is not None else {"remembers": True}])
        with (
            patch.dict("os.environ", {"DEEPSTEAM_HARNESS_CORE": "1"}),
            patch.object(harness_execution, "HarnessTransport", lambda _: SimpleNamespace(host=host)),
        ):
            ask = harness_turn.ask_what_the_model_remembers(
                "s", capability, workspace, branch or self.BRANCH, metadata
            )
            if ask is None:
                return None
            said = asyncio.run(ask(12))
        method, path, question = host.await_args.args
        self.assertEqual((method, path), ("POST", "/execution-tasks/remembers"))
        return said, question

    def test_it_names_the_session_in_which_the_answer_is_written(self):
        path = {"mastery_path_id": "enzymes"}
        for surface, bound, capability, metadata in (
            ("chat", None, None, {}),
            ("chat", None, "chat", {}),
            ("chat", "", "chat", {**path, "mastery_mode": False}),
            ("learning", "enzymes", "chat", {**path, "mastery_mode": True}),
            ("learning", "enzymes", "mastery_path", path),
            ("reading", None, "chat", {"reading_material_id": "m"}),
            ("reading", None, "watching", {}),
            ("reading", None, "chat", {"immersive_reading_mode": True}),
        ):
            with self.subTest(capability=capability, metadata=metadata):
                said, question = self.asks(capability, **metadata)
                self.assertIs(said, True)
                interaction = question.pop("interaction")
                self.assertEqual(interaction["native_branch"], self.BRANCH)
                self.assertEqual(interaction["binding_identity"], {"mastery_path": bound})
                self.assertEqual(question.pop("surface"), surface)
                self.assertTrue(question.pop("owner"))
                self.assertEqual(
                    question,
                    {"native_workspace_id": "ws", "conversation_id": "s", "summarised": 12},
                )

    def test_nobody_is_asked_where_the_summary_is_read_or_a_session_begins(self):
        for case in (
            {"capability": "deep_question"},
            {"capability": "deep_research"},
            {"capability": "visualize"},
            {"workspace": ""},
            {"branch": {"turn": "next", "path": "b"}},
            {"branch": {**self.BRANCH, "regenerate": True}},
            {"branch": {**self.BRANCH, "unfinished": True}},
        ):
            with self.subTest(case):
                self.assertIsNone(self.asks(**case))
        with patch.dict("os.environ", {"DEEPSTEAM_HARNESS_CORE": "0"}):
            self.assertIsNone(
                harness_turn.ask_what_the_model_remembers("s", "chat", "ws", self.BRANCH, {})
            )

    def test_a_host_that_does_not_say_so_counts_as_no(self):
        away = HarnessError("host_unavailable", "The model service is temporarily unavailable.", 503)
        for answer in (away, {}, {"remembers": False}, {"remembers": "yes"}):
            with self.subTest(answer=answer):
                self.assertIs(self.asks(answer=answer)[0], False)

    def test_the_host_reads_the_question_under_the_same_names(self):
        host = (ROOT / "integration/harness/execution_tasks.mjs").read_text(encoding="utf-8")
        [names] = re.findall(r"async remembers\(\{(.+?)\}\)", host)
        self.assertEqual(sorted(names.split(", ")), sorted(self.asks()[1]))
        self.assertIn("path === '/execution-tasks/remembers' && method === 'POST'", host)


if __name__ == "__main__":
    unittest.main()
