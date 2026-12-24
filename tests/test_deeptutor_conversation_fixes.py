"""Conversation faults inside DeepTutor that must stay fixed (ADR 0034).

Most fixes come from DeepTutor releases after v1.6.14, the version DeepSteam is
built on; a few are DeepSteam's own. Each test states the outcome a learner
sees, not the helper that produces it.
"""
from __future__ import annotations

import asyncio
import errno
import io
import os
import re
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DEEPTUTOR = ROOT / "upstream" / "DeepTutor"
if str(DEEPTUTOR) not in sys.path:
    sys.path.insert(0, str(DEEPTUTOR))


def chunk(content=None, tool_calls=None, finish_reason: str | None = None) -> SimpleNamespace:
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    choice = SimpleNamespace(delta=delta, finish_reason=finish_reason)
    return SimpleNamespace(choices=[choice], usage=None)


class ModelReplyTests(unittest.TestCase):
    """What a model sends back is read as it was meant."""

    def test_a_draft_inside_the_reasoning_is_not_the_answer(self):
        from deeptutor.utils.json_parser import parse_json_response

        reply = (
            '<think>Draft:\n```json\n{"answer": "draft"}\n```\n</think>\n'
            '```json\n{"answer": "final"}\n```'
        )
        self.assertEqual(parse_json_response(reply), {"answer": "final"})

    def test_a_code_sample_before_the_payload_is_skipped(self):
        from deeptutor.utils.json_parser import parse_json_response

        reply = 'Example:\n```python\nx = {"a": 1}\n```\nResult:\n```json\n{"b": 2}\n```'
        self.assertEqual(parse_json_response(reply), {"b": 2})

    def test_text_sent_as_a_list_of_parts_is_shown(self):
        from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider

        reply = OpenAICompatProvider._parse_chunks(
            [
                chunk([{"type": "text", "text": "Hello"}]),
                chunk([{"type": "text", "text": None}]),
                chunk(", world", finish_reason="stop"),
            ]
        )
        self.assertEqual(reply.content, "Hello, world")

    def test_tool_calls_without_an_index_stay_apart(self):
        from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider

        def call(call_id, name, arguments):
            function = SimpleNamespace(name=name, arguments=arguments)
            return chunk(tool_calls=[SimpleNamespace(id=call_id, index=None, function=function)])

        reply = OpenAICompatProvider._parse_chunks(
            [
                call("a", "search", '{"q":'),
                call(None, None, ' "Paris"}'),
                call("b", "read", '{"p": 2}'),
            ]
        )
        self.assertEqual(
            [(item.name, item.arguments) for item in reply.tool_calls],
            [("search", {"q": "Paris"}), ("read", {"p": 2})],
        )

    def test_an_answer_that_names_the_think_tag_is_not_cut(self):
        from deeptutor.services.llm.utils import clean_thinking_tags

        prose = "Use <think> to start a reasoning block."
        self.assertEqual(clean_thinking_tags(prose), prose)
        self.assertEqual(clean_thinking_tags(f"<think>draft</think>{prose}"), prose)

    def test_formulas_survive_the_repair_of_tool_arguments(self):
        from deeptutor.services.llm.provider_core.tool_arguments import load_tool_arguments

        # Unescaped backslashes, as models often write them.
        broken = r'{"prompt": "矩阵 \begin{pmatrix}1\end{pmatrix} 与 \frac{1}{2}、\theta"}'
        self.assertEqual(
            load_tool_arguments(broken)["prompt"],
            r"矩阵 \begin{pmatrix}1\end{pmatrix} 与 \frac{1}{2}、\theta",
        )
        # Valid JSON keeps its exact meaning, including real line breaks.
        self.assertEqual(load_tool_arguments(r'{"p": "a\nb"}'), {"p": "a\nb"})

    def test_two_tool_calls_with_one_stream_index_stay_two_calls(self):
        from deeptutor.services.llm.provider_core import openai_compat_provider as provider

        buffers: dict = {}
        for call_id, name, arguments in (("a", "search", '{"q":1}'), ("b", "read", '{"p":2}')):
            provider._accumulate_streamed_tool_call(
                buffers,
                {"index": 0, "id": call_id, "function": {"name": name, "arguments": arguments}},
            )
        self.assertEqual(
            [(call["name"], call["arguments"]) for call in buffers.values()],
            [("search", '{"q":1}'), ("read", '{"p":2}')],
        )

    def test_a_generated_title_keeps_its_code_markers(self):
        from deeptutor.services.session._turn_runtime_shared import _sanitize_session_title

        self.assertEqual(_sanitize_session_title("*args and **kwargs"), "*args and **kwargs")
        self.assertEqual(_sanitize_session_title('**Title:** "Glycolysis"'), "Glycolysis")


class ModelRequestTests(unittest.TestCase):
    """A request leaves out what the chosen model is known to reject."""

    def test_reasoning_models_get_no_temperature(self):
        from deeptutor.runtime.agentic.client import build_completion_kwargs

        for binding, model in (("openai", "gpt-5"), ("custom", "o4-mini")):
            with self.subTest(model=model):
                kwargs = build_completion_kwargs(
                    temperature=0.2, model=model, max_tokens=256, binding=binding
                )
                self.assertNotIn("temperature", kwargs)

    def test_a_rejected_response_format_is_recognised(self):
        from deeptutor.services.llm.request_compat import is_response_format_unsupported

        error = ValueError("'json_object' is not supported by this model")
        self.assertTrue(is_response_format_unsupported(error))

    def test_a_missing_package_is_not_reported_as_a_slow_model(self):
        from deeptutor.services.llm.provider_core.base import LLMProvider

        self.assertFalse(LLMProvider._is_transient_error("anthropic is not installed"))
        self.assertTrue(LLMProvider._is_transient_error("stream stalled for 60 seconds"))

    def test_a_follow_up_instruction_keeps_the_pictures(self):
        from deeptutor.agents.loop.agent_loop import AgentLoop

        picture = {"type": "image_url", "image_url": {"url": "data:image/png;base64,YWJj"}}
        messages = [{"role": "user", "content": [{"type": "text", "text": "Solve"}, picture]}]
        AgentLoop._append_loop_instruction(messages, "Continue.")
        self.assertEqual(messages[-1]["content"][1], picture)
        self.assertTrue(messages[-1]["content"][0]["text"].startswith("Solve"))


class SavedDataTests(unittest.TestCase):
    """A busy, damaged or oddly named file never costs the learner their data."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_the_first_start_waits_for_another_process_on_windows(self):
        import deeptutor.services.session.sqlite_store as module

        attempts: list[int] = []

        def locking(_descriptor, mode, _size):
            attempts.append(mode)
            if len(attempts) == 1:
                raise OSError(errno.EDEADLK, "Resource deadlock avoided")

        msvcrt = SimpleNamespace(LK_LOCK=1, LK_UNLCK=0, locking=locking)
        with (
            mock.patch.object(module, "fcntl", None),
            mock.patch.object(module, "msvcrt", msvcrt, create=True),
        ):
            module.SQLiteSessionStore(self.folder / "chat_history.db")
        self.assertEqual(attempts, [1, 1, 0])

    def test_an_attachment_with_a_very_long_name_can_be_opened_again(self):
        from deeptutor.services.storage.attachment_store import LocalDiskAttachmentStore

        store = LocalDiskAttachmentStore(self.folder)
        for filename in ("a" * 240 + ".txt", "讲" * 120 + ".pdf"):
            with self.subTest(length=len(filename)):
                key = {"session_id": "s", "attachment_id": "x" * 32, "filename": filename}
                asyncio.run(store.put(data=b"abc", **key))
                saved = store.resolve_path(**key)
                self.assertEqual(saved.read_bytes(), b"abc")
                self.assertEqual(saved.suffix, Path(filename).suffix)

    def test_a_long_name_fits_the_windows_path_limit(self):
        import deeptutor.services.storage.attachment_store as module

        filename = "Smith 2023 " + "metabolism " * 14 + ".pdf"
        key = {"session_id": "s" * 36, "attachment_id": "x" * 32, "filename": filename}
        store = module.LocalDiskAttachmentStore(self.folder / ("w" * 60))
        with mock.patch.object(module, "os", SimpleNamespace(**{**vars(os), "name": "nt"})):
            asyncio.run(store.put(data=b"abc", **key))
            saved = store.resolve_path(**key)
        self.assertLess(len(str(saved)), 260)
        self.assertEqual((saved.read_bytes(), saved.suffix), (b"abc", ".pdf"))
        # The same upload is still found where names are cut at another length.
        self.assertEqual(store.resolve_path(**key), saved)
        self.assertIsNone(store.resolve_path(**{**key, "filename": "other.pdf"}))

    def test_empty_cells_keep_their_columns(self):
        from deeptutor.utils.document_extractor import _extract_xlsx_ooxml

        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr(
                "xl/worksheets/sheet1.xml",
                '<worksheet><sheetData><row><c r="A1"><v>1</v></c><c r="C1"><v>3</v></c></row>'
                "</sheetData></worksheet>",
            )
        self.assertIn("1\t\t3", _extract_xlsx_ooxml(data.getvalue(), "scores.xlsx"))

    def test_questions_beyond_one_call_are_named_when_they_are_filed(self):
        from deeptutor.tools.question_bank import run_question_bank

        store = mock.Mock(
            find_category_by_name=mock.AsyncMock(return_value={"id": 1, "name": "酶"}),
            link_entries_to_category=mock.AsyncMock(side_effect=lambda ids, *_, **__: len(ids)),
            update_notebook_entry=mock.AsyncMock(return_value=True),
        )
        for request in ({"action": "organize", "category": "酶"}, {"action": "bookmark"}):
            done = asyncio.run(
                run_question_bank(entry_ids=[*range(1, 251), "x"], store=store, **request)
            )
            self.assertIn("200 of 200", done.text)
            self.assertIn("The 50 after 200 were not used", done.text)
            self.assertIn("non-numeric ids: x.", done.text)

    def test_a_long_question_bank_is_read_to_its_end(self):
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore
        from deeptutor.tools.builtin import QuestionBankTool

        store = SQLiteSessionStore(self.folder / "chat.db")

        async def read():
            session = await store.create_session("测验")
            await store.upsert_notebook_entries(
                session["id"],
                [
                    {
                        "question_id": f"q{number}",
                        "question": f"第 {number} 题",
                        "user_answer": "甲",
                        "correct_answer": "乙",
                        "is_correct": False,
                    }
                    for number in range(130)
                ],
            )
            found, request = [], {"action": "list", "filter": "wrong", "limit": 100}
            while True:
                text = (await QuestionBankTool().execute(**request)).content
                found += re.findall(r"第 \d+ 题", text)
                go_on = re.search(r"go on with offset=(\d+)", text)
                if go_on is None:
                    break
                request["offset"] = int(go_on[1])
            request["offset"] = len(found)
            return found, (await QuestionBankTool().execute(**request)).content

        with mock.patch(
            "deeptutor.tools.question_bank._resolve_store", mock.AsyncMock(return_value=store)
        ):
            found, after = asyncio.run(read())
        self.assertEqual(sorted(found), sorted(f"第 {number} 题" for number in range(130)))
        self.assertIn("the last of 130", after)

    def test_an_unreadable_settings_file_is_kept(self):
        from deeptutor.services.config.runtime_settings import RuntimeSettingsService

        service = RuntimeSettingsService(self.folder / "settings", process_env={})
        path = service.path_for("system")
        path.parent.mkdir(parents=True, exist_ok=True)
        broken = b'{"backend_port": 9000,}'
        path.write_bytes(broken)
        service.load_system()
        self.assertEqual(path.read_bytes(), broken)

    def test_a_failed_import_leaves_existing_files_alone(self):
        from deeptutor.knowledge.uploads import UploadBatch

        archive = self.folder / "a.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("new.txt", "new")
            handle.writestr("existing.txt", "replacement")
        raw = self.folder / "raw"
        raw.mkdir()
        (raw / "existing.txt").write_text("original", "utf-8")
        batch = UploadBatch(raw, "llamaindex")
        with archive.open("rb") as content:
            batch.add_archive(content, "a.zip", "", {".txt"})
        self.assertEqual((raw / "existing.txt").read_text("utf-8"), "original")
        batch.undo()
        self.assertEqual([path.name for path in raw.iterdir()], ["existing.txt"])


class RunningTurnTests(unittest.TestCase):
    def test_an_answer_from_another_thread_wakes_the_waiting_turn(self):
        from deeptutor.runtime.stream_bus import StreamBus

        bus = StreamBus()

        async def turn() -> str:
            waiting = asyncio.create_task(bus.wait_for_input("Choose an option"))
            await asyncio.sleep(0.05)
            threading.Thread(target=bus.submit_input, args=("continue",)).start()
            return await asyncio.wait_for(waiting, 5)

        self.assertEqual(asyncio.run(turn()), "continue")


class ModelConnectionPoolTests(unittest.TestCase):
    """Background work on its own event loop leaves the conversation's connection alone."""

    def setUp(self):
        from deeptutor.services.llm import provider_factory

        class Client:
            def __init__(self):
                self.closed_on = []

            async def aclose(self):
                self.closed_on.append(asyncio.get_running_loop())

        self.pool = provider_factory
        built = mock.patch.object(
            provider_factory, "_build_runtime_provider", side_effect=lambda _config: Client()
        )
        built.start()
        self.addCleanup(built.stop)
        self.addCleanup(provider_factory._provider_pool.clear)
        provider_factory._provider_pool.clear()

    def config(self, model):
        from deeptutor.services.llm.config import LLMConfig

        return LLMConfig(model=model, binding="openai", api_key="x", base_url="http://localhost")

    def use_elsewhere(self, model):
        async def use():
            with self.pool.borrow_runtime_provider(self.config(model)):
                await asyncio.sleep(0)

        asyncio.run(use())

    def test_background_work_does_not_close_the_conversations_connection(self):
        async def conversation():
            mine = self.pool.get_runtime_provider(self.config("chat"))
            await asyncio.to_thread(self.use_elsewhere, "background")
            other = self.pool.get_runtime_provider(self.config("title"))
            await asyncio.sleep(0.05)
            self.assertIs(self.pool.get_runtime_provider(self.config("chat")), mine)
            self.assertIs(self.pool.get_runtime_provider(self.config("title")), other)
            self.assertEqual(mine.closed_on, [])

        asyncio.run(conversation())

    def test_a_connection_is_closed_where_it_was_opened(self):
        async def conversation():
            here = asyncio.get_running_loop()
            clients = [self.pool.get_runtime_provider(self.config(name)) for name in ("a", "b")]
            await asyncio.to_thread(self.use_elsewhere, "background")
            await asyncio.sleep(0.05)
            self.assertEqual(clients[0].closed_on, [here])
            await asyncio.to_thread(self.pool.reset_runtime_provider_pool)
            await asyncio.sleep(0.05)
            self.assertEqual(clients[1].closed_on, [here])

        asyncio.run(conversation())


if __name__ == "__main__":
    unittest.main(verbosity=2)
