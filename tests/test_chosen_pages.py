"""Pages that a message brings along from the reading library (ADR 0089).

The library, its PDFs and the document reader are real; see ``Library`` for what
is replaced. The reader runs in the thread that asks it, one request at a time.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from tests.test_local_documents_in_full import recognizer
from tests.test_reading_library_as_material import Library

from deeptutor.agents._shared.turn_sources import turn_sources
from deeptutor.core.context import UnifiedContext
from deeptutor.learning import whole_documents, workspace_sources
from deeptutor.reading import chosen_pages, pdf_on_demand, references
from deeptutor.reading.models import OutlineEntry, UnitReference
from deeptutor.services.session import attachment_reading, source_inventory
from deeptutor.services.session._turn_runtime_shared import _reading_sections_context
from scripts import workspace_document_reader as reader


class Chosen(Library):
    def setUp(self):
        super().setUp()
        self.requests: list[dict] = []
        #: Which pages the program that recognizes text has looked at.
        self.recognized: list[int] = []
        #: How many requests the reader may still answer; no limit without it.
        self.tickets: threading.Semaphore | None = None
        self.fails = False
        self.scanned = False
        self.events: list[tuple] = []

        async def managed(root, path, action='read', **request):
            if self.tickets is not None:
                await asyncio.to_thread(self.tickets.acquire)
            self.requests.append(request)
            if self.fails:
                return {'ok': False, 'error': {'code': 'CORRUPT_DOCUMENT'}}
            answer = reader.handle_request(
                {'root': str(root), 'path': path, 'action': action, 'ocr': 'auto', **request})
            self.recognized += [row['locator']['page'] for row in answer['units'] if row['extraction'] == 'ocr']
            return answer

        def release():
            if self.tickets is not None:
                self.tickets.release(1_000)
            chosen_pages.wait_until_read()

        chosen_pages._readings.clear()
        self.addCleanup(release)
        for patch in (mock.patch('integration.workspace_documents.read_managed_document', managed),
                      mock.patch.object(references, 'ReadingStore', self.store_of_this_learner()),
                      mock.patch.object(workspace_sources, '_trusted_workspace_id', lambda: ''),
                      mock.patch.object(reader.Document, 'is_picture', lambda *_: self.scanned),
                      mock.patch.object(reader, 'OCR_RENDER_PIXELS', 64),
                      mock.patch.dict(sys.modules, {'rapidocr': recognizer(self.root / '.recognizer')}),
                      mock.patch.dict(os.environ, {'DEEPSTEAM_HARNESS_CORE': '1'})):
            patch.start()
            self.addCleanup(patch.stop)

    def store_of_this_learner(self):
        store = self.stores['']
        return mock.Mock(side_effect=lambda *_: store, _unit_file=type(store)._unit_file)

    def scan(self, pages: int, name='扫描.pdf') -> str:
        self.scanned = True
        return self.pdf(name, pages, drawn=tuple(range(1, pages + 1)))

    @staticmethod
    def choice(material_id: str, *pages: int, revision: int = 1) -> dict:
        return {'material_id': material_id, 'revision': revision, 'locators': list(pages)}

    async def wait(self, *choices: dict, **options):
        await attachment_reading.read_chosen_pages(
            list(choices), session_id='s1', on_progress=lambda *event: self.events.append(event), **options)

    def bring(self, *choices: dict, **options):
        """What a message with these pages does before its answer begins."""
        self.events.clear()
        asyncio.run(self.wait(*choices, **options))

    def sources(self, *choices: dict, language='zh'):
        return references.resolve_reading_sources(list(choices), language=language)

    def inventory(self, *choices: dict, earlier: tuple[dict, ...] = ()):
        """The sources of a message with *choices*, after another one with *earlier*."""
        store = SimpleNamespace(get_messages=mock.AsyncMock(return_value=[
            {'id': 1, 'role': 'user', 'metadata': {'request_snapshot': {'readingReferences': list(earlier)}}}]))
        return asyncio.run(source_inventory.build_inventory(
            store, session_id='s1', leaf_message_id=None, current_turn_ordinal=2,
            fresh_attachment_records=[], fresh_notebook_records=[], fresh_book_context_text='',
            fresh_book_references=[], fresh_history_session_ids=[], fresh_question_entry_ids=[],
            fresh_reading_references=list(choices), language='zh'))

    def pages(self, text: str) -> list[int]:
        return [int(line.split()[2]) for line in text.splitlines() if line.startswith('--- Page ')]


class ReadTogether(Chosen):
    def test_a_chapter_takes_one_request(self):
        """Each page used to take a process of its own: 26 seconds for 24 of them."""
        material_id = self.pdf(pages=30)
        self.bring(self.choice(material_id, *range(3, 27)))
        self.assertEqual([(row['start_unit'], row['max_units']) for row in self.requests], [(3, 24)])
        [source] = self.sources(self.choice(material_id, *range(3, 27)))
        self.assertEqual(self.pages(source.full_text), list(range(3, 27)))
        self.assertIn('Km of enzyme26 is explained here.', source.full_text)

    def test_what_lies_far_apart_takes_one_each(self):
        material_id = self.pdf(pages=60)
        self.bring(self.choice(material_id, 2, 5, 40, 41))
        self.assertEqual([(row['start_unit'], row['max_units']) for row in self.requests], [(2, 4), (40, 2)])
        [source] = self.sources(self.choice(material_id, 41, 40, 5, 2))
        self.assertEqual(self.pages(source.full_text), [2, 5, 40, 41])

    def test_of_a_scan_only_the_chosen_pages_are_recognized(self):
        material_id = self.scan(12)
        self.bring(self.choice(material_id, 4, 5, 6, 9))
        self.assertEqual(self.recognized, [4, 5, 6, 9])
        [source] = self.sources(self.choice(material_id, 4, 5, 6, 9))
        self.assertEqual((source.full_text.count('picture '), source.note), (4, ''))

    def test_the_learner_sees_them_like_an_attached_file(self):
        material_id = self.scan(12)
        self.tickets = threading.Semaphore(0)

        def heard(*event):
            self.events.append(event)
            self.tickets.release()

        asyncio.run(attachment_reading.read_chosen_pages(
            [self.choice(material_id, 4, 5, 6, 9)], session_id='s1', on_progress=heard))
        self.assertEqual({(event[0], event[4]) for event in self.events}, {(material_id, '扫描')})
        self.assertEqual([event[1] for event in self.events][-1], 'completed')
        counted = [(row.state, row.units_read, row.unit_count) for *_, row, _ in self.events]
        self.assertEqual(list(dict.fromkeys(counted)),
                         [('reading', 0, 4), ('reading', 1, 4), ('reading', 3, 4), ('ready', 4, 4)])

    def test_pages_that_were_read_before_say_nothing(self):
        material_id = self.pdf(pages=9)
        self.bring(self.choice(material_id, 1, 2))
        self.requests.clear()
        self.bring(self.choice(material_id, 2, 1))
        self.assertEqual((self.requests, self.events), ([], []))

    def test_what_was_recognized_for_a_course_is_taken_over(self):
        material_id = self.scan(5)
        self.ground(self.source(material_id), max_chars=60_000, whole=True, library=True, wait=30.0)
        whole_documents.wait_until_read()
        self.requests.clear()
        self.bring(self.choice(material_id, 2, 4))
        self.assertEqual(self.requests, [])
        [source] = self.sources(self.choice(material_id, 2, 4))
        self.assertEqual(self.pages(source.full_text), [2, 4])

    def test_another_message_adds_its_pages_to_the_reading(self):
        material_id = self.pdf(pages=60)
        self.tickets = threading.Semaphore(0)
        with mock.patch.multiple(attachment_reading, WAIT_SECONDS=0.0):
            self.bring(self.choice(material_id, 3))
            self.bring(self.choice(material_id, 40))
        self.tickets.release(10)
        chosen_pages.wait_until_read()
        self.assertEqual([row['start_unit'] for row in self.requests], [3, 40])
        self.assertEqual(chosen_pages._readings, {})


class TheAppGoesOn(Chosen):
    def test_other_requests_are_answered_meanwhile(self):
        material_id = self.scan(3)
        self.tickets = threading.Semaphore(0)

        async def turn():
            waits = asyncio.create_task(self.wait(self.choice(material_id, 1, 2, 3)))
            slowest, before = 0.0, time.monotonic()
            for _ in range(20):
                await asyncio.sleep(0.01)
                slowest, before = max(slowest, time.monotonic() - before), time.monotonic()
            self.assertFalse(waits.done())
            self.tickets.release(100)
            await waits
            return slowest

        self.assertLess(asyncio.run(turn()), 5.0)

    def test_nothing_is_read_while_the_sources_are_put_together(self):
        """There the pages were read on the event loop."""
        material_id = self.pdf(pages=9)
        with mock.patch.object(pdf_on_demand, 'read_page', side_effect=AssertionError('read again')):
            [entry] = self.inventory(self.choice(material_id, 2, 3)).entries
        self.assertEqual((entry.full_text, self.requests), ('', []))
        self.assertIn('第 2–3 页', entry.label)

    def test_the_learner_may_go_on_with_what_is_there(self):
        material_id = self.scan(9)
        self.tickets = threading.Semaphore(2)  # A look and one page.

        def heard(*event):
            self.events.append(event)
            if event[3].units_read:
                attachment_reading.answer_now('s1')

        choice = self.choice(material_id, 2, 3, 4, 5)
        asyncio.run(attachment_reading.read_chosen_pages([choice], session_id='s1', on_progress=heard))
        self.assertEqual(self.events[-1][1], 'partial')
        [entry] = self.inventory(choice).entries
        self.assertEqual(self.pages(entry.full_text), [2])
        self.assertEqual(entry.availability_note,
                         'still being read on this computer; pages 3–5 without text so far')

        self.tickets.release(100)
        chosen_pages.wait_until_read()
        [entry] = self.inventory(earlier=(choice,)).entries
        self.assertEqual((self.pages(entry.full_text), entry.availability_note), ([2, 3, 4, 5], ''))
        self.assertFalse(entry.fresh)

    def test_what_the_app_was_closed_over_is_read_behind_a_later_message(self):
        material_id = self.pdf(pages=9)
        self.assertEqual(self.inventory(earlier=(self.choice(material_id, 2),)).entries[0].full_text, '')
        chosen_pages.wait_until_read()
        [entry] = self.inventory(earlier=(self.choice(material_id, 2),)).entries
        self.assertEqual(self.pages(entry.full_text), [2])

    def test_a_failure_is_told_and_tried_again_only_when_the_pages_are_chosen_again(self):
        material_id, self.fails = self.pdf(pages=9), True
        choice = self.choice(material_id, 2)
        self.bring(choice)
        self.assertEqual((self.events[-1][1], self.events[-1][3].error), ('failed', 'workspace_document_damaged'))
        [entry] = self.inventory(choice).entries
        self.assertEqual(entry.availability_note, 'not all of it could be read; page 2 without text so far')
        self.fails = False
        self.requests.clear()
        self.inventory(earlier=(choice,))
        chosen_pages.wait_until_read()
        self.assertEqual(self.requests, [])
        self.bring(choice)
        self.assertEqual(self.events[-1][1], 'completed')

    def test_a_page_that_the_reader_has_opened_keeps_its_pictures(self):
        material_id = self.pdf(pages=9)
        self.tickets = threading.Semaphore(0)
        with mock.patch.multiple(attachment_reading, WAIT_SECONDS=0.0):
            self.bring(self.choice(material_id, 2))
        store = self.stores['']
        opened = store._unit_file(store._dir(material_id), 2)
        opened.parent.mkdir(exist_ok=True)
        opened.write_text('Km\n[图片 1: original-page-2.png]', encoding='utf-8')
        self.tickets.release(10)
        chosen_pages.wait_until_read()
        self.assertIn('original-page-2.png', opened.read_text(encoding='utf-8'))
        self.assertEqual(self.sources(self.choice(material_id, 2))[0].full_text, '--- Page 2 ---\nKm')


class OneSourceForADocument(Chosen):
    def test_it_goes_by_the_name_of_the_document_and_the_pages(self):
        material_id = self.pdf(pages=9)
        self.bring(self.choice(material_id, 3, 4, 5, 8))
        [source] = self.sources(self.choice(material_id, 8, 3, 5, 4))
        self.assertEqual((source.name, source.place), ('酶动力学', '第 3–5、8 页'))
        self.assertTrue(source.full_text.startswith('--- Page 3 ---\nChapter 3\n'))
        self.assertNotIn(material_id, source.full_text)
        [same] = self.sources(self.choice(material_id, 3, 4, 5, 8), language='en')
        self.assertEqual((same.source_id, same.place), (source.source_id, 'pages 3–5, 8'))
        [other] = self.sources(self.choice(material_id, 3))
        self.assertNotEqual(other.source_id, source.source_id)

    def test_the_model_and_the_page_hear_which_part_it_is(self):
        material_id = self.pdf(pages=9)
        self.bring(self.choice(material_id, 3, 4))
        inventory = self.inventory(self.choice(material_id, 3, 4))
        manifest, index = source_inventory.render_manifest(inventory)
        [(source_id, text)] = index.items()
        self.assertIn(f"- id={source_id}  type=reading  name='酶动力学'  part: 第 3–4 页\n", manifest)
        self.assertEqual(self.pages(text), [3, 4])
        self.assertEqual(inventory.entries[0].label, '酶动力学 · 第 3–4 页')

    def test_a_question_names_the_page_of_the_document(self):
        """It said "Scan — Page 7", as if that were a document."""
        material_id = self.pdf(pages=9)
        self.bring(self.choice(material_id, 7, 8))
        inventory = self.inventory(self.choice(material_id, 7, 8))
        _, index = source_inventory.render_manifest(inventory)
        context = UnifiedContext(user_message='就这几页出题', language='zh', metadata={
            'source_index': index, 'source_entries': source_inventory.source_entries(inventory, 2)})
        sources = asyncio.run(turn_sources(context))
        [passage] = [row for row in sources._passages.values() if 'enzyme8' in row.text]
        self.assertEqual(sources.where(passage), '《酶动力学》第 8 页')
        # A plan that heard only the name took these two pages for the whole book.
        self.assertIn(f'## 《酶动力学》第 7–8 页（共 {len(index[passage.source.id]):,} 字）', sources.plan())

    def test_a_page_without_words_is_named(self):
        material_id = self.pdf(pages=4, drawn=(2, 3))
        with mock.patch.object(reader, 'OCR_RENDER_PIXELS', 0):
            self.bring(self.choice(material_id, 1, 2, 3))
        [source] = self.sources(self.choice(material_id, 1, 2, 3))
        self.assertEqual(self.pages(source.full_text), [1])
        self.assertEqual(source.note, 'no text layer and no recognized text on pages 2–3')

    def test_a_chapter_goes_by_its_heading(self):
        store = self.stores['']
        store.ingest_units(material_id='c' * 16, filename='教材.epub', unit='chapter',
                           units=[f'第 {n} 章的内容。' for n in range(1, 9)],
                           outline=[OutlineEntry(locator=n, title=f'第 {n} 章') for n in range(1, 8)])
        [source] = self.sources(self.choice('c' * 16, 2, 3, 8))
        self.assertEqual(source.place, '第 8 节、第 2 章、第 3 章')
        self.assertTrue(source.full_text.startswith(
            '[locator={"unit": 2, "section": "第 2 章"}; extraction=text]\n第 2 章的内容。'))
        self.assertEqual(self.sources(self.choice('c' * 16, *range(1, 8)))[0].place, '第 1 章 … 第 7 章')

    def test_what_was_said_in_a_row_stays_together(self):
        self.stores[''].ingest_units(
            material_id='a' * 16, filename='公开课.mp4', unit='segment', render_mode='audio',
            units=tuple(f'第 {n} 句字幕。' for n in range(1, 31)), raw_data=b'sound', mime='audio/mpeg',
            extractor='configured-stt', unit_refs=[UnitReference(n, f'#t={n}', f'00:{n:02d}') for n in range(1, 31)])
        [source] = self.sources(self.choice('a' * 16, 2, 3, 4, 20))
        self.assertEqual(source.full_text.count('[locator='), 2)
        self.assertIn('第 2 句字幕。\n第 3 句字幕。\n第 4 句字幕。', source.full_text)
        self.assertEqual(self.sources(self.choice('a' * 16, *range(2, 12)))[0].place, '00:02 … 00:11')

    def test_an_earlier_version_says_so(self):
        for text in ('旧的内容', '新的内容'):
            self.stores[''].ingest_units('b' * 16, filename='网页.html', units=(text,))
        [old, new] = self.sources(self.choice('b' * 16, 1), self.choice('b' * 16, 1, revision=2))
        self.assertEqual((old.full_text.splitlines()[1:], new.full_text.splitlines()[1:]),
                         (['旧的内容'], ['新的内容']))
        self.assertEqual((old.place, new.place), ('第 1 节（较早的版本）', '第 1 节'))

    def test_other_ways_of_working_get_the_same_text(self):
        material_id = self.pdf(pages=9)
        self.bring(self.choice(material_id, 3, 4))
        text = _reading_sections_context([self.choice(material_id, 3, 4)], 'zh')
        self.assertTrue(text.startswith('# 酶动力学 (第 3–4 页)\n\n--- Page 3 ---\nChapter 3'))

    def test_what_is_not_this_learners_is_no_source(self):
        material_id = self.pdf(pages=3)
        with mock.patch('deeptutor.multi_user.learning_access.learning_material_allowed', lambda _id: False):
            self.assertEqual(self.sources(self.choice(material_id, 1)), [])
            self.bring(self.choice(material_id, 1))
        self.assertEqual(self.requests, [])
        self.assertEqual(self.sources(self.choice(material_id, 1, revision=7)), [])
        self.assertEqual(self.sources(self.choice(material_id, 99)), [])


if __name__ == '__main__':
    unittest.main()
