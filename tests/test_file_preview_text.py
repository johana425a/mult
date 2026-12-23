"""A book or a presentation opens as text, also right after it was sent (ADR 0099)."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'upstream' / 'DeepTutor'), str(ROOT / 'tests')]

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from deeptutor.services import storage  # noqa: E402
from deeptutor.utils.document_extractor import extract_text_from_path  # noqa: E402
from test_knowledge_base_as_material import an_epub  # noqa: E402

# The router reads the settings of an installed program while it is imported.
with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
    from deeptutor.api.routers import file_preview, knowledge

LONG = 'ATP synthase turns. ' * 12_000


class AsText(unittest.TestCase):
    def setUp(self):
        (ROOT / 'runtime').mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix='preview-text-', dir=ROOT / 'runtime')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = storage.LocalDiskAttachmentStore(self.root / 'attachments')
        self.copies = self.root / 'copies'
        self.copies.mkdir()
        app = FastAPI()
        app.include_router(file_preview.router, prefix='/api/file-preview')
        self.client = TestClient(app)
        for patch in (mock.patch.object(storage, 'get_attachment_store', lambda: self.store),
                      mock.patch.object(file_preview, '_cache_dir', lambda: self.root / 'cache'),
                      mock.patch.object(tempfile, 'tempdir', str(self.copies))):
            patch.start()
            self.addCleanup(patch.stop)

    def book(self, text: str = LONG) -> bytes:
        file = self.root / 'book.epub'
        an_epub(file, {'Energy': text, 'Outlook': 'The very last sentence.'})
        return file.read_bytes()

    def sent(self, name: str, data: bytes) -> str:
        return asyncio.run(self.store.put(session_id='s1', attachment_id='a1', filename=name, data=data))

    def shown(self, address: str):
        return self.client.get(f'/api/file-preview/text?source={quote(address, safe="")}')

    def in_this_process(self):
        async def read(path, *, timeout, **limits):
            return extract_text_from_path(path, **limits)

        return mock.patch.object(file_preview, 'extract_text_from_path_isolated', read)

    def test_a_book_that_was_just_sent_opens_to_its_end(self):
        shown = self.shown(self.sent('能量.epub', self.book()))
        self.assertEqual(shown.status_code, 200, shown.text[:200])
        self.assertTrue(shown.headers['content-type'].startswith('text/plain'))
        self.assertGreater(len(shown.text), len(LONG) - 1)
        self.assertIn('The very last sentence.', shown.text)
        self.assertNotIn('truncated', shown.text)

    def test_a_file_that_has_no_address_yet(self):
        with self.in_this_process():
            shown = self.client.post(
                '/api/file-preview/text', files={'file': ('../能量.epub', self.book('Mitochondria.'))})
        self.assertEqual(shown.status_code, 200, shown.text)
        self.assertIn('Mitochondria.', shown.text)
        self.assertEqual(list(self.copies.iterdir()), [], 'the copy that was read stayed behind')

    def test_a_file_without_a_text_says_so(self):
        with self.in_this_process():
            for name, data in (('坏了.epub', b'no book'), ('图.png', b'\x89PNG'), ('空.epub', b'')):
                with self.subTest(name):
                    self.assertEqual(self.shown(self.sent(name, data)).status_code, 422)
                    sent = self.client.post('/api/file-preview/text', files={'file': (name, data)})
                    self.assertEqual(sent.status_code, 422)
            self.assertEqual(self.shown('/files/attachments/s1/a2/none.epub').status_code, 404)
            self.assertEqual(self.shown('https://example.com/a.epub').status_code, 400)

        async def slow(*_args, **_limits):
            raise TimeoutError

        with mock.patch.object(file_preview, 'extract_text_from_path_isolated', slow):
            self.assertEqual(self.shown(self.sent('a.epub', b'x')).status_code, 504)

    def test_a_document_of_a_knowledge_base_opens_to_its_end(self):
        (self.root / '讲义.md').write_text(LONG + 'The very last sentence.', encoding='utf-8')

        async def read(path, **limits):
            return extract_text_from_path(path, **limits)

        with mock.patch.object(knowledge, '_resolve_kb_raw_file_or_404', lambda _kb, name: self.root / name), \
                mock.patch.object(knowledge, 'extract_text_from_path_isolated', read):
            shown = asyncio.run(knowledge.serve_kb_raw_file_text_preview('生化', '讲义.md'))
        self.assertTrue(shown.body.decode().endswith('The very last sentence.'))


if __name__ == '__main__':
    unittest.main()
