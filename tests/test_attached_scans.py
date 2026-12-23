"""The text of an attached PDF is read behind the conversation (ADR 0089).

The PDFs and the document reader are real; see ``Files`` for what is replaced.
"""
from __future__ import annotations

import asyncio
import os
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from tests.test_local_documents_in_full import Files

from deeptutor.agents._shared.turn_sources import last_page_in, turn_sources
from deeptutor.core.context import UnifiedContext
from deeptutor.learning import whole_documents
from deeptutor.learning.whole_documents import Progress
from deeptutor.services.session import attachment_parsing, attachment_reading, source_inventory
from deeptutor.services.session.attachment_parsing import reading_state
from deeptutor.services.session.attachment_reading import READING_NOTE
from deeptutor.utils.document_extractor import TOGETHER_NOTICE
from deeptutor.utils.extracted_text import own_text, with_pictures
from integration.shared_document_extraction import PICTURE_PENDING


class Attachments(Files):
    """Attachments that lie in the folder that the reader reads."""

    def setUp(self):
        super().setUp()
        self.engine = "text_only"
        self.parse = mock.Mock(return_value=SimpleNamespace(markdown="another engine read this"))
        service = SimpleNamespace(active_engine=lambda: self.engine, parse=self.parse)
        path_of = lambda _session, record: str(record.get("filename") or "")  # noqa: E731
        for patch in (
            mock.patch.object(attachment_reading, "attachment_file", path_of),
            mock.patch.object(source_inventory, "attachment_file", path_of),
            mock.patch.object(attachment_reading, "get_parse_service", lambda: service),
            mock.patch.object(attachment_parsing, "get_parse_service", lambda: service),
            mock.patch.dict(os.environ, {"DEEPSTEAM_HARNESS_CORE": "1"}),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.events: list[tuple[str, str, Progress | None]] = []
        #: The reader answers one request after each word about its progress.
        self.step_by_step = False

    def scan(self, name: str = "扫描.pdf", pages: int = 5) -> dict:
        self.pdf(name, pages, blank=tuple(range(1, pages + 1)))
        self.scans[name] = bool
        return {"id": f"id-{name}", "type": "file", "filename": name, "mime_type": "application/pdf"}

    async def parsed(self, *records: dict, **options):
        store = SimpleNamespace(resolve_path=lambda **row: self.root / row["filename"])
        return await attachment_parsing.parse_chat_pdf_attachments(
            records,
            attachment_store=store,
            session_id="s1",
            document_texts=[],
            on_progress=self.heard,
            **options,
        )

    def heard(self, key, phase, _text, read):
        self.events.append((key, phase, read))
        if self.step_by_step:
            self.tickets.release()

    def attach(self, *records: dict, **options):
        return asyncio.run(self.parsed(*records, **options))

    def in_a_hurry(self, *, wait: float = 60.0, first: float = 0.0):
        """Whoever cannot have all of a file goes on with its first pages at once."""
        return mock.patch.multiple(
            attachment_reading, WAIT_SECONDS=wait, FIRST_PAGES_SECONDS=first, _ASK_SECONDS=0.01
        )

    def time_is_up(self, *, after: int):
        """The wait is over when *after* pages are there, however slow this computer is."""

        def monotonic() -> float:
            read = [row.units_read for *_, row in self.events if row]
            return 1000.0 if read and max(read) >= after else 0.0

        clock = SimpleNamespace(monotonic=monotonic)
        return mock.patch.multiple(attachment_reading, time=clock, _ASK_SECONDS=0.01)

    def pages(self, text: str) -> list[int]:
        lines = text.splitlines()
        return [int(line.split()[2]) for line in lines if line.startswith("--- Page ")]


class AMessageWithAScan(Attachments):
    def test_a_short_one_is_waited_for_while_its_pages_count_along(self):
        self.tickets, self.step_by_step = threading.Semaphore(0), True
        [record], [context] = self.attach(self.scan(pages=8))
        self.assertEqual(self.pages(record["extracted_text"]), list(range(1, 9)))
        self.assertEqual(record["extracted_text"].count("picture "), 8)
        self.assertNotIn(READING_NOTE, record)
        self.assertTrue(context.startswith("[File: 扫描.pdf]\n--- Page 1 ---\npicture "))
        self.parse.assert_not_called()

        phases = [phase for _, phase, _ in self.events]
        self.assertEqual(set(phases[:-1]), {"parsing"})
        self.assertEqual(phases[-1], "completed")
        counted = [(read.state, read.units_read, read.recognized) for *_, read in self.events]
        self.assertEqual(counted, [
            ("reading", 0, False), ("reading", 0, True), ("reading", 1, True), ("reading", 4, True),
            ("reading", 7, True), ("ready", 8, False), ("ready", 8, False)])

    def test_a_long_one_answers_with_its_first_pages_and_is_read_on(self):
        self.tickets = threading.Semaphore(4)  # A look, one page, three and three.
        with self.time_is_up(after=7):
            [record], [context] = self.attach(self.scan(pages=30))
        self.assertEqual(self.pages(record["extracted_text"]), list(range(1, 8)))
        self.assertIn("the first 7 of 30 pages are there", record[READING_NOTE])
        self.assertIn(f"({record[READING_NOTE]})", context)
        self.assertNotIn("extraction_error", record)
        self.assertEqual(self.events[-1][1], "partial")

        self.tickets.release(100)
        whole_documents.wait_until_read()
        by_now = asyncio.run(attachment_reading.text_by_now("s1", record))
        self.assertEqual((self.pages(by_now.text), by_now.note), (list(range(1, 31)), ""))

    def test_nothing_to_read_yet_is_no_failure(self):
        self.tickets = threading.Semaphore(1)
        with self.time_is_up(after=0):
            [record], [context] = self.attach(self.scan())
        self.assertEqual((record["extracted_text"], self.events[-1][1]), ("", "partial"))
        self.assertIn("has no text yet", record[READING_NOTE])
        self.assertNotIn("extraction_error", record)
        self.assertNotIn("could not be read", context)

    def test_the_learner_may_end_the_wait(self):
        self.tickets = threading.Semaphore(2)

        async def turn():
            waiting = asyncio.create_task(self.parsed(self.scan(pages=12)))
            while not any(read and read.units_read for *_, read in self.events):
                await asyncio.sleep(0.01)
            self.assertTrue(attachment_reading.answer_now("s1"))
            self.assertFalse(attachment_reading.answer_now("another conversation"))
            return await waiting

        [record], _ = asyncio.run(turn())
        self.assertEqual(self.pages(record["extracted_text"]), [1])
        self.assertFalse(attachment_reading.answer_now("s1"))

    def test_the_button_ends_the_wait_of_a_conversation_of_this_learner(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from deeptutor.api.routers import sessions

        turns: dict[str, list] = {}
        store = SimpleNamespace(list_active_turns=mock.AsyncMock(side_effect=lambda key: turns.get(key, [])))
        app = FastAPI()
        app.include_router(sessions.router, prefix="/api/sessions")
        self.tickets, answers = threading.Semaphore(2), []
        scan = self.scan(pages=12)
        with mock.patch.object(sessions, "get_session_store", lambda: store), TestClient(app) as client:
            def ended(session: str) -> bool:
                return client.post(f"/api/sessions/{session}/answer-now").json()["ended"]

            turn = threading.Thread(target=lambda: answers.append(self.attach(scan)))
            turn.start()
            while not any(read and read.units_read for *_, read in self.events):
                time.sleep(0.01)
            self.assertFalse(ended("s1"))  # Somebody else's: it is not in this learner's store.
            turns.update(s1=[{"id": "t1"}], s2=[{"id": "t2"}])
            self.assertFalse(ended("s2"))  # It is answering and does not wait for a file.
            self.assertTrue(ended("s1"))
            turn.join(20)
            self.assertFalse(ended("s1"))
        self.assertEqual(self.pages(answers[0][0][0]["extracted_text"]), [1])

    def test_the_pages_that_a_question_names_are_enough(self):
        self.tickets = threading.Semaphore(3)
        began = time.monotonic()
        [record], _ = self.attach(self.scan(pages=30), request="第 3 页的图说明了什么？")
        self.assertEqual(self.pages(record["extracted_text"]), [1, 2, 3, 4])
        self.assertLess(time.monotonic() - began, 20)
        self.assertEqual(self.events[-1][1], "completed")  # Nothing is missing for this answer.
        self.assertIn("still being read", record["reading_note"])  # The next one may need more.

    def test_several_files_are_read_together(self):
        records, _ = self.attach(self.scan("甲.pdf", 4), self.scan("乙.pdf", 4))
        self.assertEqual([self.pages(row["extracted_text"]) for row in records], [[1, 2, 3, 4]] * 2)

    def test_the_text_of_an_upload_with_a_text_layer_is_all_there(self):
        self.pdf("讲义.pdf", 60)
        [record], _ = self.attach({"id": "a1", "filename": "讲义.pdf"})
        self.assertEqual(self.pages(record["extracted_text"]), list(range(1, 61)))
        self.assertIn("line 9 of page 60 explains topic60", record["extracted_text"])
        self.assertFalse(self.events[-1][2].recognized)

    def test_a_text_longer_than_a_message_says_that_it_was_cut(self):
        self.pdf("讲义.pdf", 6)
        limits = SimpleNamespace(max_chars_per_doc=900, max_chars_total=1_200)
        with mock.patch.object(attachment_parsing, "get_chat_attachment_limits", lambda: limits):
            records, _ = self.attach(*({"id": key, "filename": "讲义.pdf"} for key in ("a1", "a2", "a3")))
        self.assertIn("chars total)", records[0]["extracted_text"])
        self.assertLess(len(records[1]["extracted_text"]), 400)
        self.assertEqual(own_text(records[2]["extracted_text"]), "")
        # Whoever opens the sources of a turn finds each of them whole, also the
        # one that had no room, and then there is nothing to warn about.
        self.assertEqual([reading_state(row)[0] for row in records], ["partial", "partial", "failed"])
        self.assertEqual(reading_state(records[2])[1], TOGETHER_NOTICE)
        for row in records:
            self.assertIsNone(reading_state(row, reads_on=attachment_reading.rest_is_readable("s1", row)))
            whole = asyncio.run(attachment_reading.to_the_end(row["extracted_text"], "讲义.pdf", "讲义.pdf"))
            self.assertEqual(self.pages(whole), [1, 2, 3, 4, 5, 6])


class HowLongAMessageWaits(unittest.TestCase):
    def worth(self, spent, *rows, last_page=None, first_pages_do=True):
        rows = [Progress(state, units_read=read, unit_count=count, seconds_left=left)
                for state, read, count, left in rows]
        return attachment_reading._is_worth_waiting(rows, spent, last_page, first_pages_do)

    def test_for_what_can_be_read_soon(self):
        self.assertTrue(self.worth(100, ("reading", 20, 40, 90)))
        self.assertFalse(self.worth(100, ("ready", 40, 40, None)))
        self.assertFalse(self.worth(100, ("failed", 0, 0, None)))

    def test_for_the_first_pages_of_a_long_one(self):
        self.assertTrue(self.worth(5, ("reading", 1, 300, 900)))
        self.assertFalse(self.worth(31, ("reading", 8, 300, 900)))
        self.assertTrue(self.worth(31, ("reading", 1, 300, 900)), "a slow computer has not got them yet")
        self.assertFalse(self.worth(301, ("reading", 1, 300, 900)))

    def test_a_quiz_and_a_report_need_as_much_as_they_can_get(self):
        self.assertTrue(self.worth(31, ("reading", 8, 300, 900), first_pages_do=False))
        self.assertFalse(self.worth(301, ("reading", 80, 300, 900), first_pages_do=False))

    def test_files_are_read_one_after_another(self):
        self.assertFalse(self.worth(60, ("reading", 20, 80, 150), ("reading", 20, 80, 150)))
        self.assertTrue(self.worth(60, ("reading", 20, 80, 100), ("reading", 20, 80, 100)))

    def test_for_the_pages_that_were_asked_for(self):
        self.assertFalse(self.worth(5, ("reading", 14, 40, 60), last_page=14))
        self.assertTrue(self.worth(5, ("reading", 13, 40, 60), last_page=14))
        for request, last in (("第 3 页讲了什么", 3), ("pages 12-14 please", 14), ("第 3 页和第 9 页", 9),
                              ("第三章讲了什么", None), ("第 12 页以后", None), ("总结一下", None),
                              ("第二章和第 5 页", None)):
            with self.subTest(request):
                self.assertEqual(last_page_in(request), last)


class WhatCannotBeRead(Attachments):
    def test_a_password_is_named_and_nobody_waits(self):
        import pymupdf

        with pymupdf.open(self.pdf("open.pdf", 3)) as document:
            document.save(self.root / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256,
                          user_pw="secret", owner_pw="owner")
        [record], [context] = self.attach({"id": "a1", "filename": "locked.pdf"})
        self.assertIn("password", record["extraction_error"])
        self.assertIn("could not be read", context)
        self.assertEqual(reading_state(record)[0], "failed")
        self.assertEqual(self.events[-1][2].error, "workspace_document_locked")
        self.assertNotIn(READING_NOTE, record)
        self.parse.assert_not_called()

    def test_the_text_of_the_quick_look_serves_when_the_reader_fails(self):
        self.pdf("讲义.pdf", 3)
        with mock.patch.object(attachment_reading, "reading_progress",
                               mock.AsyncMock(return_value=Progress("failed", error="x"))):
            [record], [context] = self.attach(
                {"id": "a1", "filename": "讲义.pdf", "extracted_text": "--- Page 1 ---\nKm\n"})
        self.assertEqual((record["extracted_text"], self.events[-1][1]), ("--- Page 1 ---\nKm", "fallback"))
        self.assertIn("Km", context)
        # The page lines of a scan are no text.
        with mock.patch.object(attachment_reading, "reading_progress",
                               mock.AsyncMock(return_value=Progress("failed", error="x"))):
            [record], _ = self.attach(
                {"id": "a1", "filename": "讲义.pdf", "extracted_text": "--- Page 1 ---\n[图片 1: image1.png]\n"})
        self.assertEqual((record["extracted_text"], reading_state(record)[0]), ("", "failed"))

    def test_another_engine_reads_its_files_itself(self):
        self.engine = "mineru"
        [record], _ = self.attach(self.scan())
        self.parse.assert_called_once()
        self.assertEqual(record["extracted_text"], "another engine read this")

    def test_a_picture_without_recognized_text_says_how_to_look_at_it(self):
        self.pdf("图.pdf", 3, blank=(2,))
        [record], _ = self.attach({"id": "a1", "filename": "图.pdf"})
        self.assertIn(f"--- Page 2 ---\n{PICTURE_PENDING}", record["extracted_text"])


class TheMessagesAfterIt(Attachments):
    def inventory(self, *, sent=(), earlier=()):
        class Store:
            async def get_messages(self, _session_id):
                return [{"id": 1, "role": "user", "content": "", "attachments": list(earlier), "metadata": {}}]

        return asyncio.run(source_inventory.build_inventory(
            Store(), session_id="s1", leaf_message_id=None, current_turn_ordinal=2,
            fresh_attachment_records=sent, fresh_notebook_records=[], fresh_book_context_text="",
            fresh_book_references=[], fresh_history_session_ids=[], fresh_question_entry_ids=[]))

    def first_message(self, pages=30):
        self.tickets = threading.Semaphore(3)
        with self.time_is_up(after=4):
            [record], _ = self.attach(self.scan(pages=pages))
        return record

    def test_the_model_hears_which_part_is_there(self):
        manifest, texts = source_inventory.render_manifest(self.inventory(sent=[self.first_message()]))
        header, row = manifest.split("\n\n", 1)
        self.assertIn("open that page of `file` with the file tools", header)
        self.assertIn("note: still being read on this computer; the first 4 of 30 pages are there", row)
        self.assertIn("preview: '--- Page 1 ---", row)
        self.assertEqual(self.pages(texts["at-id-扫描.pdf"]), [1, 2, 3, 4])

    def test_they_have_what_was_read_since(self):
        record = self.first_message()
        self.tickets.release(2)
        while len(self.answers) < 5:
            time.sleep(0.01)
        manifest, texts = source_inventory.render_manifest(self.inventory(earlier=[record]))
        self.assertGreaterEqual(len(self.pages(texts["at-id-扫描.pdf"])), 7)
        self.assertIn("still being read", manifest)

        self.tickets.release(100)
        whole_documents.wait_until_read()
        manifest, texts = source_inventory.render_manifest(self.inventory(earlier=[record]))
        self.assertEqual(self.pages(texts["at-id-扫描.pdf"]), list(range(1, 31)))
        self.assertNotIn("still being read", manifest)

    def test_a_turn_that_ended_before_the_reading_is_caught_up_on(self):
        record = {**self.scan(), "extracted_text": "--- Page 1 ---\n[图片 1: image1.png]"}
        attachment_reading.mark_unread("s1", [record, note := {"filename": "a.txt"}])
        self.assertIn(READING_NOTE, record)
        self.assertNotIn(READING_NOTE, note)
        _, texts = source_inventory.render_manifest(self.inventory(earlier=[record]))
        self.assertEqual(texts, {}, "page lines are no text")
        whole_documents.wait_until_read()
        _, texts = source_inventory.render_manifest(self.inventory(earlier=[record]))
        text = texts["at-id-扫描.pdf"]
        self.assertEqual(self.pages(text), [1, 2, 3, 4, 5])
        self.assertRegex(text, r"--- Page 1 ---\npicture \w+\n\[图片 1: image1.png\]\n\n--- Page 2 ---")

    def test_a_file_that_is_gone_since_leaves_what_was_read(self):
        record = self.first_message()
        self.tickets.release(100)
        whole_documents.wait_until_read()
        self.forget()
        (self.root / "扫描.pdf").unlink()
        _, texts = source_inventory.render_manifest(self.inventory(earlier=[record]))
        self.assertEqual(self.pages(texts["at-id-扫描.pdf"]), [1, 2, 3, 4])

    def sources(self, inventory, message, turn=2, **given):
        _, texts = source_inventory.render_manifest(inventory)
        context = UnifiedContext(user_message=message, language="zh", metadata={
            "source_index": texts, "source_entries": source_inventory.source_entries(inventory, turn)})
        return asyncio.run(turn_sources(context, **given))

    def test_five_more_questions_wait_for_the_rest_of_the_scan(self):
        record = self.first_message()
        inventory = self.inventory(earlier=[record])
        self.tickets.release(100)
        [source] = self.sources(inventory, "再出 5 道题").main
        self.assertEqual((self.pages(source.text), source.note), ([], ""))
        self.assertEqual(source.text.count("[locator="), 30)

    def test_a_message_does_not_wait_twice_for_its_own_file(self):
        sources = self.sources(self.inventory(sent=[self.first_message()]), "根据附件出 5 道题")
        self.assertEqual(self.pages(sources.main[0].text), [1, 2, 3, 4])
        self.assertIn("这次只读到一部分：还在读后面的内容", sources.notice())

    def test_the_same_scan_sent_again_is_one_source_though_more_of_it_is_there(self):
        record = self.first_message()
        self.tickets.release(100)
        whole_documents.wait_until_read()
        [again], _ = self.attach({"id": "again", "filename": record["filename"]})
        inventory = self.inventory(sent=[again], earlier=[{**record, READING_NOTE: ""}])
        [source] = self.sources(inventory, "确认大纲", goes_on=True).main
        self.assertEqual((source.id, len(self.pages(source.text))), ("at-again", 30))


class WhatStandsAroundAText(unittest.TestCase):
    def test_a_remark_about_the_file_is_no_part_of_its_last_page(self):
        text = "--- Page 1 ---\nKm\n\n--- Page 2 ---\nVmax"
        for note in ("\n\n[Document reading notes]\n- Page 2 is a picture.\n- Look at it.",
                     "\n\n[Embedded image locations in original PDF]\n--- Page 2 ---\n[图片 1: image1.png]",
                     "\n[本文件还有 3 张图片因数量/大小上限未随消息提供]",
                     "\n[本文件内嵌 2 张图片，已作为图片附件随本条消息提供，编号与本文件文本中的 [图片 N] 标记对应]"):
            with self.subTest(note[:30]):
                self.assertEqual(own_text(text + note).rstrip(), text)

    def test_lines_and_marks_alone_are_no_text(self):
        for text in ("", "--- Page 1 ---\n\n--- Page 2 ---", "--- Page 1 ---\n[图片 1: image1.png]",
                     f"--- Page 1 ---\n{PICTURE_PENDING}\n\n--- Slide 2 ---\n{PICTURE_PENDING}"):
            with self.subTest(text[:40]):
                self.assertEqual(own_text(text), "")
        half = f"--- Page 1 ---\nKm\n\n--- Page 2 ---\n{PICTURE_PENDING}"
        self.assertEqual(own_text(half), "--- Page 1 ---\nKm\n\n--- Page 2 ---\n")

    def test_a_picture_is_named_on_its_page(self):
        quick = "--- Page 1 ---\nKm\n[图片 1: image1.png]\n\n--- Page 2 ---\n[图片 2: image2.png]\n[图片 3: image3.png]"
        read = "--- Page 1 ---\nKm\n\n--- Page 2 ---\n识别出的文字\n\n[Document reading notes]\n- one note"
        self.assertEqual(
            with_pictures(read, quick),
            "--- Page 1 ---\nKm\n[图片 1: image1.png]\n\n"
            "--- Page 2 ---\n识别出的文字\n[图片 2: image2.png]\n[图片 3: image3.png]\n\n"
            "[Document reading notes]\n- one note")
        self.assertEqual(with_pictures(with_pictures(read, quick), quick), with_pictures(read, quick))
        self.assertEqual(with_pictures("# Another engine\nKm", quick), "# Another engine\nKm")


if __name__ == "__main__":
    unittest.main()
