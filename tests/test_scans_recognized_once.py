"""A scanned page is recognized once, wherever the same file lies (ADR 0103).

The reader, the PDFs and the kept pages are real. The recognizer is played: it
counts how often it is asked, and reads a page that lies upside down badly.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
import pymupdf  # noqa: E402

from integration import document_jobs  # noqa: E402
from scripts import workspace_document_reader as reader  # noqa: E402


def picture(number: int, *, turned: bool = False) -> bytes:
    """A page whose upper left corner says which one it is."""
    page = Image.new('L', (60, 80), 240)
    page.paste(20 + number, (0, 0, 20, 20))
    out = io.BytesIO()
    (page.transpose(Image.Transpose.ROTATE_180) if turned else page).save(out, 'PNG')
    return out.getvalue()


def scan(*pages: bytes) -> bytes:
    document = pymupdf.open()
    for page in pages:
        sheet = document.new_page(width=600, height=800)
        sheet.insert_image(sheet.rect, stream=page)
    return document.tobytes()


class Recognizer:
    def __init__(self, folder: Path):
        self.asked: list[str] = []
        self.options: dict = {}
        (folder / 'models').mkdir(parents=True)
        for name in reader.OCR_MODELS.values():
            (folder / 'models' / name).write_bytes(b'NOT A MODEL')
        self.module = types.SimpleNamespace(__file__=str(folder / '__init__.py'), RapidOCR=self.start)

    def start(self, params):
        self.options = params
        return self

    def __call__(self, pixels: bytes):
        with Image.open(io.BytesIO(pixels)) as image:
            width, height = image.size
            mark = image.convert('L').getpixel((width // 10, height // 20))
        upright = mark < 200
        text = f'第{mark - 20}页的正文' if upright else 'Pan s ng ag b kr'
        self.asked.append(text)
        box = [[width * x, height * y] for x, y in ((0.1, 0.3), (0.6, 0.3), (0.6, 0.35), (0.1, 0.35))]
        return types.SimpleNamespace(txts=(text,), scores=(0.99 if upright else 0.62,), boxes=[box])


class Scans(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.kept = self.root / 'recognized'
        self.kept.mkdir()
        self.recognizer = Recognizer(self.root / 'rapidocr')
        patch = mock.patch.dict(sys.modules, {'rapidocr': self.recognizer.module})
        patch.start()
        self.addCleanup(patch.stop)

    def file(self, name: str, content: bytes) -> str:
        (self.root / name).parent.mkdir(exist_ok=True)
        (self.root / name).write_bytes(content)
        return name

    def read(self, name: str, **request) -> dict:
        answer = reader.handle_request({
            'root': str(self.root), 'path': name, 'ocr': 'auto', 'recognized_folder': str(self.kept), **request})
        self.assertTrue(answer['ok'], answer)
        return answer

    @staticmethod
    def texts(answer: dict) -> list[str]:
        return [unit['text'] for unit in answer['units']]


class OnceForEveryPlace(Scans):
    def test_the_same_book_in_another_place_is_not_recognized_again(self):
        book = scan(*(picture(number) for number in range(1, 7)))
        here = self.file('folder/生化.pdf', book)
        first = self.read(here, max_units=3, max_recognized=3)
        self.assertEqual(['第1页的正文', '第2页的正文', '第3页的正文'], self.texts(first))
        self.assertEqual((3, 3), (len(self.recognizer.asked), first['coverage']['to_recognize']))

        # A knowledge base has it by another name and asks for all of it at once.
        there = self.file('library/book.pdf', book)
        whole = self.read(there, max_units=40)
        self.assertEqual([f'第{number}页的正文' for number in range(1, 7)], self.texts(whole))
        self.assertEqual(6, len(self.recognizer.asked))
        self.assertEqual(3, whole['coverage']['ocr_pages'])
        self.assertTrue(any('6 scanned page(s)' in warning for warning in whole['warnings']))

    def test_known_pages_take_nothing_from_what_a_request_may_recognize(self):
        name = self.file('book.pdf', scan(*(picture(number) for number in range(1, 6))))
        self.read(name, max_units=4)
        look = self.read(name, max_units=40, max_recognized=0)
        self.assertEqual(4, len(look['units']))
        self.assertEqual(1, look['coverage']['to_recognize'])
        self.assertEqual('第5页的正文', self.texts(self.read(name, max_units=40, max_recognized=1))[-1])
        self.assertEqual(5, len(self.recognizer.asked))

    def test_another_version_of_the_file_is_recognized(self):
        name = self.file('book.pdf', scan(picture(1)))
        self.read(name)
        self.file('book.pdf', scan(picture(2)))
        self.assertEqual(['第2页的正文'], self.texts(self.read(name)))

    def test_the_same_photo_is_recognized_once(self):
        for name in ('photo.png', 'copy.png'):
            self.assertIn('第7页的正文', self.read(self.file(name, picture(7)))['text'])
        self.assertEqual(1, len(self.recognizer.asked))

    def test_a_damaged_note_is_no_answer(self):
        name = self.file('book.pdf', scan(picture(1)))
        self.read(name)
        [note] = self.kept.rglob('*.json')
        for damage in ('', '{"lines": [["half"', '[]', '{"lines": [[1, "x"]], "shape": "wide"}'):
            with self.subTest(damage):
                note.write_text(damage, encoding='utf-8')
                self.assertEqual(['第1页的正文'], self.texts(self.read(name)))
                self.assertEqual('第1页的正文', json.loads(note.read_text(encoding='utf-8'))['lines'][0][0])

    def test_without_a_folder_nothing_is_kept(self):
        name = self.file('book.pdf', scan(picture(1)))
        for _ in range(2):
            self.read(name, recognized_folder=None)
        self.assertEqual((2, []), (len(self.recognizer.asked), list(self.kept.iterdir())))


class APageThatLiesUpsideDown(Scans):
    def test_it_is_turned_as_a_whole(self):
        name = self.file('book.pdf', scan(picture(1), picture(2, turned=True)))
        self.assertEqual(['第1页的正文', '第2页的正文'], self.texts(self.read(name)))
        # Only the page that could not be read well is looked at twice.
        self.assertEqual(['第1页的正文', 'Pan s ng ag b kr', '第2页的正文'], self.recognizer.asked)

    def test_no_line_is_turned_by_itself(self):
        """The check of single lines took upright ones for turned ones, on slides one in twenty."""
        self.read(self.file('book.pdf', scan(picture(1))))
        self.assertIs(False, self.recognizer.options['Global.use_cls'])

    def test_what_is_bad_in_both_ways_stays_as_it_is(self):
        with mock.patch.object(self.recognizer, 'start', lambda params: lambda pixels: types.SimpleNamespace(
                txts=('blurred',), scores=(0.6,), boxes=[[[1, 1], [50, 1], [50, 9], [1, 9]]])):
            self.recognizer.module.RapidOCR = self.recognizer.start
            self.assertEqual(['blurred'], self.texts(self.read(self.file('book.pdf', scan(picture(1))))))


class TheQueue(unittest.TestCase):
    def test_every_read_is_told_where_the_pages_are_kept_and_nobody_else_names_the_folder(self):
        (ROOT / 'runtime').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT / 'runtime') as folder:
            root = Path(folder).resolve()
            (root / 'note.md').write_text('# Note', encoding='utf-8')
            jobs = document_jobs.DocumentJobs(test_root=root / 'state', python=sys.executable)
            with self.assertRaisesRegex(ValueError, 'document_request_invalid'):
                jobs.submit(root, {'path': 'note.md', 'recognized_folder': str(root)})
            job = jobs.submit(root, {'path': 'note.md', 'engine': 'builtin'})
            with jobs.connect() as db:
                row = db.execute('SELECT * FROM jobs WHERE id=?', (job['job_id'],)).fetchone()
            with mock.patch.object(jobs, '_run_child', return_value={'ok': False}) as run:
                jobs._execute(row)
            self.assertEqual(str(jobs.recognized), run.call_args.args[3]['recognized_folder'])
            self.assertTrue(jobs.recognized.is_dir())


if __name__ == '__main__':
    unittest.main()
