"""A request whose fields do not fit is refused with a sentence (ADR 0066)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import BaseModel, Field, field_validator  # noqa: E402

with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
    from deeptutor.api.routers import settings

from integration.refused_requests import tell_refused_requests  # noqa: E402

#: The page test of the same name translates these sentences.
SENTENCES = [row[0] for row in json.loads(
    (ROOT / 'upstream/DeepTutor/web/tests/fixtures/refused-requests.json').read_text('utf-8'))]


class Form(BaseModel):
    name: str = Field(default='x', min_length=1, max_length=20)
    pin: str = Field(default='123456', min_length=6)
    share: float = Field(default=0.5, ge=0.25, le=2.0)
    budget: float = Field(default=1, gt=0)
    count: int = 1
    files: list[str] = Field(default_factory=list, max_length=2)
    way: str = 'plain'

    @field_validator('way')
    @classmethod
    def known(cls, value: str) -> str:
        if value != 'plain':
            raise ValueError('Choose a configured task model first.')
        return value


class ARequestThatDoesNotFit(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        tell_refused_requests(app)
        app.include_router(settings.router, prefix='/api/settings')

        @app.post('/form')
        def form(_body: Form):
            return {'ok': True}

        self.page = TestClient(app)

    def refused(self, **fields) -> str:
        answer = self.page.post('/form', json=fields)
        self.assertEqual(answer.status_code, 422)
        self.assertEqual([row['field'] for row in answer.json()['fields']], [f'body.{name}' for name in fields])
        return answer.json()['detail']

    def test_each_kind_has_a_sentence_that_says_what_to_do(self):
        found = [self.refused(**fields) for fields in (
            {'name': 'A' * 21}, {'pin': '12'}, {'name': ''}, {'share': 0.1}, {'share': 5000000}, {'budget': 0},
            {'count': 'x'}, {'count': 1.5}, {'share': None}, {'files': ['a', 'b', 'c']}, {'name': 7},
            {'way': 'other'})]
        self.assertEqual(found, SENTENCES)

    def test_a_fitting_request_goes_through(self):
        self.assertEqual(self.page.post('/form', json={'name': 'A' * 20, 'share': 2}).json(), {'ok': True})

    def test_a_number_beyond_its_limit_in_the_settings(self):
        sizes = {'max_file_mb': 100_000, 'max_total_mb': 200, 'max_chars_per_doc': 200_000, 'max_chars_total': 150_000}
        answer = self.page.put('/api/settings/chat-attachments', json=sizes)
        self.assertEqual(answer.status_code, 422)
        self.assertRegex(answer.json()['detail'], r'^100000 is too large\. The largest number that fits here is \d+\.$')

    def test_both_services_answer_so(self):
        for service in ('portal/app.py', 'upstream/DeepTutor/deeptutor/api/main.py'):
            self.assertIn('\ntell_refused_requests(app)\n', (ROOT / service).read_text('utf-8'))


if __name__ == '__main__':
    unittest.main()
