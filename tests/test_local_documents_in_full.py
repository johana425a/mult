"""A selected local document is read to its end (ADR 0044), once, and behind the turn (ADR 0069).

The reader, the units and the files are real. Replaced are the bridge between the
learning code and the reader process, by a direct call, and the program that
recognizes the text of a scanned page.
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import itertools
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))

# Before the first replacement in sys.modules: what is loaded behind one is forgotten with
# it, and the PDF library does not bear being loaded a second time by the same process.
import pymupdf  # noqa: E402, F401

from deeptutor.book.inputs import build_book_inputs  # noqa: E402
# topic_generation reads where the settings are when it is imported.
from deeptutor.learning import (  # noqa: E402
    topic_generation, whole_documents, workspace_sources, workspace_visuals)  # noqa: F401
from deeptutor.learning.document_pieces import overview, pieces_of, text_pieces  # noqa: E402
from deeptutor.learning.models import TopicSource, TopicSourceKind  # noqa: E402
from deeptutor.learning.topic_materials import file_note  # noqa: E402
from integration.workspace_documents import joined_units, model_view, without_page_budget  # noqa: E402
from scripts import workspace_document_reader as reader  # noqa: E402


def note(sections: int, *, lines: int = 12) -> str:
    out = []
    for number in range(1, sections + 1):
        out.append(f'## 第 {number} 节 主题{number}')
        out += [f'第 {number} 节第 {line} 行:这里讲主题{number}的一个要点。' for line in range(1, lines)]
        out.append('')
    return '\n'.join(out)


def recognizer(folder: Path) -> ModuleType:
    """The program that recognizes text, without its models. No two pages say the same."""
    (folder / 'models').mkdir(parents=True)
    for name in ('PP-OCRv6_det_small', 'PP-OCRv6_rec_small', 'ch_ppocr_mobile_v2.0_cls_mobile'):
        (folder / 'models' / f'{name}.onnx').write_bytes(b'NOT A MODEL')
    calls = itertools.count()

    def recognize(_pixels):
        words = hashlib.sha256(str(next(calls)).encode()).hexdigest()[:24]
        return SimpleNamespace(txts=(f'picture {words}',), scores=(0.99,), boxes=[[[9, 9], [50, 9], [50, 15], [9, 15]]])

    module = ModuleType('rapidocr')
    module.__file__ = str(folder / '__init__.py')
    module.RapidOCR = lambda **_: recognize
    return module


class Files(unittest.TestCase):
    def setUp(self):
        (ROOT / 'runtime').mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix='local-documents-', dir=ROOT / 'runtime')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        whole_documents.forget_all()
        self.requests: list[dict] = []
        #: The places that each answer brought.
        self.answers: list[list] = []
        #: How many requests the reader may still answer; no limit without it.
        self.tickets: threading.Semaphore | None = None
        #: Which pages of a file are pictures whose text has to be recognized.
        self.scans: dict[str, object] = {}
        self.closed = False

        async def read(workspace_id, **request):
            if self.tickets is not None:
                await asyncio.to_thread(self.tickets.acquire)
            if self.closed:
                raise OSError('The app was closed')
            self.requests.append(request)
            recognize = 'auto' if request['path'] in self.scans else 'off'
            answer = reader.handle_request({'root': str(self.root), 'ocr': recognize, **request})
            self.answers.append([unit['locator'] for unit in answer.get('units') or []])
            return {**answer, 'workspace_id': workspace_id}

        is_picture = reader.Document.is_picture

        def pictured(document, page, *text):
            scanned = self.scans.get(document.relative)
            return bool(scanned(page.number + 1)) if scanned else is_picture(document, page, *text)

        def close():
            """Nothing may read on without the replacements below."""
            self.closed = True
            if self.tickets is not None:
                self.tickets.release(1_000)
            whole_documents.wait_until_read()

        state = mock.Mock()
        state.return_value.get_runtime_state_dir.return_value = self.root / '.state'
        for patch in (mock.patch.object(workspace_sources, '_read_document', read),
                      mock.patch.object(workspace_sources, 'current_workspace_id', lambda: 'w1'),
                      mock.patch.object(workspace_sources, '_original', lambda row: self.root / row['path']),
                      mock.patch.object(reader.Document, 'is_picture', pictured),
                      mock.patch.object(reader, 'OCR_RENDER_PIXELS', 64),
                      mock.patch.dict(sys.modules, {'rapidocr': recognizer(self.root / '.recognizer')}),
                      mock.patch('deeptutor.services.path_service.get_path_service', state)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(close)

    def forget(self):
        """As if the files had never been read."""
        whole_documents.forget_all()
        shutil.rmtree(self.root / '.state', ignore_errors=True)
        self.requests.clear()
        self.answers.clear()

    def write(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text, encoding='utf-8')
        return path

    def pdf(self, name: str, pages: int, *, words: int = 60, blank: tuple[int, ...] = ()) -> Path:
        import pymupdf

        document = pymupdf.open()
        for number in range(1, pages + 1):
            page = document.new_page()
            if number not in blank:
                text = f'Chapter {number} topic{number}\n' + '\n'.join(
                    f'line {line} of page {number} explains topic{number}' for line in range(words // 6))
                page.insert_text((40, 60), text, fontsize=8)
            else:
                page.draw_rect(pymupdf.Rect(80, 80, 300, 300), fill=(0.2, 0.4, 0.8))
        path = self.root / name
        document.save(path)
        document.close()
        return path

    def until_read(self, ask, units: int = 1) -> TopicSource:
        """*ask* for a text until so much of it is there, however slow this computer is."""
        limit = time.monotonic() + 20
        while time.monotonic() < limit:
            found = ask()
            if found.available and found.metadata.get('units_read', units) >= units:
                return found
            time.sleep(0.02)
        self.fail('The text was not read')

    def ground(self, path: str, **options) -> TopicSource:
        locator = options.pop('locator', None)
        source = TopicSource(
            kind=TopicSourceKind.WORKSPACE_FILE, id='s1', source_id=path, label=path, position=0,
            metadata={'path': path, 'workspace_id': 'w1', **({'locator': locator} if locator else {})})
        grounded = asyncio.run(workspace_sources.ground_workspace_source(source, **options))
        if self.tickets is None:
            whole_documents.wait_until_read()  # A text is handed out a moment before it is kept.
        return grounded


class TheReader(Files):
    def test_a_note_is_not_cut_after_ten_lines(self):
        self.write('笔记.md', note(20))
        answer = reader.handle_request({'root': str(self.root), 'path': '笔记.md', 'max_chars': 60_000})
        self.assertTrue(answer['ok'], answer)
        self.assertIn('第 20 节第 11 行', ''.join(unit['text'] for unit in answer['units']))
        self.assertFalse(answer['truncated'])

    def test_max_chars_still_ends_a_read_and_the_cursor_goes_on(self):
        self.write('long.md', note(200))
        first = reader.handle_request({'root': str(self.root), 'path': 'long.md', 'max_chars': 2_000})
        self.assertTrue(first['truncated'])
        second = reader.handle_request(
            {'root': str(self.root), 'path': 'long.md', 'max_chars': 2_000, 'cursor': first['next_cursor']})
        self.assertGreater(second['units'][0]['unit_index'], 1)

    def test_a_pdf_keeps_its_page_budget(self):
        self.pdf('book.pdf', 14)
        answer = reader.handle_request({'root': str(self.root), 'path': 'book.pdf', 'max_chars': 60_000})
        self.assertEqual(len(answer['units']), 10)

    def test_a_budget_of_few_lines_is_dropped_for_formats_without_pages(self):
        for path in ('a.md', 'A.TXT', 'b.docx', 'c.xlsx'):
            self.assertEqual(without_page_budget(path, {'max_units': 3, 'max_chars': 9}), {'max_chars': 9})
        self.assertEqual(without_page_budget('a.pdf', {'max_units': 3}), {'max_units': 3})


class WhatTheModelSees(unittest.TestCase):
    @staticmethod
    def line(number: int, text: str, **more) -> dict:
        return {'kind': 'line', 'text': text, 'unit_index': number, 'extraction': 'text', 'status': 'ready',
                'locator': {'line_start': number, 'line_end': number}, **more}

    def test_neighbouring_lines_are_one_unit_with_one_range(self):
        units = joined_units([self.line(1, 'a\n'), self.line(2, 'b'), self.line(3, 'c\n')])
        self.assertEqual([(unit['text'], unit['locator']) for unit in units],
                         [('a\nb\nc\n', {'line_start': 1, 'line_end': 3})])
        self.assertEqual((units[0]['unit_index'], units[0]['unit_index_end']), (1, 3))

    def test_pages_pictures_tables_and_gaps_stay_apart(self):
        page = {'kind': 'page', 'text': 'p', 'locator': {'page': 1}}
        figure = self.line(2, 'figure', assets=[{'id': 'x'}])
        units = joined_units([self.line(1, 'a'), figure, self.line(3, 'b'), self.line(5, 'c'), page, page])
        self.assertEqual([unit['text'] for unit in units], ['a', 'figure', 'b', 'c', 'p', 'p'])
        self.assertEqual(units[1], figure)

    def test_rows_of_two_sheets_are_not_mixed(self):
        rows = [{'kind': 'worksheet_row', 'text': name, 'extraction': 'text', 'status': 'ready',
                 'locator': {'sheet': sheet, 'row': row, 'row_end': row}}
                for name, sheet, row in (('a', 'One', 1), ('b', 'One', 2), ('c', 'Two', 3))]
        self.assertEqual([unit['text'] for unit in joined_units(rows)], ['a\nb', 'c'])

    def test_the_reply_is_not_ten_times_its_text(self):
        import json

        lines = [self.line(number, f'第 {number} 行讲一个要点。\n') for number in range(1, 301)]
        body = model_view({'ok': True, 'units': lines, 'truncated': False, 'coverage': {
            'returned_locators': [unit['locator'] for unit in lines]}})
        text = sum(len(unit['text']) for unit in lines)
        self.assertLess(len(json.dumps(body, ensure_ascii=False)), text * 1.5)

    def test_the_view_is_the_same_as_the_one_of_the_desktop_host(self):
        import json

        # integration/harness/test/documents.test.mjs holds the Host's view to the same cases.
        cases = json.loads((ROOT / 'integration/harness/test/fixtures/reading-view.json').read_text(encoding='utf-8'))
        for case in cases:
            with self.subTest(case['name']):
                view = json.dumps(model_view(case['result']), ensure_ascii=False)
                self.assertEqual(json.loads(view.replace('workspace_document_image', 'read_document_image')), case['view'])


class OneSource(Files):
    def test_a_long_note_is_read_to_its_last_line(self):
        self.write('笔记.md', note(120))
        source = self.ground('笔记.md', max_chars=200_000, whole=True)
        self.assertTrue(source.available)
        self.assertFalse(source.metadata['partial'])
        self.assertIn('第 120 节第 11 行', source.excerpt)
        self.assertLess(len(source.metadata['units']), 200)

    def test_a_pdf_longer_than_one_request_is_read_to_its_last_page(self):
        self.pdf('book.pdf', 95)
        source = self.ground('book.pdf', max_chars=300_000, whole=True)
        self.assertFalse(source.metadata['partial'])
        self.assertEqual([unit['locator']['page'] for unit in source.metadata['units']], list(range(1, 96)))
        self.assertGreater(len(self.requests), 1)

    def test_a_document_that_does_not_fit_is_read_in_parts_from_all_over_it(self):
        self.write('huge.md', note(1_500))
        source = self.ground('huge.md', max_chars=180_000, whole=True, wait=60.0)
        self.assertTrue(source.metadata['partial'])
        self.assertLessEqual(len(source.excerpt), 180_000)
        starts = [unit['locator']['line_start'] for unit in source.metadata['units']]
        self.assertEqual(starts, sorted(starts))
        self.assertGreater(starts[-1], 1_500 * 13 * 0.6)

    def test_the_plain_call_stays_short_and_says_so(self):
        self.write('笔记.md', note(120))
        source = self.ground('笔记.md', max_chars=4_000)
        self.assertLessEqual(len(source.excerpt), 4_000)
        self.assertTrue(source.metadata['partial'])
        self.assertIn('partial excerpt', source.excerpt)

    def test_a_picked_page_is_not_the_rest_of_the_book(self):
        self.pdf('book.pdf', 60)
        source = self.ground('book.pdf', max_chars=300_000, whole=True, locator={'page': 30})
        pages = [unit['locator']['page'] for unit in source.metadata['units']]
        self.assertEqual((pages[0], len(pages)), (30, workspace_sources.MAX_DOCUMENT_UNITS))
        self.assertEqual(len(self.requests), 1)

    def test_readable_pages_do_not_ask_for_a_model_that_sees(self):
        self.pdf('book.pdf', 6)
        source = self.ground('book.pdf', max_chars=60_000, whole=True)
        self.assertFalse(source.metadata['requires_visual_input'])
        self.assertFalse(source.metadata['partial'])

    def test_a_page_without_text_still_has_to_be_looked_at(self):
        self.pdf('book.pdf', 6, blank=(4,))
        source = self.ground('book.pdf', max_chars=60_000, whole=True)
        self.assertTrue(source.metadata['requires_visual_input'])
        self.assertEqual([unit['locator']['page'] for unit in source.metadata['units'] if unit['assets']], [4])


class ReadOnceAndKept(Files):
    """ADR 0069: six textbooks were opened again with every message of a lesson."""

    def whole(self, path='笔记.md', **options):
        return self.ground(path, max_chars=200_000, whole=True, wait=30.0, **options)

    def test_a_file_that_looks_the_same_is_not_opened_again(self):
        self.write('笔记.md', note(120))
        self.pdf('book.pdf', 95)
        first = [self.whole(name).excerpt for name in ('笔记.md', 'book.pdf')]
        self.requests.clear()
        self.assertEqual([self.whole(name).excerpt for name in ('笔记.md', 'book.pdf')], first)
        whole_documents.forget_all()  # The app was started again.
        self.assertEqual([self.whole(name).excerpt for name in ('笔记.md', 'book.pdf')], first)
        self.assertEqual(self.requests, [])

    def test_a_caller_may_change_what_it_got(self):
        self.write('笔记.md', note(120))
        self.whole().metadata['units'].clear()
        self.assertTrue(self.whole().metadata['units'])

    def test_a_changed_file_is_read_again(self):
        self.write('笔记.md', note(120))
        self.whole()
        self.write('笔记.md', note(120).replace('要点', '重点'))
        self.assertNotIn('要点', self.whole().excerpt)
        self.assertEqual(len(list((self.root / '.state/document-text').glob('*.json'))), 1)

    def test_a_file_that_was_only_touched_is_not(self):
        path = self.write('笔记.md', note(120))
        self.whole()
        self.requests.clear()
        os.utime(path, (1, 1))
        self.assertIn('第 120 节', self.whole().excerpt)
        self.assertEqual(self.requests, [])

    def test_a_file_that_cannot_be_looked_at_is_asked_for_briefly(self):
        self.write('笔记.md', note(120))
        self.whole()
        whole_documents.wait_until_read()
        self.requests.clear()
        with mock.patch.object(workspace_sources, '_original', side_effect=OSError):
            self.assertIn('第 120 节', self.whole().excerpt)
        self.assertEqual([request['max_chars'] for request in self.requests], [512])

    def test_a_file_that_is_gone_is_not_quoted_from_memory(self):
        self.write('笔记.md', note(120)).unlink()
        self.assertFalse(self.whole().available)

    def test_the_version_that_a_source_names_is_not_replaced_by_another(self):
        self.write('笔记.md', note(20))
        named = self.whole()
        self.write('笔记.md', note(21))
        again = asyncio.run(workspace_sources.ground_workspace_source(named, max_chars=200_000, whole=True))
        self.assertEqual((again.available, again.metadata['read_error']),
                         (False, 'workspace_document_changed_reselect_source'))

    def test_another_way_of_reading_is_used_and_the_text_serves_until_then(self):
        self.pdf('book.pdf', 60)
        self.whole('book.pdf')
        self.tickets = threading.Semaphore(0)
        self.requests.clear()
        with mock.patch('integration.workspace_documents.reading_choices', return_value={'local_ocr': 'off'}):
            self.assertFalse(self.whole('book.pdf').metadata['partial'])
            self.tickets.release(100)
            whole_documents.wait_until_read()
            self.assertEqual(len(self.requests), 2)
            self.whole('book.pdf')
            self.assertEqual(len(self.requests), 2)

    def test_a_kept_text_that_is_damaged_is_read_again(self):
        self.write('笔记.md', note(120))
        self.whole()
        whole_documents.forget_all()
        kept = next((self.root / '.state/document-text').glob('*.json'))
        kept.write_text('{"format": 2, "docum', encoding='utf-8')
        with self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            self.assertIn('第 120 节', self.whole().excerpt)

    def test_the_texts_that_nobody_opens_make_room(self):
        folder = self.root / '.state/document-text'

        def write(number):
            self.write(f'{number}.md', note(40).replace('要点', f'要{number}'))

        for number in range(3):
            write(number)
            self.whole(f'{number}.md')
            os.utime(max(folder.glob('*.json'), key=lambda file: file.stat().st_mtime_ns), (number, number))
        whole_documents.forget_all()
        self.whole('0.md')
        size = next(folder.glob('*.json')).stat().st_size
        with mock.patch.object(whole_documents, '_KEPT_BYTES', int(size * 3.5)):
            write(3)
            self.whole('3.md')
        self.assertEqual([len(list(folder.glob(end))) for end in ('*.json', '*.same')], [3, 3])
        whole_documents.forget_all()
        self.requests.clear()
        self.whole('1.md')
        self.assertEqual(len(self.requests), 1)
        self.requests.clear()
        self.whole('0.md')
        self.assertEqual(self.requests, [])


    def test_a_reading_that_waits_keeps_its_file_when_others_need_room(self):
        """Issue 63: after a restart it would have begun at the first page."""
        folder = self.root / '.state/document-text'
        for name in ('waits.md', 'old.md'):
            self.write(name, note(60).replace('要点', name))
            self.whole(name)
        waits = whole_documents._place({'path': 'waits.md', 'workspace_id': 'w1'})
        old = whole_documents._place({'path': 'old.md', 'workspace_id': 'w1'})
        os.utime(waits, (1, 1))
        os.utime(old, (2, 2))
        whole_documents._readings[waits] = whole_documents._Reading()
        self.addCleanup(whole_documents._readings.clear)
        with mock.patch.object(whole_documents, '_KEPT_BYTES', 1):
            self.write('new.md', note(60))
            asyncio.run(self.read_alone('new.md'))
        self.assertEqual((waits.exists(), old.exists(), len(list(folder.glob('*.json')))), (True, False, 2))

    async def read_alone(self, path):
        metadata = {'path': path, 'workspace_id': 'w1'}
        await whole_documents.text_of(*await workspace_sources.way_to_read(metadata), wait=30.0)
        for thread in [one.thread for one in whole_documents._readings.values() if one.thread]:
            await asyncio.to_thread(thread.join, 30)

    def test_a_full_disk_costs_time_and_no_page(self):
        """Issue 63: nothing could be kept, and the app was closed in the middle."""
        self.pdf('book.pdf', 130)
        with mock.patch.object(whole_documents, '_write', side_effect=OSError(28, 'No space left on device')):
            with self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
                self.assertIn('topic130', self.whole('book.pdf').excerpt[-4_000:])
        whole_documents.forget_all()
        self.requests.clear()
        pages = [unit['locator']['page'] for unit in self.whole('book.pdf').metadata['units']]
        self.assertEqual((pages[0], pages[-1]), (1, 130))
        self.assertTrue(self.requests)


class TheSameBookInSeveralPlaces(Files):
    """ADR 0069: a file has a copy in every conversation that it was attached to. One is read."""

    def setUp(self):
        super().setUp()
        self.pdf('book.pdf', 130, words=360)

    def copies(self, *names):
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.root / 'book.pdf', path)

    def read(self, path, *, wait=30.0):
        return self.ground(path, max_chars=200_000, whole=True, library=True, wait=wait)

    def first_part(self, path):
        return self.until_read(lambda: self.read(path, wait=0.5))

    @staticmethod
    def pages(source):
        return [unit['locator']['page'] for unit in source.metadata['units']]

    def test_a_copy_is_not_read_again(self):
        whole = self.read('book.pdf')
        self.copies('chat/one/book.pdf', 'chat/two/another name.PDF')
        self.requests.clear()
        self.assertEqual(self.read('chat/one/book.pdf').metadata['units'], whole.metadata['units'])
        whole_documents.forget_all()  # The app was started again, and the first file is gone.
        (self.root / 'book.pdf').unlink()
        copy = self.read('chat/two/another name.PDF')
        self.assertEqual((copy.metadata['units'], copy.metadata['partial']), (whole.metadata['units'], False))
        self.assertEqual(self.requests, [])
        self.assertFalse(self.read('book.pdf').available)

    def test_copies_that_are_asked_for_together_are_read_once(self):
        self.copies('two.pdf', 'three.pdf')

        async def together():
            sources = [workspace_sources.file_source(name, name) for name in ('book.pdf', 'two.pdf', 'three.pdf')]
            return await asyncio.gather(*(workspace_sources.ground_workspace_source(
                source, max_chars=200_000, whole=True, library=True, wait=30.0) for source in sources))

        alone = self.read('book.pdf')
        count = len(self.requests)
        self.forget()
        found = asyncio.run(together())
        self.assertEqual([self.pages(source) for source in found], [self.pages(alone)] * 3)
        self.assertEqual(len(self.requests), count)

    def test_a_copy_follows_the_reading_that_is_under_way(self):
        self.copies('two.pdf')
        self.tickets = threading.Semaphore(1)
        first = self.first_part('book.pdf')
        second = self.first_part('two.pdf')
        self.assertEqual(self.pages(second), self.pages(first))
        self.assertEqual(second.metadata['units_read'], 40)
        self.tickets.release(100)
        whole_documents.wait_until_read()
        self.requests.clear()
        self.assertEqual(self.pages(self.read('two.pdf')), list(range(1, 131)))
        self.assertEqual(self.requests, [])

    def test_a_copy_goes_on_when_the_file_that_was_read_is_deleted(self):
        self.copies('two.pdf')
        self.tickets = threading.Semaphore(1)
        self.first_part('book.pdf')
        self.first_part('two.pdf')
        (self.root / 'book.pdf').unlink()
        with self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            self.tickets.release(100)
            whole_documents.wait_until_read()
        self.assertEqual(self.pages(self.read('two.pdf')), list(range(1, 131)))
        # It goes on behind the 40 pages that were there. A slow computer hands the rest over once more.
        begun = [request['start_unit'] for request in self.requests if 'start_unit' in request]
        self.assertEqual((begun[0], begun), (41, sorted(set(begun))))
        places = [place['page'] for answer in self.answers for place in answer]
        self.assertEqual(places, list(range(1, 131)))
        self.assertFalse(self.read('book.pdf').available)

    def test_a_file_of_another_form_is_read_as_what_it_is(self):
        self.write('note.md', '# 一\n\n甲\n\n# 二\n\n乙\n')
        self.write('note.txt', '# 一\n\n甲\n\n# 二\n\n乙\n')
        self.read('note.md')
        self.requests.clear()
        self.read('note.txt')
        self.assertEqual({request['path'] for request in self.requests}, {'note.txt'})

    def test_a_copy_that_was_changed_is_read(self):
        self.read('book.pdf')
        self.pdf('two.pdf', 12)
        self.assertEqual(self.pages(self.read('two.pdf')), list(range(1, 13)))

    def test_a_text_that_made_room_is_read_again(self):
        self.read('book.pdf')
        self.copies('two.pdf')
        whole_documents.forget_all()
        for file in (self.root / '.state/document-text').glob('*.json'):
            file.unlink()
        self.assertEqual(self.pages(self.read('two.pdf')), list(range(1, 131)))


class ATextbookTooLongForOneTurn(Files):
    """ADR 0069: a message waits a few seconds, and the rest is read behind it."""

    def lesson(self, path='book.pdf', *, wait=30.0):
        return self.ground(path, max_chars=60_000, whole=True, library=True, wait=wait)

    @staticmethod
    def pages(source):
        return [unit['locator']['page'] for unit in source.metadata['units']]

    def test_a_message_goes_on_with_what_has_been_read(self):
        self.pdf('book.pdf', 130, words=360)
        self.tickets = threading.Semaphore(1)
        first = self.until_read(lambda: self.lesson(wait=0.5))
        self.assertEqual((self.pages(first), first.metadata['units_read']), (list(range(1, 41)), 40))
        self.assertTrue(first.metadata['partial'])
        started = time.monotonic()
        self.lesson(wait=0.5)
        self.assertLess(time.monotonic() - started, 0.4)  # It was waited for once.
        self.tickets.release(100)
        whole_documents.wait_until_read()
        whole = self.lesson()
        self.assertEqual(self.pages(whole), list(range(1, 131)))
        self.assertFalse(whole.metadata['partial'])
        self.assertNotIn('units_read', whole.metadata)
        # A book or a report asks for what fits, and gets only that.
        self.assertLessEqual(len(self.ground('book.pdf', max_chars=60_000, whole=True).excerpt), 60_000)

    def test_a_short_document_is_there_at_once(self):
        self.write('笔记.md', note(20))
        self.assertFalse(self.lesson('笔记.md').metadata['partial'])

    def test_a_reading_goes_on_where_the_app_was_closed(self):
        self.pdf('book.pdf', 130, words=360)
        self.tickets = threading.Semaphore(3)
        with mock.patch.object(whole_documents, '_SAVE_SECONDS', 0):
            self.until_read(lambda: self.lesson(wait=0.5), units=120)
        with self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            self.closed = True
            self.tickets.release()
            whole_documents.wait_until_read()
        whole_documents.forget_all()
        self.closed, self.tickets = False, threading.Semaphore(0)
        self.requests.clear()
        # What there was serves at once; the page that was cut is read from its beginning.
        there = self.pages(self.lesson(wait=0.0))
        self.assertGreater(len(there), 20)
        self.tickets.release(100)
        whole = self.lesson()
        self.assertEqual(self.pages(whole), list(range(1, 131)))
        self.assertNotIn('truncated_unit', [key for unit in whole.metadata['units'] for key in unit if unit[key]])
        self.assertIn(self.requests[0]['start_unit'], (there[-1], there[-1] + 1))

    def test_a_failure_is_forgotten_unless_it_took_long(self):
        self.pdf('book.pdf', 60)
        read, tries = workspace_sources._read_document, []

        async def broken(workspace_id, **request):
            if request.get('cursor') or request.get('start_unit'):
                tries.append(request)
                return {'ok': False}
            return await read(workspace_id, **request)

        with mock.patch.object(workspace_sources, '_read_document', broken), \
                self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            for slow, count in ((999, 3), (-1, 1)):
                whole_documents.forget_all()
                tries.clear()
                with mock.patch.object(whole_documents, '_SLOW_SECONDS', slow):
                    for _ in range(3):
                        part = self.lesson()
                        self.assertEqual((self.pages(part), part.metadata['stopped']), (list(range(1, 41)), True))
                self.assertEqual(len(tries), count)
        whole_documents.forget_all()
        self.assertEqual(self.pages(self.lesson()), list(range(1, 61)))

    def test_a_scanned_book_is_read_a_few_pages_at_a_time(self):
        """A look, one picture, then three at a time. A request that may recognize none
        does not wait behind those that may, and that is how a text is read."""
        cases = (
            ('book.pdf', 60, None, [40, 20], [0, 0]),
            ('picture-on-the-cover.pdf', 60, lambda page: page == 1, [0, 40, 20], [0, 1, 0]),
            ('scan.pdf', 11, bool, [0, 1, 3, 3, 3, 1], [0, 1, 3, 3, 3, 3]),
            ('scan-from-a-library.pdf', 11, lambda page: page > 1, [1, 1, 3, 3, 3], [0, 1, 3, 3, 3]),
            ('leaflet.pdf', 4, bool, [0, 1, 3], [0, 1, 3]),
            ('scanned-in-the-middle.pdf', 90, lambda page: 20 < page < 31, [20, 1, 3, 3, 40, 23], [0, 1, 3, 3, 3, 0]),
            # The sample that the reader judges the rest by has not got page 49.
            ('a-picture-nobody-expected.pdf', 60, lambda page: page == 49, [40, 8, 12], [0, 0, 1]),
        )
        for name, pages, pictures, sizes, recognized in cases:
            with self.subTest(name):
                self.pdf(name, pages)
                if pictures:
                    self.scans[name] = pictures
                self.answers.clear()
                self.requests.clear()
                whole = self.lesson(name)
                self.assertEqual([len(places) for places in self.answers], sizes)
                self.assertEqual([request['max_recognized'] for request in self.requests], recognized)
                self.assertEqual(self.pages(whole), list(range(1, pages + 1)))
                for unit in whole.metadata['units']:
                    scanned = bool(pictures and pictures(unit['locator']['page']))
                    self.assertEqual('picture ' in unit['text'], scanned)
                self.assertNotIn('stopped after', ' '.join(whole.metadata['warnings']))

    def test_pictures_in_a_word_document_are_recognized_a_few_at_a_time(self):
        import docx
        import pymupdf

        picture = self.root / 'figure.png'
        pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 30), False).save(picture)
        document = docx.Document()
        for number in range(1, 9):
            document.add_paragraph(f'Paragraph {number}')
            document.add_picture(str(picture))
        document.save(self.root / 'figures.docx')
        self.scans['figures.docx'] = bool
        whole = self.lesson('figures.docx')
        self.assertEqual([sum('paragraph' in place for place in places) for places in self.answers], [1, 2, 6, 6, 1])
        self.assertEqual(whole.excerpt.count('picture '), 8)
        self.assertEqual([number for number in range(1, 9) if f'Paragraph {number}\n' not in whole.excerpt], [])

    def test_a_damaged_page_inside_the_book_costs_only_what_follows_it(self):
        self.pdf('book.pdf', 90)
        read = workspace_sources._read_document

        async def damaged(workspace_id, **request):
            answer = await read(workspace_id, **request)
            return {'ok': False} if any(unit['locator']['page'] == 46 for unit in answer['units']) else answer

        with mock.patch.object(workspace_sources, '_read_document', damaged), \
                self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            part = self.lesson()
        self.assertEqual((self.pages(part), part.metadata['stopped']), (list(range(1, 41)), True))

    def test_scanned_books_take_turns_at_the_reader(self):
        names = [f'scan{number}.pdf' for number in range(3)]
        for name in names:
            self.pdf(name, 18)
        self.scans.update(dict.fromkeys(names, bool))
        read, running, most = workspace_sources._read_document, [], []

        async def counted(workspace_id, **request):
            running.append(request)
            # Not by the cursor: a reading that the ledger takes over goes on without one.
            if request['max_recognized']:
                most.append(sum(row['max_recognized'] > 0 for row in running))
            await asyncio.sleep(0.02)
            answer = await read(workspace_id, **request)
            running.remove(request)
            return answer

        async def all_of_them():
            await asyncio.gather(*(workspace_sources.ground_workspace_source(
                TopicSource(kind=TopicSourceKind.WORKSPACE_FILE, id=name, source_id=name, label=name,
                            metadata={'path': name, 'workspace_id': 'w1'}),
                max_chars=60_000, whole=True, library=True, wait=30.0) for name in names))

        with mock.patch.object(workspace_sources, '_read_document', counted):
            asyncio.run(all_of_them())
        self.assertEqual((len(most), max(most)), (21, 1))

    def test_a_scanned_page_far_into_the_book_brings_its_picture(self):
        self.pdf('scan.pdf', 40, blank=tuple(range(2, 41)))
        source = self.lesson('scan.pdf')
        page = next(unit for unit in source.metadata['units'] if unit['locator']['page'] == 35)
        self.assertEqual((page['assets'], page['pictures_not_shown']), ([], 1))
        header = workspace_sources.unit_header(page)
        near = workspace_sources.units_in(f'{header}\n', source.metadata['units'])
        self.assertEqual([(unit['locator']['page'], len(unit['assets'])) for unit in near], [(35, 1)])
        self.assertNotIn('not looked at', workspace_sources.without_unseen_notes(header))


class HowFarItIs(Files):
    """What the screens show about a file: how long it takes, and how far it is."""

    def progress(self, path='scan.pdf', *, whole=False, wait=0.0):
        source = TopicSource(kind=TopicSourceKind.WORKSPACE_FILE, id='s1', source_id=path, label=path,
                             metadata={'path': path, 'workspace_id': 'w1'})
        return asyncio.run(workspace_sources.reading_progress(source, whole=whole, wait=wait))

    def after_reading(self, *args, **options):
        """What is said once nothing is being read any more."""
        self.progress(*args, **options)
        whole_documents.wait_until_read()
        return self.progress(*args, **options)

    def scan(self, pages: int, name='scan.pdf'):
        self.pdf(name, pages)
        self.scans[name] = bool

    def test_a_note_is_ready_at_once(self):
        self.write('笔记.md', note(20))
        ready = self.progress('笔记.md', wait=20.0)
        self.assertEqual((ready.state, ready.units_read, ready.seconds_left, ready.empty),
                         ('ready', ready.unit_count, None, False))

    def test_a_scanned_book_is_only_looked_at_until_somebody_needs_it(self):
        self.scan(40)
        looked = self.after_reading()
        self.assertEqual((looked.state, looked.units_read, looked.unit_count, looked.format, looked.recognized),
                         ('waiting', 1, 40, 'pdf', True))
        self.assertGreater(looked.seconds_left, 0)
        self.progress()
        whole_documents.forget_all()  # The app was started again.
        self.assertEqual(self.progress().state, 'waiting')
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.after_reading(whole=True).state, 'ready')
        self.assertEqual(self.progress().units_read, 40)

    def test_a_long_text_is_only_looked_at_too(self):
        self.pdf('book.pdf', 60)
        with mock.patch.object(whole_documents, 'LOOK_SECONDS', 0.0):
            self.assertEqual(self.after_reading('book.pdf').units_read, 40)
        self.assertEqual(self.after_reading('book.pdf').state, 'ready')

    def after(self, answers: int, path='scan.pdf'):
        """What is said when the reader has given so many answers and is asked for the next."""
        self.tickets = threading.Semaphore(answers)
        self.progress(path, whole=True)
        while len(self.answers) < answers:
            time.sleep(0.01)
        time.sleep(0.1)
        now = self.progress(path, whole=True)
        self.tickets.release(100)
        whole_documents.wait_until_read()
        return now

    def test_a_book_is_not_judged_by_its_cover(self):
        """What the first answer says about the rest holds: nothing has to be taken back."""
        for name, pictures, pages, state in (('cover.pdf', lambda page: page == 1, (0, 40), 'ready'),
                                             ('sheet.pdf', lambda page: page > 1, (1, 2), 'waiting')):
            self.pdf(name, 60)
            self.scans[name] = pictures
            for answers, read in enumerate(pages, 1):
                with self.subTest(name, answers=answers):
                    self.forget()
                    now = self.after(answers, name)
                    self.assertEqual((now.state, now.units_read, now.recognized), ('reading', read, name == 'sheet.pdf'))
                    # Of pages of the other kind it is not known how long they take.
                    self.assertEqual(now.seconds_left is None, read != 2)
            self.forget()
            self.tickets = None
            self.assertEqual(self.after_reading(name).state, state)

    def test_what_a_file_is_can_be_told_before_a_page_is_recognized(self):
        """The files chosen along with a scan do not wait for its first page (six seconds)."""
        self.scan(40)
        look = self.after(1)
        self.assertEqual([request['max_recognized'] for request in self.requests[:3]], [0, 1, 3])
        self.assertEqual((look.state, look.units_read, look.unit_count, look.format, look.recognized),
                         ('reading', 0, 40, 'pdf', True))
        # That no page has been read does not mean that there is nothing on them.
        self.assertEqual((look.empty, look.seconds_left), (False, None))

    def test_a_message_does_not_mistake_a_look_for_the_text(self):
        self.scan(40)
        self.tickets = threading.Semaphore(1)
        for _ in range(2):
            lesson = self.ground('scan.pdf', whole=True, library=True, wait=0.2)
            self.assertEqual((lesson.available, lesson.metadata['read_error']), (False, whole_documents.STILL_READING))

    def test_the_time_that_is_left_is_that_of_the_scanned_pages(self):
        pace = workspace_sources._Pace()

        def answer(taken, *, pictures=0, to_recognize=None, engine='builtin', read=0, elapsed=8.0):
            coverage = {'ocr_pages': pictures, **({} if to_recognize is None else {'to_recognize': to_recognize})}
            pace.learn({'document': {'unit_count': 200}, 'coverage': coverage, 'engine': engine}, taken,
                       read=read, elapsed=elapsed)
            return pace.to_recognize, pace.seconds and round(pace.seconds, 2)

        # Half a book with a text layer, then a scan: the first pages say nothing about those.
        self.assertEqual((answer(40, to_recognize=100), pace.pictures()), ((100, None), 1))
        self.assertEqual((pace.scanned, answer(40)), (False, (100, None)))
        # A quarter of the first one's time was the start of the reader.
        self.assertEqual((answer(21, pictures=1), pace.pictures()), ((99, 6.0), 3))
        self.assertEqual(answer(3, pictures=3, elapsed=12.0), (96, 4.0))
        self.assertEqual(answer(40), (96, 4.0))
        self.assertEqual(answer(3, pictures=3, to_recognize=90, elapsed=24.0), (90, 5.2))
        # Behind the last picture the pages are quick again.
        self.assertEqual(answer(3, pictures=3, to_recognize=0), (0, None))
        self.assertEqual(answer(40, elapsed=0.4), (0, 0.01))
        # The engine that the learner has switched on takes its time for every page.
        self.assertEqual(answer(6, engine='mineru', read=100, elapsed=60.0), (100, 10.0))
        self.assertEqual(answer(6, engine='mineru', read=106, elapsed=60.0), (94, 10.0))

    def test_a_message_that_needs_the_text_goes_on_with_the_look(self):
        self.scan(40)
        self.tickets = threading.Semaphore(0)
        self.progress()
        self.assertEqual(self.ground('scan.pdf', whole=True, library=True, wait=0.1).metadata['read_error'],
                         whole_documents.STILL_READING)
        self.tickets.release(100)
        whole_documents.wait_until_read()
        self.assertEqual(self.progress().state, 'ready')

    def test_while_it_is_read_the_learner_sees_the_page(self):
        self.scan(40)
        now = self.after(4)
        self.assertEqual((now.state, now.units_read, now.unit_count), ('reading', 7, 40))

    def test_a_failure_is_told_before_it_is_tried_again(self):
        self.scan(40)
        self.tickets = threading.Semaphore(2)
        self.progress(whole=True)
        while len(self.answers) < 2:
            time.sleep(0.01)
        with self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            self.closed = True
            self.tickets.release()
            whole_documents.wait_until_read()
        failed = self.progress(whole=True)
        self.assertEqual((failed.state, failed.units_read, failed.error),
                         ('failed', 1, 'workspace_document_unavailable'))
        self.closed, self.tickets = False, None
        with mock.patch.object(whole_documents, '_FAILED_SECONDS', 0.0):
            self.assertEqual(self.after_reading(whole=True).state, 'ready')

    def test_what_cannot_be_read_says_so(self):
        with self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            self.progress('没有.md')
            whole_documents.wait_until_read()
        self.assertEqual(self.progress('没有.md').error, 'workspace_document_gone')
        self.assertEqual(self.progress('../外面.md').error, 'workspace_document_path_invalid')

    def test_what_the_learner_can_do_something_about_is_said(self):
        import pymupdf

        document = pymupdf.open()
        document.new_page().insert_text((40, 60), 'secret')
        document.save(self.root / 'locked.pdf', encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw='u', owner_pw='o')
        document.close()
        self.write('not-a.pdf', 'plain text')
        for name, reason in (('locked.pdf', 'locked'), ('not-a.pdf', 'damaged')):
            with self.subTest(name), self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
                self.progress(name)
                whole_documents.wait_until_read()
                self.assertEqual(self.progress(name).error, f'workspace_document_{reason}')

    def test_a_file_without_text_is_told_from_one_with_pictures_at_least(self):
        self.pdf('drawings.pdf', 3, blank=(1, 2, 3))
        self.write('nothing.md', '\n\n')
        drawings, nothing = self.after_reading('drawings.pdf'), self.after_reading('nothing.md')
        self.assertEqual((drawings.empty, drawings.pictures), (True, True))
        self.assertEqual((nothing.empty, nothing.pictures), (True, False))


    def ends_early(self):
        """What the model and the learner are told of a book of 130 pages that ended at page 40 or later."""
        source = self.ground('book.pdf', max_chars=60_000, whole=True, library=True, wait=30.0)
        read = len({unit['locator']['page'] for unit in source.metadata['units']})
        self.assertLess(read, 130)
        self.assertTrue(source.metadata['partial'])
        self.assertEqual(file_note(source.metadata),
                         f'partial excerpt; only the first {read} of 130 pages could be read so far')
        shown = self.progress('book.pdf')
        self.assertEqual((shown.state, shown.units_read, shown.unit_count), ('ready', read, 130))
        whole_documents.forget_all()  # And after the app was closed.
        self.assertEqual(self.progress('book.pdf').units_read, read)
        # Nobody waits for more of it, and it is not asked for again and again.
        self.requests.clear()
        self.ground('book.pdf', max_chars=60_000, whole=True, library=True, wait=30.0)
        self.assertEqual(self.requests, [])
        return read

    def test_a_reader_that_does_not_move_on_is_not_taken_for_the_end(self):
        """Issue 62: 40 pages were there, and the screen said 130 of 130."""
        self.pdf('book.pdf', 130)
        ask = workspace_sources._read_document

        async def stands_still(workspace_id, **request):
            answer = await ask(workspace_id, **request)
            if request.get('cursor'):
                return {**answer, 'units': [], 'next_cursor': request['cursor'], 'truncated': True}
            return answer
        with mock.patch.object(workspace_sources, '_read_document', stands_still):
            self.assertEqual(self.ends_early(), 40)

    def test_a_document_longer_than_the_room_for_it_is_not_called_whole(self):
        self.pdf('book.pdf', 130, words=360)
        with mock.patch.object(whole_documents, 'MAX_LIBRARY_CHARS', 100_000):
            self.ends_early()


class ABookFromAScannedTextbook(Files):
    """A book is written from the whole text, never from the pages that were quick."""

    def book(self, *paths):
        return asyncio.run(build_book_inputs(user_intent='酶', source_mode='materials', source_refs=[
            {'kind': 'workspace_file', 'source_id': path, 'label': path,
             'metadata': {'path': path, 'workspace_id': 'w1'}} for path in paths]))[0]

    def test_it_waits_for_the_last_page(self):
        self.pdf('scan.pdf', 40)
        self.scans['scan.pdf'] = bool
        self.write('笔记.md', note(20))
        source, notes = self.book('scan.pdf', '笔记.md').source_refs
        self.assertEqual([unit['locator']['page'] for unit in source['metadata']['units']], list(range(1, 41)))
        self.assertFalse(source['metadata']['partial'])
        self.assertTrue(notes['available'])

    def test_a_file_that_is_added_to_a_reopened_draft_has_an_id_of_its_own(self):
        """The chapters name their pages by it, and a click on them opens that file."""
        for name in ('一.md', '二.md', '三.md'):
            self.write(name, note(20))
        first = self.book('一.md', '二.md').source_refs
        rows = [{key: row[key] for key in ('id', 'kind', 'source_id', 'label', 'metadata')} for row in first]
        rows.insert(0, {'kind': 'workspace_file', 'source_id': '三.md', 'label': '三.md',
                        'metadata': {'path': '三.md', 'workspace_id': 'w1'}})
        again = asyncio.run(build_book_inputs(user_intent='酶', source_mode='materials', source_refs=rows))[0]
        self.assertEqual([row['label'] for row in again.source_refs], ['三.md', '一.md', '二.md'])
        self.assertEqual(len({row['id'] for row in again.source_refs}), 3)

    def test_a_book_of_a_few_pages_is_not_begun(self):
        self.pdf('scan.pdf', 40)
        self.scans['scan.pdf'] = bool
        self.tickets = threading.Semaphore(2)
        with mock.patch('deeptutor.book.source_files._READ_SECONDS', 0.5), \
                self.assertRaisesRegex(ValueError, r'scan.pdf.+still being read \(1 of 40 pages'):
            self.book('scan.pdf')

    def test_a_file_that_cannot_be_read_does_not_hold_up_the_others(self):
        self.write('笔记.md', note(20))
        with self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            missing, notes = self.book('没有.pdf', '笔记.md').source_refs
        self.assertEqual((missing['available'], notes['available']), (False, True))


class WhenTheTutorNeedsADocument(Files):
    """A turn may begin without a chosen document: read_source then opens it (issue 77)."""

    def setUp(self):
        super().setUp()
        self.goal = SimpleNamespace(sources=[], metadata=SimpleNamespace(goal=''))
        store = mock.Mock()
        store.return_value.load.return_value = SimpleNamespace(name='', modules=[])
        store.return_value.get_topic.return_value = self.goal
        #: What the reader answers instead of reading, for as long as it is set.
        self.refusal: dict | None = None
        read = workspace_sources._read_document

        async def as_long_as_it_can(workspace_id, **request):
            return {'ok': False, 'error': self.refusal} if self.refusal else await read(workspace_id, **request)

        for patch in (mock.patch('deeptutor.learning.storage.LearningStore', store),
                      mock.patch.object(workspace_sources, '_trusted_workspace_id', lambda *_: 'w1'),
                      mock.patch.object(workspace_sources, '_read_document', as_long_as_it_can)):
            patch.start()
            self.addCleanup(patch.stop)

    def lesson(self, *paths: str, wait: float = 30.0) -> tuple[str, dict[str, str]]:
        """What a turn begins with: the list for the tutor, and the texts by their ids."""
        from deeptutor.learning.topic_materials import materials_of, render_topic_manifest

        self.goal.sources[:] = [
            TopicSource(kind=TopicSourceKind.WORKSPACE_FILE, id=f'source_{place}', source_id=path, label=path,
                        position=place, metadata={'path': path, 'workspace_id': 'w1'})
            for place, path in enumerate(paths)]
        return render_topic_manifest(materials_of('goal', wait=wait))

    def ask(self, index: dict[str, str], source_id: str = 'source_0', **more):
        from deeptutor.tools.builtin import ReadSourceTool

        return asyncio.run(ReadSourceTool().execute(
            source_id=source_id, _source_index=index, _mastery_path_id='goal', **more))

    def test_it_is_read_again_when_it_is_needed(self):
        self.write('分类规则.txt', '第一条：红色的箱子放在左边。')
        self.write('笔记.md', '# 笔记\n别的内容。')
        for others in ((), ('笔记.md',)):
            self.forget()
            with self.subTest(others=others), self.assertLogs(workspace_sources.logger, 'WARNING') as log:
                self.refusal = {'code': 'READER_FAILED', 'message': 'busy'}
                manifest, index = self.lesson('分类规则.txt', *others)
                self.assertEqual(index, {})
                self.assertIn("read_source('source_0') tries again", manifest)
                self.assertIn('READER_FAILED', ''.join(log.output))
                self.refusal = None
                for asked in ('source_0', '分类规则.txt'):
                    result = self.ask(index, asked)
                    self.assertTrue(result.success, result.content)
                    self.assertIn('红色的箱子放在左边', result.content)
                    self.assertTrue(result.metadata['source_id'].startswith('wf-'))
                    self.assertEqual(result.metadata['source_path'], '分类规则.txt')
                self.assertEqual(index, {}, 'a text that joins the list of a running turn ends it')

    def test_one_that_cannot_be_read_is_named_with_its_place_and_the_reason(self):
        self.write('分类规则.txt', '第一条')
        self.refusal = {'code': 'ENCRYPTED_DOCUMENT', 'message': 'locked'}
        _, index = self.lesson('分类规则.txt')
        result = self.ask(index)
        self.assertFalse(result.success)
        for said in ("'分类规则.txt' could not be read", 'workspace_document_locked', 'the file', 'Never describe'):
            self.assertIn(said, result.content)

    def test_one_that_is_still_being_read_is_asked_for_later(self):
        from deeptutor.learning import topic_materials

        self.pdf('scan.pdf', 5)
        self.scans['scan.pdf'] = bool
        self.tickets = threading.Semaphore(1)
        _, index = self.lesson('scan.pdf', wait=0.2)
        impatient = functools.partial(topic_materials.open_document, wait=0.2)
        with mock.patch.object(topic_materials, 'open_document', impatient):
            result = self.ask(index)
        self.assertFalse(result.success)
        self.assertIn('still being read on this computer', result.content)
        self.assertIn("call read_source('source_0') again later", result.content)
        self.assertNotIn('could not be read', result.content)

    def test_no_other_file_is_opened_for_an_unknown_name(self):
        self.write('笔记.md', '# 笔记\n内容。')
        _, index = self.lesson('笔记.md')
        self.requests.clear()
        result = self.ask(index, '别的.md')
        self.assertFalse(result.success)
        self.assertIn('unknown source_id', result.content)
        self.assertEqual(self.requests, [])


class TheCourseOfALongTextbook(Files):
    def materials(self, *paths, wait=30.0):
        from deeptutor.learning.topic_materials import build_topic_materials

        return build_topic_materials([
            TopicSource(kind=TopicSourceKind.WORKSPACE_FILE, id=f's{place}', source_id=path, label=path,
                        position=place, metadata={'path': path, 'workspace_id': 'w1'})
            for place, path in enumerate(paths)], wait=wait)

    def test_a_passage_on_any_page_is_found_for_the_lesson(self):
        from deeptutor.learning.corpus_index import build_materials_manifest, material_gap
        from deeptutor.learning.lesson_brief import build_lesson_brief

        self.write('教科书.md', note(900).replace('主题457的一个要点', '底物水平磷酸化的一个例子'))
        rows = []
        for tickets in (1, 100):
            self.tickets = self.tickets or threading.Semaphore(0)
            self.tickets.release(tickets)
            index = {}
            while not index:  # The first part is on its way, however slow this computer is.
                index = self.materials('教科书.md', wait=0.5).source_index()
            brief = build_lesson_brief(build_materials_manifest(index), objective_id='k',
                                       objective_name='底物水平磷酸化')
            rows.append((brief.coverage, *map(material_gap, index.values())))
            if tickets > 1:
                whole_documents.wait_until_read()
        self.assertEqual(rows[0], ('none', 'only parts of it have been read so far'))
        index = self.materials('教科书.md').source_index()
        brief = build_lesson_brief(build_materials_manifest(index), objective_id='k', objective_name='底物水平磷酸化')
        self.assertEqual((brief.coverage, *map(material_gap, index.values())), ('full', ''))

    def test_the_tutor_knows_that_a_text_is_on_its_way(self):
        from deeptutor.learning.topic_materials import render_topic_manifest

        self.pdf('scan.pdf', 60)
        self.scans['scan.pdf'] = bool
        self.write('笔记.md', note(20))
        self.tickets = threading.Semaphore(1)
        nothing = self.materials('scan.pdf', wait=0.3)
        self.assertEqual((nothing.warnings, nothing.source_index()), ([], {}))
        self.tickets.release()
        while len(self.answers) < 2:
            time.sleep(0.01)
        self.until_read(lambda: self.ground('scan.pdf', whole=True, library=True, wait=0.5))
        some = self.materials('scan.pdf', wait=0.5)
        self.tickets.release(100)
        whole_documents.wait_until_read()
        everything = self.materials('scan.pdf', '笔记.md')
        texts = [render_topic_manifest(materials)[0] for materials in (nothing, some, everything)]
        self.assertIn('still being read on this computer; it has no text yet', texts[0])
        self.assertIn('the first 1 of 60 pages are there', texts[1])
        for text in texts[:2]:
            self.assertIn('They are not unreadable.', text)
            self.assertNotIn('unavailable:', text)
        self.assertNotIn('still being read', texts[2])

    def test_files_are_read_side_by_side(self):
        names = [f'书{number}.md' for number in range(5)]
        for name in names:
            self.write(name, f'{note(10)}\n{name}\n')
        read, begun = workspace_sources._read_document, set()

        async def together(workspace_id, *, path, **request):
            begun.add(path)
            for _ in range(1000):  # Nobody is answered before all have asked.
                if len(begun) == len(names):
                    return await read(workspace_id, path=path, **request)
                await asyncio.sleep(0.01)
            raise OSError('They are read one after another')

        with mock.patch.object(workspace_sources, '_read_document', together):
            materials = self.materials(*names)
        self.assertTrue(all(row.readable and not row.note for row in materials.materials))

    def test_the_last_of_many_textbooks_is_not_called_unreadable(self):
        names = [f'书{number}.md' for number in range(5)]
        for name in names:
            self.write(name, note(300))
        with mock.patch.multiple('deeptutor.learning.topic_materials',
                                 MAX_LIBRARY_TOTAL_CHARS=200_000, MAX_PARTS_TOTAL_CHARS=60_000):
            materials = self.materials(*names)
        self.assertEqual([row.available for row in materials.materials], [True] * 5)
        self.assertEqual(materials.warnings, [])
        lengths = [len(row.full_text) for row in materials.materials]
        self.assertGreater(lengths[0], 5 * lengths[-1])

    def test_pages_without_text_are_counted_for_the_tutor(self):
        from deeptutor.learning.corpus_index import material_gap

        self.pdf('scan.pdf', 6, blank=(2, 5, 6))
        text = next(iter(self.materials('scan.pdf').source_index().values()))
        self.assertEqual(material_gap(text), '3 page(s) or picture(s) without text')


class PlansAndPieces(Files):
    def test_a_plan_sees_the_end_of_a_long_document(self):
        self.write('笔记.md', note(120))
        whole = self.ground('笔记.md', max_chars=200_000, whole=True)
        brief = workspace_sources.overview_of_source(whole, limit=12_000)
        self.assertLessEqual(len(brief.excerpt), 12_000)
        self.assertIn('第 1 节第 5 行', brief.excerpt)
        self.assertIn('主题120', brief.excerpt)
        self.assertTrue(brief.metadata['partial'])
        self.assertEqual(whole.metadata['partial'], False)

    def test_a_short_document_is_its_own_overview(self):
        self.write('short.md', note(2))
        whole = self.ground('short.md', max_chars=200_000, whole=True)
        self.assertIs(workspace_sources.overview_of_source(whole, limit=12_000), whole)

    def test_pieces_begin_at_headings_and_lose_nothing(self):
        text = note(30)
        pieces = text_pieces(text)
        self.assertEqual(''.join(piece['text'] for piece in pieces), text)
        self.assertGreater(len(pieces), 5)
        self.assertLessEqual(max(len(piece['text']) for piece in pieces), 3_000)
        self.assertTrue(all(piece['text'].startswith('## ') for piece in pieces))

    def test_one_long_line_uses_the_room_of_the_overview(self):
        shown = overview([{'kind': 'line', 'text': 'x' * 50_000, 'locator': {}}], limit=6_000)
        self.assertEqual([len(piece['text']) for piece in shown], [6_000])

    def test_a_sentence_is_not_a_heading(self):
        from deeptutor.learning.document_pieces import _is_heading

        for line in ('## 酶', '第一章 绪论', '第一章绪论', '1.2 米氏方程', 'Chapter 3 Enzymes', '一、酶的定义',
                     '(二)底物', '3、酶'):
            self.assertTrue(_is_heading(line), line)
        for line in ('第 2 节第 10 行:这里讲一个要点。', '1. 酶降低活化能,不改变平衡。', '酶'):
            self.assertFalse(_is_heading(line), line)

    def test_a_page_or_a_unit_with_a_picture_keeps_its_place(self):
        lines = [{'kind': 'line', 'text': f'{number}\n', 'locator': {'line_start': number, 'line_end': number}}
                 for number in range(1, 5)]
        lines[1]['assets'] = [{'id': 'x'}]
        self.assertEqual([piece['locator'] for piece in pieces_of(lines)],
                         [{'line_start': 1, 'line_end': 1}, {'line_start': 2, 'line_end': 2},
                          {'line_start': 3, 'line_end': 4}])

    def test_an_overview_keeps_its_limit_and_reaches_the_last_part(self):
        pieces = [{'kind': 'page', 'text': f'Chapter {number}\n' + 'x' * 900, 'locator': {'page': number}}
                  for number in range(1, 901)]
        shown = overview(pieces, limit=6_000)
        self.assertLessEqual(sum(len(piece['text']) for piece in shown), 6_000)
        self.assertGreater(shown[-1]['locator']['page'], 880)


class PicturesNobodyLookedAt(unittest.TestCase):
    @staticmethod
    def source(*units) -> TopicSource:
        return TopicSource(
            kind=TopicSourceKind.WORKSPACE_FILE, id='s1', source_id='a.pdf', label='a.pdf', available=True, excerpt='x',
            metadata={'path': 'a.pdf', 'workspace_id': 'w1', 'document_sha256': 'a' * 64,
                      'grounded_for_route': True, 'units': list(units)})

    @staticmethod
    def page(number: int, text: str = '', pictures: int = 1) -> dict:
        return {'kind': 'page', 'text': text, 'locator': {'page': number},
                'assets': [{'id': f'pdf-page:{number}', 'mime_type': 'image/png', 'locator': {'page': number}}] * pictures}

    def collect(self, *sources, sees=True):
        async def asset(_identity, **request):
            import base64

            return {'ok': True, 'asset': {'id': request['asset_id'], 'mime_type': 'image/png',
                                          'data_base64': base64.b64encode(b'\x89PNG').decode()}}

        def visual(**_kwargs):
            if not sees:
                raise workspace_visuals.WorkspaceVisualError('no pictures')

        with mock.patch.object(workspace_sources, 'current_workspace_id', lambda: 'w1'), \
                mock.patch.object(workspace_visuals, 'assert_visual_model', visual), \
                mock.patch.object(workspace_visuals, 'picture_of', asset):
            return asyncio.run(workspace_visuals.collect_workspace_visuals(list(sources)))

    def test_a_model_without_eyes_still_gets_the_text(self):
        found = self.collect(self.source(self.page(1, 'text', 0), self.page(2)), sees=False)
        self.assertEqual((found.content, found.unseen), ([], 1))
        self.assertIn('1 picture(s)', found.unseen_note())
        self.assertIn('Do not describe the pictures', found.unseen_note())

    def test_pictures_alone_and_a_model_without_eyes_fail_openly(self):
        with self.assertRaises(workspace_visuals.WorkspaceVisualError):
            self.collect(self.source(self.page(1), self.page(2)), sees=False)

    def test_pictures_left_out_by_the_reader_are_counted(self):
        unit = {**self.page(1, 'text', 0), 'pictures_not_shown': 7}
        self.assertEqual(self.collect(self.source(unit)).unseen, 7)

    def test_nothing_left_out_says_nothing(self):
        self.assertEqual(self.collect(self.source(self.page(1, 'text', 0))).unseen_note(), '')


if __name__ == '__main__':
    unittest.main()
