"""Offline tests for a chat waiting on a question shared with the Harness panel."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'runtime' / 'deeptutor-packages'))

from integration import harness_execution as client
from integration import harness_turn as turns


ARGS = dict(owner='learner', workspace_id='space', source='chat', text='teach', task_key='turn')
ACTIVE = {'id': 'task', 'run_id': 'first', 'status': 'running'}
ADMITTED = {'task': ACTIVE}
DONE = {'task': {**ACTIVE, 'status': 'completed'}}


def waiting(*ids):
    return {'task': {**ACTIVE, 'status': 'awaiting_input'},
            'capabilities': {'pending_questions': [{'id': i} for i in ids]}}


class CompanionWaitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = client.ExecutionClient(transport=Mock())

    async def test_external_answer_restores_native_waiter_before_next_question(self):
        cleanup = []
        queue = asyncio.Queue()

        async def waiter():
            try:
                return await queue.get()
            finally:
                # Model the executor's asynchronous waiting_input -> running CAS.
                await asyncio.sleep(0)
                cleanup.append('running')

        runtime = SimpleNamespace(wait_for_user_reply=waiter)
        entry = {'context': SimpleNamespace(runtime=runtime), 'dispatch_lock': asyncio.Lock(),
                 'model_binding': (object(), {}, {}, 'workspace')}
        calls = []

        async def dispatch(*args, **_options):
            self.assertTrue(entry['dispatch_lock'].locked())
            await runtime.wait_for_user_reply()

        async def question(record):
            self.assertIs(runtime.wait_for_user_reply, waiter)
            self.assertFalse(entry['dispatch_lock'].locked())
            calls.append(record['id'])
            if record['id'] == 'new':
                self.assertEqual(cleanup, ['running'])
                queue.put_nowait({'answers': ['chosen']})
            captured = []
            try:
                await turns._invoke(entry, 'ask_user', {}, record['id'], capture=captured)
            except asyncio.CancelledError as exc:
                self.assertEqual(exc.args, ('harness_question_settled',))
                raise
            return captured[0]

        first = {**waiting('old', 'also-closed'), 'events': [{'seq': 1}], 'next_seq': 1}
        replacement = {**waiting('new'), 'events': [{'seq': 1}, {'seq': 2}], 'next_seq': 2}
        request = self.client.request = AsyncMock(side_effect=[ADMITTED, first, replacement, {}, DONE])
        event = AsyncMock()
        with patch.object(turns, '_dispatch_surface_tool', dispatch):
            result = await asyncio.wait_for(self.client.execute(**ARGS, on_question=question, on_event=event), 4)
        self.assertEqual(result, DONE['task'])
        self.assertEqual(calls, ['old', 'new'])
        self.assertEqual(cleanup, ['running', 'running'])
        self.assertIs(runtime.wait_for_user_reply, waiter)
        self.assertFalse(entry['dispatch_lock'].locked())
        self.assertEqual([c.args[0]['seq'] for c in event.await_args_list], [1, 2])
        self.assertIn('/task?owner=learner&after_seq=1', request.await_args_list[2].args[1])
        self.assertEqual(request.await_args_list[3].args, ('POST', '/task/answer',
            {'owner': 'learner', 'question_id': 'new', 'answers': ['chosen'], 'run_id': 'first'}))
        self.assertIn('after_seq=2', request.await_args.args[1])

    async def test_terminal_state_releases_wait_without_answer_or_stop(self):
        closed = asyncio.Event()

        async def question(record):
            try:
                await asyncio.Future()
            finally:
                closed.set()

        final = {'task': {**ACTIVE, 'status': 'cancelled'}, 'capabilities': None}
        request = self.client.request = AsyncMock(side_effect=[ADMITTED, waiting('ask'), final])
        result = await asyncio.wait_for(self.client.execute(**ARGS, on_question=question), 4)
        self.assertTrue(closed.is_set())
        self.assertEqual(result, final['task'])
        self.assertEqual([c.args[0] for c in request.await_args_list], ['POST', 'GET', 'GET'])

    async def test_stop_during_external_settlement_joins_native_cleanup(self):
        closing, release, restored = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def question(record):
            try:
                await asyncio.Future()
            finally:
                closing.set()
                await release.wait()
                restored.set()

        closed = {'task': ACTIVE, 'capabilities': {'pending_questions': []}}
        request = self.client.request = AsyncMock(side_effect=[ADMITTED, waiting('ask'), closed, {}])
        turn = asyncio.create_task(self.client.execute(**ARGS, on_question=question))
        try:
            await asyncio.wait_for(closing.wait(), 4)
        finally:
            turn.cancel()
            await asyncio.sleep(0)
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await turn
        self.assertTrue(restored.is_set())
        self.assertEqual(request.await_args.args[1], '/cancel-admission')

    async def test_network_or_incomplete_snapshot_does_not_close_or_answer(self):
        release = asyncio.Event()
        interrupted = asyncio.Event()

        async def question(record):
            await release.wait()
            return {'cancel': True}

        async def blocked_poll():
            release.set()
            try:
                await asyncio.Future()
            finally:
                interrupted.set()

        replies = iter([ADMITTED, waiting('ask'), client.HarnessError('offline', 'retry', 503),
                        {'task': ACTIVE, 'capabilities': None}, {'task': ACTIVE, 'capabilities': {}},
                        waiting('ask'), blocked_poll, {}, DONE])

        async def request(method, path, body=None):
            value = next(replies)
            if isinstance(value, Exception):
                raise value
            if method == 'POST' and path:
                self.assertTrue(interrupted.is_set())
                self.assertEqual(path, '/task/answer')
                self.assertEqual(body, {'owner': 'learner', 'question_id': 'ask', 'cancel': True, 'run_id': 'first'})
            return await value() if callable(value) else value

        self.client.request = AsyncMock(side_effect=request)
        callback = AsyncMock(side_effect=question)
        result = await asyncio.wait_for(self.client.execute(**ARGS, on_question=callback), 8)
        callback.assert_awaited_once()
        self.assertTrue(interrupted.is_set())
        self.assertEqual(result, DONE['task'])

    async def test_caller_cancel_releases_both_waits_and_stops_admission_once(self):
        polling = asyncio.Event()
        closed = set()

        async def hold(label):
            try:
                await asyncio.Future()
            finally:
                await asyncio.sleep(0)
                closed.add(label)

        async def request(method, path, body=None):
            if path == '/cancel-admission':
                self.assertEqual(closed, {'reply', 'watch'})
                return {}
            if not path:
                return ADMITTED
            if self.client.request.await_count == 2:
                return waiting('ask')
            polling.set()
            await hold('watch')

        self.client.request = AsyncMock(side_effect=request)
        turn = asyncio.create_task(self.client.execute(**ARGS, on_question=lambda record: hold('reply')))
        try:
            await asyncio.wait_for(polling.wait(), 4)
        finally:
            turn.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await turn
        self.assertEqual(closed, {'reply', 'watch'})
        self.assertEqual([c.args[1] for c in self.client.request.await_args_list if c.args[0] == 'POST'],
                         ['', '/cancel-admission'])
        self.assertEqual(self.client.request.await_args.args[2], {
            'owner': 'learner', 'source': 'chat', 'task_key': 'turn', 'run_id': 'first'})

    async def test_new_run_does_not_receive_or_cancel_old_reply(self):
        changed = {'task': {**ACTIVE, 'run_id': 'second'}, 'capabilities': {'pending_questions': []}}
        request = self.client.request = AsyncMock(side_effect=[ADMITTED, waiting('ask'), changed])
        with self.assertRaises(client.HarnessError) as caught:
            await asyncio.wait_for(self.client.execute(**ARGS, on_question=lambda record: asyncio.sleep(30)), 4)
        self.assertEqual(caught.exception.code, 'execution_run_changed')
        self.assertEqual([c.args[0] for c in request.await_args_list], ['POST', 'GET', 'GET'])


class NativeWaitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError('offline only')))
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {name: home for name in (
            'DEEPTUTOR_HOME', 'DEEPTUTOR_WORKSPACE_ROOT', 'DEEPSTEAM_STATE_ROOT',
            'HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA',
        )}))
        self.enterContext(patch.dict(os.environ, LITELLM_LOCAL_MODEL_COST_MAP='True',
                                     DEEPTUTOR_VERSION_CHECK_ENABLED='false'))
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(home)
        self.enterContext(patch.object(sys, 'path', [str(ROOT / 'tests'), *sys.path]))

    async def test_settlement_closes_only_its_card_without_faking_a_reply(self):
        import test_harness_turn_controls as controls

        fixture = controls.NativeTurnTests('test_cancel_while_waiting_restores_waiter')
        controls.NativeTurnTests.setUpClass()
        self.addCleanup(controls.NativeTurnTests.doClassCleanups)
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.tearDown)

        async def parked():
            await asyncio.Future()

        waiter = fixture.context.runtime.wait_for_user_reply = AsyncMock(side_effect=parked)
        page = waiting('ask')
        page['capabilities']['pending_questions'][0]['questions'] = [{'id': 'topic', 'question': 'Topic?'}]
        request = AsyncMock(side_effect=[ADMITTED, page, {**DONE, 'task': {**DONE['task'], 'result': 'done'}}])
        with patch.object(client.ExecutionClient, 'request', request):
            await asyncio.wait_for(fixture.pipeline.run(fixture.context, fixture.stream), 8)
        self.assertIs(fixture.context.runtime.wait_for_user_reply, waiter)
        waiter.assert_awaited_once()
        events = [e.metadata for e in fixture.stream._history if e.metadata.get('ask_user_resolved')]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['ask_user_tool_call_id'], 'ask:0')
        self.assertNotIn('answers', events[0])
        self.assertNotIn('reply_preview', events[0])
        self.assertEqual([c.args[0] for c in request.await_args_list], ['POST', 'GET', 'GET'])

    async def test_cancellation_during_park_discards_late_reply_and_reopens_next_pause(self):
        import test_cross_session as sessions
        from deeptutor.core.stream import StreamEvent, StreamEventType
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        fixture = sessions.SessionTests()
        store = fixture.store = SQLiteSessionStore(Path.cwd() / 'session.db')
        await store.create_session(session_id='s')
        execution = await fixture._start()
        runtime = fixture.runtime
        history = SimpleNamespace(conversation_history=[], conversation_summary='', context_text='',
                                  token_count=0, budget=100)
        runtime._create_context_builder = lambda: SimpleNamespace(build=AsyncMock(return_value=history))
        runtime._maybe_generate_session_title = AsyncMock()
        committed, release = asyncio.Event(), asyncio.Event()
        real_get = store.get_turn
        observed = []

        async def slow_read(*args, **kwargs):
            row = await real_get(*args, **kwargs)
            if row and row['status'] == 'waiting_input' and not committed.is_set():
                committed.set()
                await release.wait()
            return row

        async def engine(context):
            old = asyncio.create_task(context.runtime.wait_for_user_reply())
            await asyncio.wait_for(committed.wait(), 3)
            await runtime.submit_user_reply('t', text='expired')
            old.cancel('harness_question_settled')
            await asyncio.sleep(0)
            release.set()
            await asyncio.gather(old, return_exceptions=True)
            observed.append(((await real_get('t'))['status'], execution.awaiting_user_reply,
                             runtime._reply_queues['t'].empty()))
            yield StreamEvent(type=StreamEventType.TOOL_RESULT, source='chat', metadata={
                'tool': 'ask_user', 'tool_call_id': 'next',
                'tool_metadata': {'ask_user': {'questions': [{'id': 'topic'}]}},
            })
            await runtime.submit_user_reply('t', text='current')
            current = await asyncio.wait_for(context.runtime.wait_for_user_reply(), 3)
            observed.append(current['text'])
            yield StreamEvent(type=StreamEventType.CONTENT, source='chat', content='done')

        runtime.turn_engine = SimpleNamespace(execute=engine)
        with patch.object(store, 'get_turn', slow_read), \
                patch('deeptutor.services.workspace.activity.data_activity', nullcontext), \
                patch('deeptutor.runtime.memory_reclaim.schedule_memory_reclaim'), \
                patch('deeptutor.services.storage.get_attachment_store', return_value=SimpleNamespace()):
            execution.task = asyncio.create_task(runtime._run_turn(execution))
            await asyncio.wait_for(execution.task, 12)
        self.assertEqual(observed, [('running', False, True), 'current'])
        self.assertEqual((await store.get_turn('t'))['status'], 'completed')


if __name__ == '__main__':
    unittest.main()
