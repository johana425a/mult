"""A web page saved as a file is read, not its code (ADR 0099)."""
import asyncio
import base64
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'upstream/DeepTutor'), str(ROOT)]

from deeptutor.services.rag.file_routing import FileTypeRouter  # noqa: E402
from deeptutor.services.session import attachment_reading  # noqa: E402
from deeptutor.services.web_source.page_files import SHORT_PAGE, page_to_read  # noqa: E402
from deeptutor.utils import document_extractor as documents  # noqa: E402

LINE = '米氏常数 Km 是反应速率达到最大速率一半时的底物浓度，它只由酶和底物决定，与酶的浓度无关。'
CODE = 'function track(event) { window.dataLayer.push(event); }\n'
PICTURE = 'data:image/png;base64,' + 'iVBORw0KGgo' * 400


def page(words=LINE * 12, *, code=CODE * 700, charset='utf-8'):
    return (
        f'<!DOCTYPE html>\n<!-- saved from url=(0034)https://www.example.com/enzyme.html -->\n'
        f'<html><head><meta charset="{charset}"><title>酶的动力学</title><script>{code}</script>'
        f'<style>.a{{color:red}}</style></head><body><div class="nav"><a href="/">首页</a></div>'
        f'<article><h1>酶的动力学</h1><p>{words}</p><img src="{PICTURE}"><p>完。</p></article></body></html>'
    )


PROGRAM = (
    '<!DOCTYPE html><html><head><title>计时器</title></head><body><h1>计时器</h1><button id="go">开始</button>'
    f'<p>剩下 <span id="left">25:00</span></p><script>{CODE * 700}</script></body></html>'
)


class SavedPagesTests(unittest.TestCase):
    def test_a_page_gives_its_text_and_a_program_nothing(self) -> None:
        text = page_to_read(page())
        self.assertTrue(text.startswith('# 酶的动力学'))
        self.assertIn(LINE * 12, text)
        for code in ('track', 'base64', '<p>', 'color'):
            self.assertNotIn(code, text)
        self.assertEqual(page_to_read(PROGRAM), '')
        # A list of words has no long line at all.
        words = ''.join(f'<tr><td>enzyme {number}</td><td>酶 {number}</td></tr>' for number in range(80))
        self.assertIn('| enzyme 79 | 酶 79 |', page_to_read(f'<table><tr><th>词</th><th>义</th></tr>{words}</table>'))

    def test_a_knowledge_base_takes_in_the_text(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for name, content, charset in (('页.html', page(), 'utf-8'), ('旧页.HTM', page(charset='gb2312'), 'gb18030')):
                file = Path(folder, name)
                file.write_bytes(content.encode(charset))
                with self.subTest(name):
                    self.assertEqual(asyncio.run(FileTypeRouter.read_text_file(str(file))), page_to_read(content))
            file = Path(folder, '计时器.html')
            file.write_text(PROGRAM, encoding='utf-8')
            self.assertEqual(asyncio.run(FileTypeRouter.read_text_file(str(file))), PROGRAM)

    def test_a_message_has_the_text_of_a_page_and_the_code_of_a_short_one(self) -> None:
        def attached(content: str) -> dict:
            data = base64.b64encode(content.encode()).decode()
            with mock.patch.object(documents, '_current_limits', return_value=(10**8, 10**8, 200_000, 200_000)):
                return documents.extract_documents_from_records(
                    [{'id': 'a1', 'type': 'file', 'filename': '页.html', 'base64': data}])[1][0]

        self.assertEqual(attached(page())['extracted_text'], page_to_read(page()))
        self.assertEqual(attached(PROGRAM)['extracted_text'], PROGRAM)
        short = page(code='').replace(PICTURE, '')
        self.assertLess(len(short), SHORT_PAGE)
        self.assertEqual(attached(short)['extracted_text'], short)
        # Everybody else reads a short page as well.
        self.assertEqual(documents.extract_text_from_bytes('页.html', short.encode()), page_to_read(short))

    def test_the_rest_of_an_attached_page_is_the_same_text(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for content in (page(), page(code='').replace(PICTURE, '')):
                file = Path(folder, '页.html')
                file.write_text(content, encoding='utf-8')
                seen = file.stat()
                self.assertEqual(
                    attachment_reading._text_in(str(file), file.name, len(content), seen.st_size),
                    documents.extract_text_from_bytes(file.name, content.encode(), code_of_short_pages=True))


if __name__ == '__main__':
    unittest.main()
