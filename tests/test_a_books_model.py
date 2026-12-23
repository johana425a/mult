"""A book goes on with its model, whatever became of the settings meanwhile (ADR 0043).

The settings, the choice of the model and the naming of the failure are real.
No request is sent.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]

SENTENCE = ('The model this book is written with was removed or replaced in the settings. '
            'Choose its model again at the top of the book, then go on.')
CHAT = {'id': 'm1', 'name': 'deepseek-chat', 'model': 'deepseek-chat'}


def connection(model: dict, **changed) -> dict:
    return {'id': 'p1', 'name': 'DeepSeek', 'binding': 'deepseek', 'base_url': 'https://api.deepseek.com',
            'api_key': 'a key', 'models': [model], **changed}


class ABookFromBefore(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory(prefix='books-model-', ignore_cleanup_errors=True)
        self.addCleanup(home.cleanup)
        place = mock.patch.dict(os.environ, {'DEEPTUTOR_HOME': home.name})
        place.start()
        self.addCleanup(place.stop)
        self.settings(connection(CHAT))
        self.book = SimpleNamespace(llm_selection=None, metadata={})
        from deeptutor.book.model_selection import apply_book_model_snapshot, book_model_scope

        self.scope = book_model_scope
        with self.scope(self.book) as begun:
            apply_book_model_snapshot(self.book, begun)

    @staticmethod
    def settings(*connections: dict) -> None:
        from deeptutor.services.config import get_model_catalog_service

        service = get_model_catalog_service()
        catalog = service.load()
        first = connections[0] if connections else {'id': None, 'models': [{'id': None}]}
        catalog['services']['llm'] = {
            **catalog['services'].get('llm', {}), 'profiles': list(connections),
            'active_profile_id': first['id'], 'active_model_id': first['models'][0]['id']}
        service.save(catalog)

    def goes_on_with(self) -> str:
        with self.scope(self.book) as state:
            return state['resolved_model']['model']

    def test_goes_on_after_a_change_of_its_models_settings(self):
        for name, changed in (
            ('another key', connection(CHAT, api_key='another key')),
            ('another address', connection(CHAT, base_url='https://proxy.example.org/v1')),
            ('another limit', connection({**CHAT, 'context_window': 64000})),
            ('another thinking strength', connection({**CHAT, 'reasoning_effort': 'low'})),
        ):
            with self.subTest(name):
                self.settings(changed)
                self.assertEqual('deepseek-chat', self.goes_on_with())

    def test_goes_on_after_an_update_that_knows_more_about_the_model(self):
        # r11.7 wrote this down for a model whose thinking strength it did not know.
        begun = self.book.metadata['generation_model']
        begun.update(configuration_revision='written by r11.7', reasoning_effort=None)
        self.book.metadata['generation_model_selection'].pop('reasoning_effort', None)
        self.assertEqual('deepseek-chat', self.goes_on_with())

    def test_asks_when_its_model_was_removed_or_replaced(self):
        from deeptutor.book.errors import BookModelGone
        from deeptutor.book.failures import model_failure

        for name, connections in (
            ('another model in its place', [connection({**CHAT, 'model': 'deepseek-v4-pro', 'name': 'V4'})]),
            ('the model was removed', [connection({**CHAT, 'id': 'm2'})]),
            ('the connection was removed', [connection(CHAT, id='p2')]),
            ('nothing is connected', []),
        ):
            with self.subTest(name):
                self.settings(*connections)
                with self.assertRaises(BookModelGone) as stopped:
                    self.goes_on_with()
                failure = model_failure(stopped.exception)
                self.assertEqual(('model_selection_required', SENTENCE), (failure.code, failure.message))
                # No other chapter would fare better, so the run stops and says so.
                self.assertTrue(failure.lasting)

    def test_the_reader_chooses_again_and_it_goes_on(self):
        from deeptutor.book.model_selection import apply_book_model_snapshot

        self.settings(connection({**CHAT, 'model': 'deepseek-v4-pro', 'name': 'V4'}))
        # What the choice at the top of the book does (BookEngine.prepare_model_selection).
        self.book.metadata = {}
        with self.scope(self.book) as chosen:
            apply_book_model_snapshot(self.book, chosen)
        self.assertEqual('deepseek-v4-pro', self.goes_on_with())


if __name__ == '__main__':
    unittest.main()
