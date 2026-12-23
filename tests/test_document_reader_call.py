"""Every caller in Python asks the document reader in one way (ADR 0103).

The program that passes a request to the queue is played by a small script, so
that it can be slow, silent or wrong. How the callers deal with that is real.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from integration import document_reader_call as call  # noqa: E402
from integration import shared_document_extraction as shared  # noqa: E402
from integration import workspace_documents  # noqa: E402

PROGRAM = '''
import json, sys, time
from pathlib import Path
here = Path(sys.argv[1])
asked = here / 'asked.jsonl'
number = len(asked.read_text('utf-8').splitlines()) if asked.exists() else 0
with asked.open('a', encoding='utf-8') as file:
    file.write(json.dumps(json.loads(sys.stdin.buffer.read())) + chr(10))
does = json.loads((here / 'plan.json').read_text('utf-8'))
does = does[min(number, len(does) - 1)]
if does == 'hangs':
    time.sleep(60)
if does == 'fails':
    sys.exit(3)
sys.stdout.write('no json' if does == 'babbles' else json.dumps(does))
'''
READY = {'ok': True, 'status': 'ready', 'text': 'whole'}
QUEUED = {'ok': True, 'status': 'queued', 'job_id': 'a' * 32}


class Callers(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'program.py').write_text(PROGRAM, encoding='utf-8')
        started = [sys.executable, '-I', str(self.root / 'program.py'), str(self.root)]
        for patch in (mock.patch.object(call, 'command', return_value=started),
                      mock.patch.object(call, 'ANSWER_SECONDS', 3),
                      mock.patch.object(shared, 'runtime_ready', return_value=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def plan(self, *does):
        (self.root / 'asked.jsonl').unlink(missing_ok=True)
        (self.root / 'plan.json').write_text(json.dumps(does), encoding='utf-8')

    def asked(self) -> list[dict]:
        return [json.loads(line) for line in (self.root / 'asked.jsonl').read_text('utf-8').splitlines()]

    def for_a_message(self) -> dict:
        return asyncio.run(workspace_documents.read_managed_document(self.root, 'book.pdf'))

    def for_a_library(self) -> dict:
        try:
            return shared._request(self.root / 'book.pdf', {'action': 'read'}, 60)
        except shared.SharedDocumentError as error:
            return {'ok': False, 'error': {'code': error.code}}

    def each(self):
        for caller in (self.for_a_message, self.for_a_library):
            with self.subTest(caller.__name__):
                yield caller

    def test_a_busy_computer_does_not_end_the_reading(self):
        for caller in self.each():
            self.plan(QUEUED, 'hangs', READY)
            self.assertEqual('whole', caller()['text'])
            # It asked again for the same work and began nothing twice.
            self.assertEqual([None, 'a' * 32, 'a' * 32], [request.get('job_id') for request in self.asked()])

    def test_the_same_failure_has_the_same_name_everywhere(self):
        for caller in self.each():
            for does, name in (('fails', 'document_reader_failed'), ('babbles', 'document_reader_failed'),
                               ([1], 'document_reader_failed'),
                               ({'ok': False, 'error': {'code': 'ENCRYPTED_DOCUMENT'}}, 'ENCRYPTED_DOCUMENT')):
                with self.subTest(does):
                    self.plan(does)
                    self.assertEqual(name, caller()['error']['code'])
            with mock.patch.object(call, 'command', return_value=None):
                self.assertEqual('document_runtime_unavailable', caller()['error']['code'])
            with mock.patch.object(call, 'ANSWER_SECONDS', 0.2):
                self.plan('hangs')
                self.assertEqual('document_timeout', caller()['error']['code'])

    def test_these_are_the_names_of_the_host(self):
        host = (ROOT / 'integration/harness/documents.mjs').read_text(encoding='utf-8')
        for told in (call.unavailable(), call.interrupted(), call.answer(1, b''), call.answer(0, b' ' * (call.MAX_RESULT + 1))):
            self.assertIn(f"'{told['error']['code']}'", host)

    def test_the_program_gets_no_keys(self):
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'secret', 'EDUAGENT_DOCUMENT_MAX_BYTES': '2097152'}):
            environment = call.options()['env']
        self.assertNotIn('OPENAI_API_KEY', environment)
        self.assertEqual('2097152', environment['EDUAGENT_DOCUMENT_MAX_BYTES'])


if __name__ == '__main__':
    unittest.main()
