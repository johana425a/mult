"""ADR 0021: the portal forwards graded classroom answers to the learning record.

No model or DeepTutor process runs here; the DeepTutor bridge is a fixture that
records what it receives and can be made unavailable.
"""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi.testclient import TestClient
from portal.storage import Store


def answer(**overrides):
    value = {'scene_id': 'scene-final', 'attempt_id': 'attempt-1', 'question_id': 'q1',
             'question_type': 'short_answer', 'question': 'Why does ATP synthase rotate?',
             'user_answer': 'Protons flow through it.', 'earned': 6, 'points': 10,
             'comment': 'Misses the rotary mechanism.', 'final_check': True,
             'mastery_path_id': 'forged-path', 'objective_id': 'forged-objective'}
    value.update(overrides)
    return value


class ClassroomEvidencePortalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='classroom-evidence-')
        self.addCleanup(self.temp.cleanup)
        with patch.dict(os.environ, {'EDUAGENT_DATA': self.temp.name}):
            self.api = importlib.import_module('portal.app')
        self.store = Store(Path(self.temp.name))
        harness = MagicMock()
        harness.authenticate_internal.side_effect = lambda value: value == 'Bearer fixture-service-token'
        harness.execution_config = AsyncMock(return_value={
            'provider': {'model': 'm', 'base_url': 'http://127.0.0.1:1/v1'}, 'execution_id': 'e',
            'model_snapshot': {}, 'resolved_model': {}})
        for item in (patch.object(self.api, 'store', self.store),
                     patch.object(self.api, 'harness_bridge', return_value=harness)):
            item.start()
            self.addCleanup(item.stop)
        self.bridge = AsyncMock()
        self.bridge.record_classroom_answers.return_value = {'recorded': [{'question_id': 'q1', 'new': True}]}
        dt = patch.object(self.api, 'dt_bridge', return_value=self.bridge)
        dt.start()
        self.addCleanup(dt.stop)
        self.client = TestClient(self.api.app)
        self.headers = {'authorization': 'Bearer fixture-service-token'}
        self.store.insert('materials', {'id': 'mat1', 'title': 'Notes', 'created_at': 'x'})

    def lesson(self, **fields):
        item = {'id': 'lesson1', 'title': 'Oxidative phosphorylation', 'material_id': 'mat1', 'goal': 'g',
                'status': 'ready', 'classroom_id': 'room_1', 'created_at': 'x', 'updated_at': 'x', **fields}
        self.store.insert('lessons', item)

    def post(self, body, headers=None):
        return self.client.post('/api/harness/internal/classroom-evidence', json=body,
                                headers=self.headers if headers is None else headers)

    def test_the_workbench_gets_the_learner_instructions(self):
        """ADR 0028: one owner in Python; the TypeScript side only forwards the messages."""
        url = '/api/harness/internal/learner-requirements'
        body = {'messages': ['以后不要用表格', '什么是 Km？']}
        response = self.client.post(url, json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('1. 以后不要用表格', response.json()['block'])
        self.assertEqual(self.client.post(url, json={'messages': ['什么是 Km？']}, headers=self.headers).json(), {'block': ''})
        self.assertIn(self.client.post(url, json=body, headers={}).status_code, (401, 403))

    def test_a_lesson_made_for_an_objective_links_its_answers_to_it(self):
        self.lesson(mastery_path_id='cell', objective_id='atp', objective_name='ATP synthase', objective_workspace_id='ws_848')
        response = self.post({'classroom_id': 'room_1', 'answers': [answer()]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['lesson_id'], 'lesson1')
        (sent,), workspace = self.bridge.record_classroom_answers.await_args.args
        self.assertEqual(workspace, 'ws_848', 'answers go to the workspace that owns the path')
        # The portal's own record decides the link; the classroom cannot choose it.
        self.assertEqual((sent['mastery_path_id'], sent['objective_id']), ('cell', 'atp'))
        self.assertEqual(sent['lesson_title'], 'Oxidative phosphorylation')
        self.assertEqual(sent['classroom_id'], 'room_1')

    def test_an_unlinked_or_unknown_classroom_records_without_a_link(self):
        self.lesson()
        self.post({'classroom_id': 'room_1', 'answers': [answer()]})
        (sent,), workspace = self.bridge.record_classroom_answers.await_args.args
        self.assertNotIn('mastery_path_id', sent)
        self.assertEqual(workspace, '')
        response = self.post({'classroom_id': 'demo_room', 'lesson_title': 'Imported', 'answers': [answer()]})
        self.assertEqual(response.status_code, 200)
        (sent,) = self.bridge.record_classroom_answers.await_args.args[0]
        self.assertEqual(sent['lesson_title'], 'Imported')
        self.assertNotIn('objective_id', sent)

    def test_a_claim_without_a_lookup_gets_the_note(self):
        def note(tools, headers=self.headers):
            return self.client.post('/api/harness/internal/evidence-note', headers=headers,
                                    json={'answer': '以上内容已核实。', 'tools': tools})
        self.assertIn('未经查证', note([]).json()['note'])
        self.assertEqual(note(['web_search']).json(), {'note': ''})
        self.assertEqual(note([], headers={}).status_code, 401)

    def test_only_the_classroom_service_may_report(self):
        self.assertEqual(self.post({'classroom_id': 'room_1', 'answers': [answer()]}, headers={}).status_code, 401)
        self.bridge.record_classroom_answers.assert_not_awaited()

    def test_malformed_reports_are_rejected(self):
        for body in ({'classroom_id': '../x', 'answers': [answer()]}, {'classroom_id': 'room_1', 'answers': []},
                     {'classroom_id': 'room_1', 'answers': [answer()] * 21}, ['not', 'an', 'object']):
            self.assertEqual(self.post(body).status_code, 422, body)
        self.bridge.record_classroom_answers.assert_not_awaited()

    def test_an_unavailable_learning_record_asks_the_classroom_to_resend(self):
        self.bridge.record_classroom_answers.side_effect = httpx.ConnectError('down')
        self.assertEqual(self.post({'classroom_id': 'room_1', 'answers': [answer()]}).status_code, 503)

    def test_lesson_creation_keeps_the_objective_it_was_made_for(self):
        with patch.object(self.api, 'launch'), patch.object(self.api, 'generate_lesson', new=lambda *a, **k: None):
            response = self.client.post('/api/lessons', json={'material_id': 'mat1', 'title': 'ATP', 'goal': 'Learn ATP synthase',
                                                              'mastery_path_id': 'cell', 'objective_id': 'atp', 'objective_name': 'ATP synthase',
                                                              'objective_workspace_id': 'ws_848'})
        self.assertEqual(response.status_code, 202, response.text)
        saved = self.store.get('lessons', response.json()['id'])
        self.assertEqual((saved['mastery_path_id'], saved['objective_id'], saved['objective_name'], saved['objective_workspace_id']),
                         ('cell', 'atp', 'ATP synthase', 'ws_848'))
        bad = self.client.post('/api/lessons', json={'material_id': 'mat1', 'title': 'x', 'goal': 'y', 'objective_id': 'a b'})
        self.assertEqual(bad.status_code, 422)


if __name__ == '__main__':
    unittest.main()
