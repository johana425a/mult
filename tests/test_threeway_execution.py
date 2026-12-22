"""Offline checks for task identity, cross-view answers and cancellation."""
import ast
import asyncio
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'runtime' / 'deeptutor-packages'))
from integration.harness_bridge import HarnessBridge
from integration.harness_execution import ExecutionClient, HarnessError


ARGS = dict(owner='owner', workspace_id='space', source='chat', text='fixture', task_key='key')
QUEUED = {'id': 'task', 'status': 'queued'}
ACTIVE = {'id': 'task', 'status': 'running', 'run_id': 'first'}
NEXT = {**ACTIVE, 'run_id': 'next'}
DONE = {'task': {**ACTIVE, 'status': 'completed'}}


def pending(*ids):
    return {'task': {**ACTIVE, 'status': 'awaiting_input'},
            'capabilities': {'pending_questions': [{'id': name} for name in ids]}}


def portal_routes(host):
    # Use the shipped request parsers and bridge without starting the app.
    path = ROOT / 'portal' / 'app.py'
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    names = {'workspace_input', 'workspace_identifier', 'internal_execution_task_action',
             'internal_execution_task_cancel_admission'}
    tree.body = [node for node in tree.body if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))
                 and node.name in names]
    for node in tree.body:
        node.decorator_list = []
    bridge = HarnessBridge(None, transport=SimpleNamespace(host=host))
    scope = dict(json=json, re=re, Request=object, HarnessError=HarnessError, urlencode=urlencode,
                 authenticate_service=Mock(), harness_bridge=lambda: bridge,
                 execution_host=host, TASK_BODY_LIMIT=1024 * 1024)
    exec(compile(tree, str(path), 'exec'), scope)
    return SimpleNamespace(**{name: scope[name] for name in names})


def envelope(body):
    return SimpleNamespace(body=AsyncMock(return_value=json.dumps(body).encode()))


class PollingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError('offline only')))
        self.client = ExecutionClient(transport=Mock())

    async def test_progress_cannot_switch_to_another_run_or_task(self):
        for changed in (NEXT, QUEUED, {**ACTIVE, 'id': 'another'}):
            with self.subTest(changed=changed):
                first = {'task': ACTIVE, 'events': [{'seq': 2}], 'next_seq': 2}
                other = {**pending('not-ours'), 'task': changed, 'events': [{'seq': 3}],
                         'live_response': {'text': 'not ours'}}
                request = self.client.request = AsyncMock(side_effect=[{'task': QUEUED}, first, other])
                task, event, live, question = Mock(), AsyncMock(), AsyncMock(), AsyncMock()
                with self.assertRaises(HarnessError) as error:
                    await self.client.execute(**ARGS, on_task=task, on_event=event,
                                              on_live=live, on_question=question)
                self.assertEqual(error.exception.code, 'execution_run_changed')
                self.assertEqual([c.args[0] for c in task.call_args_list], [QUEUED, ACTIVE])
                event.assert_awaited_once_with({'seq': 2})
                live.assert_not_awaited()
                question.assert_not_awaited()
                self.assertEqual([c.args[0] for c in request.await_args_list], ['POST', 'GET', 'GET'])

    async def test_resume_can_assign_a_new_run_to_the_same_task(self):
        old = {**ACTIVE, 'status': 'interrupted'}
        final = {**NEXT, 'status': 'completed'}
        for admitted in (QUEUED, NEXT):
            with self.subTest(admitted=admitted):
                request = self.client.request = AsyncMock(side_effect=[
                    {'task': old, 'reused': True}, {'task': admitted}, {'task': final}])
                result = await self.client.execute(**ARGS, interaction={'context_ref': 'new'})
                self.assertEqual(result, final)
                self.assertEqual(request.await_args_list[1].args[1], '/task/resume')

    async def test_rebind_cannot_change_run_and_resume_cannot_change_task(self):
        for before, after in ((ACTIVE, NEXT),
                              ({**ACTIVE, 'status': 'failed'}, {**NEXT, 'id': 'another'})):
            with self.subTest(before=before):
                request = self.client.request = AsyncMock(side_effect=[
                    {'task': before, 'reused': True}, {'task': after}])
                task = Mock()
                with self.assertRaises(HarnessError) as error:
                    await self.client.execute(**ARGS, interaction={'context_ref': 'new'}, on_task=task)
                self.assertEqual(error.exception.code, 'execution_run_changed')
                self.assertEqual(request.await_count, 2)
                task.assert_not_called()

    async def test_refresh_siblings_after_stale_or_successful_answer(self):
        for receipt in ({}, HarnessError('QUESTION_STALE', 'gone'),
                        HarnessError('question_no_longer_pending', 'gone')):
            with self.subTest(receipt=receipt):
                request = self.client.request = AsyncMock(side_effect=[
                    {'task': ACTIVE}, pending('first', 'expired'), receipt,
                    pending('first', 'current'), {}, DONE])
                question = AsyncMock(return_value={'answers': []})
                await self.client.execute(**ARGS, on_question=question)
                self.assertEqual([c.args[0]['id'] for c in question.await_args_list], ['first', 'current'])
                self.assertEqual([c.args[2]['question_id'] for c in request.await_args_list
                                  if c.args[1] == '/task/answer'], ['first', 'current'])
                self.assertEqual(request.await_args_list[3].args[0], 'GET')

    async def test_stop_targets_only_the_observed_run(self):
        for admitted in (QUEUED, ACTIVE):
            with self.subTest(admitted=admitted):
                polling = asyncio.Event()
                host = AsyncMock(return_value={'cancelled': False, 'stale': True})
                routes = portal_routes(host)

                async def request(method, path, body=None):
                    if not path:
                        return {'task': admitted}
                    if path == '/cancel-admission':
                        return await routes.internal_execution_task_cancel_admission(envelope(body))
                    polling.set()
                    await asyncio.Future()

                self.client.request = AsyncMock(side_effect=request)
                turn = asyncio.create_task(self.client.execute(**ARGS))
                await asyncio.wait_for(polling.wait(), 3)
                turn.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await turn
                expected = {'owner': 'owner', 'source': 'chat', 'task_key': 'key'}
                if admitted == ACTIVE:
                    expected['run_id'] = 'first'
                self.assertEqual(self.client.request.await_args.args, ('POST', '/cancel-admission', expected))
                self.assertEqual(self.client.request.await_count, 3)
                host.assert_awaited_once_with('POST', '/execution-tasks/cancel-admission', expected)

    async def test_answer_rechecks_run_after_local_reply_before_host_delivery(self):
        for expected, current in (('first', 'next'), ('first', None), ('first', 'first'), (None, None)):
            with self.subTest(expected=expected, current=current):
                # The same question ID is deliberately present in both snapshots.
                initial, now = pending('topic'), pending('topic')
                initial['task']['run_id'] = expected
                now['task'].update(run_id=current, session_id='session')
                host = AsyncMock(side_effect=[now, {'accepted': True}])
                routes = portal_routes(host)
                pages = iter([{'task': initial['task']}, initial, {'task': {**DONE['task'], 'run_id': expected}}])

                async def request(method, path, body=None):
                    if path == '/task/answer':
                        return await routes.internal_execution_task_action(envelope(body), 'task', 'answer')
                    return next(pages)

                self.client.request = AsyncMock(side_effect=request)
                answer = AsyncMock(return_value={'answers': [{'id': 'q', 'selected': ['yes']}]})
                if expected != current:
                    with self.assertRaises(HarnessError) as error:
                        await self.client.execute(**ARGS, on_question=answer)
                    self.assertEqual(error.exception.code, 'execution_run_changed')
                    host.assert_awaited_once_with('GET', '/execution-tasks/task?owner=owner')
                else:
                    await self.client.execute(**ARGS, on_question=answer)
                    host.assert_awaited_with('POST', '/sessions/session/questions/topic', answer.return_value)
                payload = self.client.request.await_args_list[2].args[2]
                self.assertEqual(payload.get('run_id'), expected)
                self.assertEqual('run_id' in payload, expected is not None)

    async def test_malformed_run_cannot_become_unscoped_stop_or_answer(self):
        host = AsyncMock()
        routes = portal_routes(host)
        for malformed in (None, '', True, '../other', 'x' * 101):
            with self.subTest(run_id=malformed):
                stop = dict(owner='owner', source='chat', task_key='key', run_id=malformed)
                answer = dict(owner='owner', question_id='topic', run_id=malformed, cancel=True)
                with self.assertRaises(HarnessError):
                    await routes.internal_execution_task_cancel_admission(envelope(stop))
                with self.assertRaises(HarnessError):
                    await routes.internal_execution_task_action(envelope(answer), 'task', 'answer')
        host.assert_not_awaited()

    async def test_stop_during_foreign_run_cleanup_cannot_cancel_successor(self):
        closing, release = asyncio.Event(), asyncio.Event()

        async def question(record):
            try:
                await asyncio.Future()
            finally:
                closing.set()
                await release.wait()

        request = self.client.request = AsyncMock(side_effect=[
            {'task': ACTIVE}, pending('old'), {'task': NEXT}])
        turn = asyncio.create_task(self.client.execute(**ARGS, on_question=question))
        try:
            await asyncio.wait_for(closing.wait(), 3)
        finally:
            turn.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await turn
        self.assertEqual([c.args[0] for c in request.await_args_list], ['POST', 'GET', 'GET'])


if __name__ == '__main__':
    unittest.main()
