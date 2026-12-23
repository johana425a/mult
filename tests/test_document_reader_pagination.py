"""Pagination regressions with real PDF/DOCX files and synthetic OCR output.

The actual Document.local_ocr budget and PDF rasterization run unchanged. Only
the RapidOCR backend is replaced; no model weights or remote service run.
"""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest import mock

from scripts import workspace_document_reader as reader


ROOT = Path(__file__).resolve().parents[1]


def scanned_page(document, number: int) -> None:
    """A page that is only a picture. Its corner tells the synthetic recognizer
    which physical page it sees, from the rendered pixels and not from call order."""
    from PIL import Image, ImageDraw

    pixels = Image.new('RGB', (240, 120), (20 + number, 150, 200))
    ImageDraw.Draw(pixels).text((20, 45), f'Synthetic scan {number}', fill='black')
    stream = io.BytesIO()
    pixels.save(stream, format='PNG')
    page = document.new_page(width=240, height=120)
    page.insert_image(page.rect, stream=stream.getvalue())


def synthetic_ocr(package: Path, batches: list[list[int]]) -> ModuleType:
    """RapidOCR without its models; *batches* gets the pages that each request recognized."""
    from PIL import Image

    models = package / 'models'
    models.mkdir(parents=True)
    for filename in ('PP-OCRv6_det_small.onnx', 'PP-OCRv6_rec_small.onnx',
                     'ch_ppocr_mobile_v2.0_cls_mobile.onnx'):
        (models / filename).write_bytes(b'SYNTHETIC PLACEHOLDER; NOT A MODEL')

    class SyntheticRapidOCR:
        def __init__(self, *, params):
            self.pages = []
            batches.append(self.pages)

        def __call__(self, png):
            with Image.open(io.BytesIO(png)) as image:
                page_number = image.convert('RGB').getpixel((0, 0))[0] - 20
                middle = image.height / 2
            self.pages.append(page_number)
            return SimpleNamespace(txts=(f'SCANNED PAGE {page_number:02d}',), scores=(0.99,),
                                   boxes=[[[20, middle], [200, middle], [200, middle + 12], [20, middle + 12]]])

    backend = ModuleType('rapidocr')
    backend.__file__ = str(package / '__init__.py')
    backend.RapidOCR = SyntheticRapidOCR
    return backend


class ReaderPaginationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(
            prefix='document-pagination-tests-', dir=ROOT / 'runtime')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def read(self, path, **options):
        value = reader.handle_request({'root': str(self.root), 'path': path.name, **options})
        self.assertTrue(value['ok'], value)
        return value

    def test_twelve_scanned_pdf_pages_survive_two_page_ocr_budget_without_cursor_gaps(self):
        import pymupdf

        path = self.root / 'twelve-scanned-pages.pdf'
        document = pymupdf.open()
        for page_number in range(1, 13):
            scanned_page(document, page_number)
            self.assertEqual(document[-1].get_text().strip(), '')
        document.save(path)
        document.close()
        source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        batches = []
        backend = synthetic_ocr(self.root / 'synthetic_ocr_package', batches)
        rows, cursors, cursor = [], set(), None
        # The shipped per-request budget is larger (EDUAGENT_DOCUMENT_OCR_PAGES);
        # pin it to two pages so the budget boundary is crossed five times.
        self.assertGreater(reader.MAX_OCR_PAGES, 2)
        with mock.patch.dict(sys.modules, {'rapidocr': backend}), \
                mock.patch.object(reader, 'MAX_OCR_PAGES', 2):
            for request_number in range(6):
                options = {'ocr': 'auto', 'max_units': 10, 'max_chars': 12000}
                if cursor:
                    options['cursor'] = cursor
                result = self.read(path, **options)
                self.assertEqual(result['document']['unit_count'], 12)
                self.assertEqual(result['document_sha256'], source_hash)
                self.assertEqual(len(result['units']), 2)
                self.assertEqual(result['coverage']['ocr_units'], 2)
                for row in result['units']:
                    number = row['locator']['page']
                    expected = f'SCANNED PAGE {number:02d}'
                    self.assertEqual(row['locator']['page_kind'], 'pdf_physical')
                    self.assertEqual(row['unit_index'], number)
                    self.assertEqual(row['extraction'], 'ocr')
                    self.assertTrue(row['ocr_applied'])
                    self.assertEqual(row['text'], expected)
                    self.assertEqual(row['unit_text_sha256'], hashlib.sha256(expected.encode()).hexdigest())
                    self.assertEqual(row['assets'][0]['id'], f'pdf-page:{number}')
                rows.extend(result['units'])
                cursor = result['next_cursor']
                if request_number < 5:
                    self.assertTrue(result['truncated'])
                    self.assertIsNotNone(cursor)
                    self.assertNotIn(cursor, cursors)
                    cursors.add(cursor)
                    # The next unread physical page must be retried with a
                    # fresh OCR budget, not advanced past as an empty page.
                    self.assertEqual(reader.cursor_decode(cursor, source_hash),
                                     (2 * (request_number + 1), 0))
                else:
                    self.assertFalse(result['truncated'])
                    self.assertIsNone(cursor)
        self.assertEqual([row['locator']['page'] for row in rows], list(range(1, 13)))
        self.assertEqual(batches, [[1, 2], [3, 4], [5, 6], [7, 8], [9, 10], [11, 12]])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), source_hash)

    def book(self, name, scanned):
        """A PDF whose pages are scans where *scanned* says so, and text elsewhere."""
        import pymupdf

        path = self.root / name
        document = pymupdf.open()
        for number, picture in enumerate(scanned, 1):
            if picture:
                scanned_page(document, number)
            else:
                document.new_page().insert_text((40, 60), f'PRINTED PAGE {number:02d}')
        document.save(path)
        document.close()
        return path

    def test_an_answer_stops_before_the_page_that_is_one_too_many_to_recognize(self):
        """A whole document is asked for forty pages at a time, whatever its pages are."""
        batches = []
        backend = synthetic_ocr(self.root / 'synthetic_ocr_package', batches)
        path = self.book('mixed.pdf', [number in {1, 8, 9, 10, 11} for number in range(1, 31)])
        answers, cursor = [], None
        with mock.patch.dict(sys.modules, {'rapidocr': backend}):
            while cursor or not answers:
                answers.append(self.read(path, ocr='auto', max_units=40, max_chars=100000, max_recognized=2,
                                         **({'cursor': cursor} if cursor else {})))
                cursor = answers[-1]['next_cursor']
            unlimited = self.read(path, ocr='auto', max_units=40, max_chars=100000)
        self.assertEqual([[unit['locator']['page'] for unit in answer['units']] for answer in answers],
                         [list(range(1, 9)), [9, 10], list(range(11, 31))])
        self.assertEqual(batches, [[1, 8], [9, 10], [11], [1, 8, 9, 10, 11]])
        self.assertEqual([answer['coverage']['ocr_deferred'] for answer in answers], [True, True, False])
        self.assertEqual([unit['text'] for answer in answers for unit in answer['units']],
                         [unit['text'] for unit in unlimited['units']])
        # Whoever set the budget knows that it was set.
        self.assertFalse(any('stopped after' in note for answer in answers for note in answer['warnings']))

    def test_the_first_answer_tells_how_much_is_left_to_recognize(self):
        """A cover, or the page that a library puts before a scan, says nothing about the book."""
        batches = []
        backend = synthetic_ocr(self.root / 'synthetic_ocr_package', batches)
        books = {'text.pdf': [False] * 60, 'cover.pdf': [True] + [False] * 59, 'scan.pdf': [True] * 60,
                 'sheet.pdf': [False] + [True] * 59, 'half.pdf': [False] * 30 + [True] * 30}
        left = {}
        with mock.patch.dict(sys.modules, {'rapidocr': backend}):
            for name, scanned in books.items():
                path = self.book(name, scanned)
                first = self.read(path, ocr='auto', max_units=40, max_chars=100000, max_recognized=1)
                left[name] = (len(first['units']), first['coverage']['to_recognize'])
            self.assertEqual(left, {'text.pdf': (40, 0), 'cover.pdf': (40, 0), 'scan.pdf': (1, 59),
                                    'sheet.pdf': (2, 58), 'half.pdf': (31, 29)})
            last = self.read(path, ocr='auto', max_units=40, max_chars=100000, max_recognized=3, start_unit=58)
            self.assertEqual(last['coverage']['to_recognize'], 0)
            # Nothing is recognized that the learner does not want recognized.
            off = self.read(path, ocr='off', max_units=40, max_chars=100000, max_recognized=1)
        self.assertEqual((len(off['units']), off['coverage']['to_recognize']), (40, 0))
        self.assertNotIn('to_recognize', self.read(path, max_units=2)['coverage'])

    def test_an_answer_can_tell_what_the_pages_are_without_recognizing_one(self):
        """What a chosen file is, is said at once: the first page of a scan takes six seconds."""
        batches = []
        backend = synthetic_ocr(self.root / 'synthetic_ocr_package', batches)
        # The sample that stands for a book has not got its cover, where the answer ended all the same.
        books = {'text.pdf': [False] * 30, 'cover.pdf': [True] + [False] * 29, 'scan.pdf': [True] * 30,
                 'sheet.pdf': [False] + [True] * 29}
        said = {}
        with mock.patch.dict(sys.modules, {'rapidocr': backend}):
            for name, scanned in books.items():
                path = self.book(name, scanned)
                look = self.read(path, ocr='auto', max_units=40, max_chars=100000, max_recognized=0)
                said[name] = (len(look['units']), look['coverage']['to_recognize'], look['status'], look['next_start_unit'])
                self.assertEqual(look['document']['unit_count'], 30)
                self.assertNotIn('pending', ' '.join(look['warnings']))
            self.assertEqual(said, {'text.pdf': (30, 0, 'ready', None), 'cover.pdf': (0, 1, 'partial', 1),
                                    'scan.pdf': (0, 30, 'partial', 1), 'sheet.pdf': (1, 29, 'partial', 2)})
            self.assertEqual(batches, [])
            # The cursor of such an answer goes on where the next page has to be recognized.
            rest = self.read(self.root / 'cover.pdf', ocr='auto', max_units=40, max_chars=100000, max_recognized=1,
                             cursor=self.read(self.root / 'cover.pdf', ocr='auto', max_recognized=0)['next_cursor'])
        self.assertEqual((len(rest['units']), batches), (30, [[1]]))

    def test_a_paragraph_with_several_pictures_is_not_cut_in_two(self):
        from docx import Document
        import pymupdf

        batches = []
        backend = synthetic_ocr(self.root / 'synthetic_ocr_package', batches)
        document = Document()
        for number in range(1, 4):
            paragraph = document.add_paragraph(f'Figures {number} ')
            for side in range(2):
                picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 30), False)
                picture.clear_with(0)
                picture.set_rect(pymupdf.IRect(0, 0, 60, 30), (20 + 2 * number + side, 9, 9))
                paragraph.add_run().add_picture(io.BytesIO(picture.tobytes('png')))
        path = self.root / 'figures.docx'
        document.save(path)
        with mock.patch.dict(sys.modules, {'rapidocr': backend}):
            first = self.read(path, ocr='auto', max_chars=100000, max_recognized=1)
        self.assertEqual((batches, len(first['units'])), ([[2, 3]], 1))
        self.assertEqual(first['coverage']['to_recognize'], 2)
        self.assertEqual(first['next_start_unit'], 2)

    def test_long_paragraph_fragments_reassemble_exactly_and_keep_whole_unit_hash(self):
        from docx import Document

        text = ''.join(f'fragment-{index:04d} letters β 😀; ' for index in range(220))
        tail = 'A second paragraph must also be reached.'
        path = self.root / 'long-paragraph.docx'
        document = Document()
        document.add_paragraph(text)
        document.add_paragraph(tail)
        document.save(path)
        source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        expected_units = {1: text, 2: tail}
        fragments = {1: [], 2: []}
        ends = {1: 0, 2: 0}
        hashes = {1: set(), 2: set()}
        cursor, positions, requests = None, [], 0
        for _ in range(100):
            options = {'ocr': 'off', 'max_chars': 257, 'max_units': 10}
            if cursor:
                options['cursor'] = cursor
            result = self.read(path, **options)
            requests += 1
            self.assertEqual(result['document']['unit_count'], 2)
            self.assertEqual(result['document_sha256'], source_hash)
            self.assertLessEqual(sum(len(row['text']) for row in result['units']), 257)
            for row in result['units']:
                index = row['unit_index']
                self.assertEqual(row['locator'], {'paragraph': index})
                self.assertEqual(row['char_start'], ends[index])
                self.assertEqual(row['total_chars'], len(expected_units[index]))
                self.assertEqual(row['text'], expected_units[index][row['char_start']:row['char_end']])
                fragments[index].append(row['text'])
                ends[index] = row['char_end']
                hashes[index].add(row['unit_text_sha256'])
            cursor = result['next_cursor']
            if cursor is None:
                self.assertFalse(result['truncated'])
                break
            self.assertTrue(result['truncated'])
            position = reader.cursor_decode(cursor, source_hash)
            if positions:
                self.assertGreater(position, positions[-1])
            positions.append(position)
        else:
            self.fail('The paragraph cursor did not terminate')
        self.assertGreater(requests, 10)
        for index, expected in expected_units.items():
            self.assertEqual(''.join(fragments[index]), expected)
            self.assertEqual(ends[index], len(expected))
            self.assertEqual(hashes[index], {hashlib.sha256(expected.encode('utf-8')).hexdigest()})
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), source_hash)


if __name__ == '__main__':
    unittest.main()
