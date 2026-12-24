"""Many pages of a PDF of the library, read by the tool of the model (ADR 0089, 0103).

The library, its PDFs, the document reader and the kept pages are real. The program
that recognizes text is played, and the reader runs without a process of its own.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
from unittest import mock

from tests.test_local_documents_in_full import recognizer
from tests.test_reading_library_as_material import Library

from deeptutor.capabilities.reading._tool_base import MATERIAL_KWARG
from deeptutor.capabilities.reading.tools import ReadMaterialTool
from deeptutor.reading import pdf_on_demand
from deeptutor.reading.service import render_units
from deeptutor.reading import search_material
from integration import document_reader_call, shared_document_extraction
from scripts import workspace_document_reader as reader


class PagesReadTogether(Library):
    def setUp(self):
        super().setUp()
        self.requests: list[str] = []
        #: Files whose reading fails.
        self.damaged = lambda source: False
        kept = self.root / 'state'
        self.recognized = kept / 'cache/document-jobs/recognized'
        self.recognized.mkdir(parents=True)

        def request(source, payload, _timeout, *, cancelled=None):
            self.requests.append(payload['action'])
            if self.damaged(source):
                raise shared_document_extraction.SharedDocumentError('damaged')
            return reader.handle_request({'root': str(source.parent), 'path': source.name, **payload,
                                          **({'ocr': 'auto'} if payload['action'] == 'read' else {}),
                                          'recognized_folder': str(self.recognized)})

        recognize = reader.Document.recognize
        self.looked_at = 0

        def counted(document, *page):
            self.looked_at += 1
            return recognize(document, *page)

        for patch in (mock.patch.object(shared_document_extraction, '_request', request),
                      mock.patch.object(reader.Document, 'recognize', counted),
                      mock.patch.object(reader, 'OCR_RENDER_PIXELS', 64),
                      mock.patch.dict(sys.modules, {'rapidocr': recognizer(self.root / '.recognizer')}),
                      mock.patch.dict(os.environ, {'DEEPSTEAM_HARNESS_TEST_ROOT': str(kept)})):
            patch.start()
            self.addCleanup(patch.stop)

    def scan(self, pages: int) -> str:
        """Pages that are pictures of pages."""
        import pymupdf

        document = pymupdf.open()
        for number in range(1, pages + 1):
            with pymupdf.open() as typed:
                typed.new_page(width=200, height=280).insert_text((20, 40), f'Seite {number}')
                picture = typed[0].get_pixmap().tobytes('png')
            sheet = document.new_page(width=200, height=280)
            sheet.insert_image(sheet.rect, stream=picture)
        file = self.root / '扫描.pdf'
        document.save(file)
        document.close()
        return self.stores[''].ingest(file).material_id

    def read(self, material_id: str, pages: str):
        return render_units(self.stores[''], material_id, pages)

    def test_a_chapter_takes_one_request_and_every_page_keeps_its_own_text_and_picture(self):
        material_id = self.pdf(pages=30)
        answer = self.read(material_id, '5-20')
        self.assertEqual(self.requests, ['read'])
        self.assertEqual(answer.locators, tuple(range(5, 21)))
        for page in range(5, 21):
            part = answer.text.split(f'--- Page {page} ---')[1].split('--- Page')[0]
            self.assertIn(f'Km of enzyme{page} is explained', part)
            self.assertIn(f'original-page-{page}.png', part)
            [picture] = self.stores[''].media_items_at(material_id, page)
            self.assertEqual((picture['name'], picture['locator']), (f'original-page-{page}.png', page))
        self.read(material_id, '5-20')
        self.assertEqual(self.requests, ['read'])

    def test_it_says_the_same_as_page_by_page(self):
        import pymupdf

        with pymupdf.open() as drawing:
            drawing.new_page(width=90, height=90).draw_circle((45, 45), 30, fill=(0.8, 0.2, 0.2))
            figure = drawing[0].get_pixmap().tobytes('png')
        document = pymupdf.open()
        for number in range(1, 5):
            page = document.new_page()
            page.insert_text((40, 60), f'Figure {number} shows how the enzyme binds. ' * 2)
            for place in range(number - 1):  # None on the first page, three on the last.
                page.insert_image(pymupdf.Rect(40, 100 + 100 * place, 130, 190 + 100 * place), stream=figure)
        file = self.root / 'figures.pdf'
        document.save(file)
        library = self.stores['']
        material_id = library.ingest(file).material_id
        together = {page: library.unit_text(material_id, page, following=[1, 2, 3, 4]) for page in range(1, 5)}
        pictures = {page: len(library.media_items_at(material_id, page)) for page in range(1, 5)}
        self.assertEqual(self.requests.count('read'), 1)
        alone = self.stores['ws_other']
        self.assertEqual(alone.ingest(file).material_id, material_id)
        for page in range(1, 5):
            self.assertEqual(alone.unit_text(material_id, page).count('['), together[page].count('['))
            self.assertEqual(alone.unit_text(material_id, page).splitlines()[0], together[page].splitlines()[0])
            self.assertEqual(len(alone.media_items_at(material_id, page)), pictures[page])

    def test_blank_pages_are_empty_and_a_drawing_keeps_its_picture(self):
        import pymupdf

        with pymupdf.open() as document:
            document.new_page().insert_text((40, 60), 'Enzymes lower the activation energy. ' * 4)
            document.new_page()
            document.new_page().draw_line((20, 20), (90, 200))
            document.new_page().insert_text((40, 60), 'Km is the concentration at half Vmax. ' * 4)
            for _ in range(3):
                document.new_page()
            file = self.root / '空白页.pdf'
            document.save(file)
        library = self.stores['']
        material_id = library.ingest(file).material_id
        answer = self.read(material_id, '1-4')
        self.assertEqual((answer.locators, self.requests), ((1, 2, 3, 4), ['read']))
        self.assertIn('--- Page 2 ---\n(empty)', answer.text)
        self.assertEqual([len(library.media_items_at(material_id, page)) for page in (1, 2, 3, 4)], [1, 0, 1, 1])
        self.assertIn('original-page-3.png', library.unit_text(material_id, 3))
        self.assertEqual(self.read(material_id, '5-7').text.count('(empty)'), 3)
        self.assertEqual(self.requests, ['read'] * 2)

    def test_of_a_scan_only_a_few_pages_go_together(self):
        material_id = self.scan(10)
        answer = self.read(material_id, '2-10')
        self.assertEqual(len(answer.locators), 9)
        self.assertEqual(self.looked_at, 9)
        # Two pages wait at most for two others, and nobody fetches a second picture of a page.
        self.assertEqual(self.requests, ['read'] * 3)

    def test_what_was_recognized_in_the_whole_book_is_not_recognized_again(self):
        material_id = self.scan(6)
        book = self.stores[''].raw_path(material_id)
        whole = reader.handle_request({'root': str(book.parent), 'path': book.name, 'action': 'read', 'ocr': 'auto',
                                       'recognized_folder': str(self.recognized)})
        self.assertEqual(self.looked_at, 6)
        answer = self.read(material_id, '3-5')
        self.assertEqual(self.looked_at, 6)
        for page in (3, 4, 5):
            self.assertIn(whole['units'][page - 1]['text'], answer.text)

    def test_what_the_tool_has_recognized_counts_for_the_whole_book(self):
        material_id = self.scan(6)
        self.read(material_id, '2,5')
        book = self.stores[''].raw_path(material_id)
        reader.handle_request({'root': str(book.parent), 'path': book.name, 'action': 'read', 'ocr': 'auto',
                               'recognized_folder': str(self.recognized)})
        self.assertEqual(self.looked_at, 6)

    def test_a_search_finds_what_was_recognized_for_a_course(self):
        material_id = self.scan(4)
        library = self.stores['']
        self.assertTrue(search_material(library, material_id, 'picture').is_empty)
        book = library.raw_path(material_id)
        whole = reader.handle_request({'root': str(book.parent), 'path': book.name, 'action': 'read', 'ocr': 'auto',
                                       'recognized_folder': str(self.recognized)})
        [hit] = search_material(library, material_id, whole['units'][2]['text']).hits
        self.assertEqual(hit.locator, 3)
        self.assertEqual(self.looked_at, 4)

    def test_a_page_that_cannot_be_read_does_not_take_the_others_along(self):
        material_id = self.pdf(pages=6)
        self.damaged = lambda source: source.name.startswith('pages-')
        self.assertEqual(self.read(material_id, '1-3').locators, (1, 2, 3))

        self.damaged = lambda source: source.name.startswith('pages-') or source.name == 'page-5.pdf'
        with self.assertRaises(shared_document_extraction.SharedDocumentError):
            self.read(material_id, '4-6')
        self.assertIn('enzyme4', self.stores[''].unit_text(material_id, 4))

    def as_an_earlier_version_kept_it(self, material_id: str, page: int, text: str) -> Path:
        """The columns of the page were mixed, and nothing said how it had been read."""
        store = self.stores['']
        directory = store._dir(material_id)
        store.unit_text(material_id, page)
        evidence = pdf_on_demand._evidence_file(directory, page)
        evidence.write_text(json.dumps({key: value for key, value in json.loads(evidence.read_text('utf-8')).items()
                                        if key != 'reading'}), encoding='utf-8')
        kept = store._unit_file(directory, page)
        kept.write_text(text, encoding='utf-8')
        self.requests.clear()
        return kept

    def test_a_paper_that_an_earlier_version_read_is_read_again_page_by_page(self):
        import pymupdf

        document = pymupdf.open()
        for number in range(1, 4):
            page = document.new_page()
            for row in range(6):  # Two columns.
                page.insert_text((40, 60 + 14 * row), f'left line {row} of page {number} goes on')
            for row in range(6):
                page.insert_text((320, 60 + 14 * row), f'right line {row} of page {number} goes on')
        file = self.root / 'paper.pdf'
        document.save(file)
        document.close()
        library = self.stores['']
        material_id = library.ingest(file).material_id
        mixed = {number: f'left line 0 of page {number} goes on right line 0 of page {number} goes on' for number in range(1, 4)}
        kept = {number: self.as_an_earlier_version_kept_it(material_id, number, text) for number, text in mixed.items()}
        # The immediately preceding release stamped its cached pages with reading=2.
        receipt = pdf_on_demand._evidence_file(library._dir(material_id), 2)
        old = json.loads(receipt.read_text('utf-8'))
        receipt.write_text(json.dumps({**old, 'reading': 2}), encoding='utf-8')

        # A search and the page on the screen take the words of the PDF, and start nothing.
        passage = 'left line 0 of page 2 goes on left line 1 of page 2 goes on'
        self.assertEqual([hit.locator for hit in search_material(library, material_id, passage).hits], [2])
        self.assertIn(passage, ' '.join(pdf_on_demand.page_text_layer(library, material_id, 2).split()))
        self.assertEqual(self.requests, [])
        self.assertEqual({number: path.read_text('utf-8') for number, path in kept.items()}, mixed)

        # Only the page that is wanted is read again, and only once.
        for _ in range(2):
            self.assertIn(passage, ' '.join(library.unit_text(material_id, 2).split()))
        self.assertEqual(self.requests, ['read'])
        self.assertEqual(json.loads(receipt.read_text('utf-8'))['reading'], pdf_on_demand.READING)
        self.assertEqual({number: kept[number].read_text('utf-8') for number in (1, 3)}, {number: mixed[number] for number in (1, 3)})

    def test_its_earlier_text_stays_when_it_cannot_be_read_again(self):
        library, material_id = self.stores[''], self.pdf(pages=2)
        kept = self.as_an_earlier_version_kept_it(material_id, 1, 'what was read before')
        self.damaged = lambda source: True
        with self.assertLogs('deeptutor.reading.pdf_on_demand', 'WARNING'):
            self.assertEqual(library.unit_text(material_id, 1), 'what was read before')
        with self.assertRaises(shared_document_extraction.SharedDocumentError):
            library.unit_text(material_id, 2)  # There is nothing of this one.
        self.damaged = lambda source: False
        self.assertIn('enzyme1', library.unit_text(material_id, 1))
        self.assertIn('enzyme1', kept.read_text('utf-8'))

    def test_a_scan_of_an_earlier_version_is_not_recognized_again(self):
        library, material_id = self.stores[''], self.scan(1)
        words = library.unit_text(material_id, 1)
        self.assertEqual(self.looked_at, 1)
        self.as_an_earlier_version_kept_it(material_id, 1, words)
        # The PDF has no words of it, so the kept ones are shown and found.
        self.assertEqual(pdf_on_demand.page_text_layer(library, material_id, 1), words)
        self.assertEqual(self.requests, [])
        self.assertEqual(library.unit_text(material_id, 1), words)
        self.assertEqual((self.requests.count('read'), self.looked_at), (1, 1))

    def test_nothing_more_is_read_after_the_learner_has_stopped_the_turn(self):
        material_id = self.scan(12)
        reading, go_on = threading.Event(), threading.Event()
        extract = shared_document_extraction.extract_document

        def slow(*args, **options):
            reading.set()
            go_on.wait(20)
            return extract(*args, **options)

        async def stop_soon():
            tool = ReadMaterialTool()
            with mock.patch.object(tool, '_store', lambda: self.stores['']):
                task = asyncio.create_task(tool.execute(locators='1-12', **{MATERIAL_KWARG: material_id}))
                await asyncio.to_thread(reading.wait, 20)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            go_on.set()

        with mock.patch.object(shared_document_extraction, 'extract_document', slow):
            asyncio.run(stop_soon())  # Ends when its threads have ended.
        self.assertEqual(self.looked_at, pdf_on_demand.SCANS_TOGETHER)

    def test_the_kept_pages_are_found_by_the_content_of_a_file(self):
        digest, other = hashlib.sha256(b'a').hexdigest(), hashlib.sha256(b'b').hexdigest()
        line = reader.ScanLine('Km', 0.1, 0.1, 0.5, 0.2, 0.99)
        known = document_reader_call.recognized_pages(digest)
        self.assertEqual(known.folder, Path(self.recognized))
        known.keep(known.place(7, None), [line], 0.7)
        document_reader_call.same_pages(digest, other, {7: 2, 8: 3})
        again = document_reader_call.recognized_pages(other)
        self.assertEqual(again.read(again.place(2, None)), ([line], 0.7))
        self.assertIsNone(again.read(again.place(3, None)))
        document_reader_call.same_pages('', other, {7: 4})  # An import without its content written down.
        self.assertEqual(document_reader_call.recognized_text('')(7), '')


class WhatGoesTogether(Library):
    def test_pages_with_many_pictures_go_in_smaller_parts(self):
        page = lambda letters, pictures: mock.Mock(get_text=lambda: 'x' * letters, get_images=lambda: [0] * pictures)
        book = [page(900, 40)] * 5 + [page(0, 1)] * 6 + [page(900, 0)] * 40
        self.assertEqual(pdf_on_demand._together(book, [1, 2, 3, 4]), [1, 2])
        self.assertEqual(pdf_on_demand._together(book, [6, 7, 8, 9, 10, 11]), [6, 7, 8, 9])
        self.assertEqual(len(pdf_on_demand._together(book, list(range(12, 51)))), pdf_on_demand.TYPED_TOGETHER)
        self.assertEqual(pdf_on_demand._together([page(900, 500)], [1]), [1])
