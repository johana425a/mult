"""Offline restart/retry contracts. Providers and job service are in-memory fakes."""
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

_ROOT = Path(__file__).resolve().parents[1]
_TEMP = _ROOT / 'runtime' / 'test-data'
_TEMP.mkdir(parents=True, exist_ok=True)
os.environ.setdefault('EDUAGENT_DATA', str(_TEMP / 'recovery-module'))
from portal import app as api
from portal.storage import Store
from integration.openmaic_bridge import OpenMAICBridge, OpenMAICError


class RecoveryContracts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='recovery-', dir=_TEMP)
        self.addCleanup(self.temp.cleanup)
        self.original = api.store
        api.store = Store(Path(self.temp.name))
        self.addCleanup(setattr, api, 'store', self.original)
        api.store.insert('materials', {'id': 'material_fixture', 'title': 'fixture', 'filename': 'fixture.md', 'created_at': '2026-10-12'})
        api.store.insert('lessons', {
            'id': 'lesson_fixture', 'material_id': 'material_fixture', 'status': 'interrupted',
            'job_id': 'job_fixture', 'job_attempt_id': 'attempt_old', 'retryable': 1,
            'model_snapshot': json.dumps({'model': 'mock-only'}), 'created_at': '2026-10-12'})
        self.om = AsyncMock()
        self.harness = AsyncMock()
        self.harness.execution_config.return_value = {
            'provider': {'model': 'mock-only', 'base_url': 'http://127.0.0.1:1/v1'},
            'model_snapshot': {'model': 'mock-only'}, 'execution_id': 'exec_fixture'}
        self.patches = [patch.object(api, 'om_bridge', return_value=self.om),
                        patch.object(api, 'harness_bridge', return_value=self.harness)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    async def test_poll_interrupted_is_terminal_without_generation(self):
        self.om.poll.return_value = {'status': 'interrupted', 'attemptId': 'attempt_old',
                                    'retryable': True, 'error': 'Executor restarted', 'done': True}
        await api.generate_lesson('lesson_fixture', resume=True)
        row = api.store.get('lessons', 'lesson_fixture')
        self.assertEqual(row['status'], 'interrupted')
        self.assertEqual(row['retryable'], 1)
        self.om.poll.assert_awaited_once()
        self.om.generate.assert_not_awaited()
        self.om.retry.assert_not_awaited()
        self.harness.execution_config.assert_not_awaited()

    async def test_a_long_lesson_is_watched_to_its_end_and_an_old_fault_is_not_shown_beside_it(self):
        # Two hours at one look every five seconds, with one look that was lost.
        looks = [RuntimeError('connection reset')] + [{'status': 'running', 'message': f'Generating {n}'} for n in range(1440)]
        self.om.poll.side_effect = looks + [{'status': 'succeeded', 'result': {'classroomId': 'class_fixture'}}]
        self.om.classroom.return_value = {'id': 'class_fixture'}
        faults = []

        async def wait(_seconds):
            faults.append(api.store.get('lessons', 'lesson_fixture')['error'])

        with patch.object(api.asyncio, 'sleep', wait):
            await api.generate_lesson('lesson_fixture', resume=True)
        row = api.store.get('lessons', 'lesson_fixture')
        self.assertEqual((row['status'], row['classroom_id']), ('ready', 'class_fixture'))
        self.assertIn('connection reset', faults[0])
        self.assertEqual(set(faults[1:]), {None})

    async def test_explicit_retry_uses_saved_model_and_rejoins_new_attempt(self):
        self.om.retry.return_value = {'jobId': 'job_fixture', 'attemptId': 'attempt_new'}
        self.om.poll.return_value = {'status': 'succeeded', 'attemptId': 'attempt_new',
                                    'result': {'classroomId': 'class_fixture'}, 'retryable': False}
        self.om.classroom.return_value = {'id': 'class_fixture'}
        coroutines = []
        with patch.object(api, 'launch', side_effect=lambda coro, *_: coroutines.append(coro)):
            result = await api.retry_lesson('lesson_fixture', api.RetryLessonInput(attempt_id='attempt_old'))
        self.assertEqual(result['status'], 'generating')
        self.harness.execution_config.assert_awaited_once_with(model_snapshot={'model': 'mock-only'})
        await coroutines[0]
        self.assertEqual(api.store.get('lessons', 'lesson_fixture')['status'], 'ready')
        self.assertEqual(api.store.get('lessons', 'lesson_fixture')['job_attempt_id'], 'attempt_new')
        self.om.generate.assert_not_awaited()
        args = self.om.retry.call_args.args
        self.assertEqual(args[:2], ('job_fixture', 'attempt_old'))

    async def test_stale_click_does_not_resolve_or_send_model(self):
        with self.assertRaises(api.HTTPException) as caught:
            await api.retry_lesson('lesson_fixture', api.RetryLessonInput(attempt_id='outdated_attempt'))
        self.assertEqual(caught.exception.status_code, 409)
        self.harness.execution_config.assert_not_awaited()

    async def test_deleting_cannot_retry(self):
        api.store.begin_lesson_delete('lesson_fixture')
        with self.assertRaises(api.HTTPException) as caught:
            await api.retry_lesson('lesson_fixture', api.RetryLessonInput(attempt_id='attempt_old'))
        self.assertEqual(caught.exception.status_code, 409)
        self.harness.execution_config.assert_not_awaited()

    async def test_legacy_interrupted_has_no_inferred_retry(self):
        self.om.poll.return_value = {'status': 'interrupted', 'attemptId': 'legacy',
                                    'retryable': False, 'done': True}
        await api.generate_lesson('lesson_fixture', resume=True)
        self.assertEqual(api.store.get('lessons', 'lesson_fixture')['retryable'], 0)

    async def test_bridge_retry_only_passes_ids_in_body(self):
        bridge = OpenMAICBridge()
        with patch.object(bridge, '_request', return_value={'attemptId': 'next'}) as request:
            await bridge.retry('job_fixture', 'attempt_old', {
                'model': 'mock-only', 'model_snapshot': {'model': 'mock-only'},
                'api_key': 'fake-secret-not-real', 'tts_enabled': False})
        args = request.call_args.args
        self.assertEqual(args[2], {'jobId': 'job_fixture', 'retry': True, 'retryFromAttempt': 'attempt_old'})
        self.assertNotIn('fake-secret', json.dumps(args[2]))
        self.assertNotIn('x-api-key', args[3])

    async def test_a_lesson_waits_for_a_classroom_service_that_is_being_started(self):
        with socket.socket() as free:
            free.bind(('127.0.0.1', 0))
            port = free.getsockname()[1]
        received = []

        class Classroom(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(503 if len(received) > 1 else 200)
                self.end_headers()
                self.wfile.write(b'{"jobId": "job_fixture"}')

            def log_message(self, *_args):
                pass

        servers, pauses = [], []

        async def pause(seconds):
            pauses.append(seconds)
            if len(pauses) == 3:
                servers.append(HTTPServer(('127.0.0.1', port), Classroom))
                threading.Thread(target=servers[0].serve_forever, daemon=True).start()

        bridge = OpenMAICBridge(f'http://127.0.0.1:{port}')
        try:
            with patch('integration.openmaic_bridge.asyncio.sleep', pause):
                self.assertEqual(await bridge.generate('Explain osmosis', job_id='job_fixture'), {'jobId': 'job_fixture'})
                # A service that answered may have begun: the second lesson is not sent twice.
                with self.assertRaises(OpenMAICError):
                    await bridge.generate('Explain diffusion')
        finally:
            for server in servers:
                server.shutdown()
                server.server_close()
        self.assertEqual((len(pauses), [body['requirement'] for body in received]), (3, ['Explain osmosis', 'Explain diffusion']))
        with patch('integration.openmaic_bridge.START_WAIT_S', 0), self.assertRaises(OpenMAICError):
            await bridge.retry('job_fixture', 'attempt_old', {'model': 'mock-only'})

    async def test_every_header_of_a_lesson_is_read_by_the_classroom(self):
        # An update of the classroom once lost the header that names the chosen
        # model: every lesson came from the app's default model, whatever its page said.
        narration = {'tts_enabled': True, 'tts_provider': 'openai-tts', 'tts_api_key': 'fake',
                     'tts_base_url': 'https://voice.example/v1'}
        chosen = {'model': 'mock-only', 'model_snapshot': {'model': 'mock-only'}, 'execution_id': 'dsexec_1'}
        own = {'model': 'mock-only', 'api_key': 'fake', 'base_url': 'https://model.example/v1'}
        sent = {*OpenMAICBridge._headers({**chosen, **narration}), *OpenMAICBridge._headers({**own, **narration})}
        self.assertIn('x-deepsteam-model-snapshot', sent)
        reader = (_ROOT / 'upstream/OpenMAIC/lib/server/contest-provider.ts').read_text(encoding='utf-8')
        for name in sorted(sent - {'Content-Type'}):
            with self.subTest(header=name):
                self.assertIn(f"read('{name}')", reader)

    async def test_completed_task_rejects_retry(self):
        api.store.update('lessons', 'lesson_fixture', status='ready')
        with self.assertRaises(api.HTTPException):
            await api.retry_lesson('lesson_fixture', api.RetryLessonInput(attempt_id='attempt_old'))


if __name__ == '__main__':
    unittest.main()
