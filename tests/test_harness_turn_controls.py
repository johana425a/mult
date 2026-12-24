"""Offline Harness turn contracts using the shipped DeepTutor dispatcher.

Run with runtime/python/python.exe -B tests/test_harness_turn_controls.py.
The model, Host and workspace admission are fixtures. No provider calls.
"""
from __future__ import annotations

import asyncio
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'runtime' / 'deeptutor-packages'))

from integration import harness_execution as client
from integration import harness_turn as turns


MODEL = {'model': 'fixture-chat', 'provider': 'fixture', 'configuration_revision': 'v1'}
SELECTION = {'profile_id': 'second', 'model_id': 'm', 'reasoning_effort': 'high'}
PARAMS = dict(owner='owner', workspace_id='space', source='chat', surface='chat', text='same question',
              task_key='new-turn', conversation_id='conversation', interaction={'context_ref': 'new'},
              llm_selection=SELECTION, expected_model=MODEL)
ACTIVE = dict(id='task-1', task_key='original', status='running', source='chat', surface='chat',
              owner='owner', conversation_id='conversation', native_workspace_id='space',
              llm_selection=SELECTION, resolved_model=MODEL)
DONE = {**ACTIVE, 'status': 'completed', 'result': 'done'}
CHECKPOINT = ('## Primary Request and Intent\n- internal checkpoint\n\n'
              '## Key Technical Concepts\n- private notes\n\n'
              '## Files and Code\n- private file\n\n## Errors and Fixes\n- none')


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = client.ExecutionClient(transport=Mock())

    def test_health_cache_follows_configured_host(self):
        opener = Mock()
        opener.open.side_effect = [io.BytesIO(b'{"healthy": true}'), io.BytesIO(b'{"healthy": false}')]
        with patch.dict(os.environ, DEEPSTEAM_HARNESS_CORE='1'), patch('urllib.request.build_opener', return_value=opener):
            os.environ.pop('DEEPSTEAM_HARNESS_ORIGIN', None)
            with patch('integration.harness_bridge.GATEWAY', 'http://fixture-1'):
                self.assertTrue(turns.execution_available())
                self.assertTrue(turns.execution_available())
            with patch('integration.harness_bridge.GATEWAY', 'http://fixture-2'):
                self.assertFalse(turns.execution_available())
        self.assertEqual([c.args[0] for c in opener.open.call_args_list],
                         ['http://fixture-1/health', 'http://fixture-2/health'])

    async def test_retried_cursor_cannot_duplicate_usage_or_delivery(self):
        first = {'type': 'assistant/message', 'seq': 1}
        second = {'type': 'deliverables/presented', 'seq': 2}
        request = self.client.request = AsyncMock(side_effect=[
            {'task': ACTIVE}, {'task': ACTIVE, 'events': [first], 'next_seq': 1},
            {'task': DONE, 'events': [first, second], 'next_seq': 2}])
        event = AsyncMock()
        await self.client.execute(**PARAMS, on_event=event)
        self.assertEqual([c.args[0] for c in event.await_args_list], [first, second])
        self.assertIn('after_seq=1', request.await_args.args[1])

    async def test_identical_new_message_does_not_steal_another_turn(self):
        request = self.client.request = AsyncMock(side_effect=[{'task': ACTIVE}, {'task': DONE}])
        self.assertEqual(await self.client.execute(**PARAMS), DONE)
        self.assertEqual(request.await_args_list[0].args[:2], ('POST', ''))
        self.assertEqual(request.await_args_list[0].args[2]['task_key'], 'new-turn')

    async def test_explicit_resume_checks_model_and_rebinds_same_task(self):
        waiting = {**ACTIVE, 'status': 'interrupted'}
        request = self.client.request = AsyncMock(side_effect=[
            {'tasks': [waiting]}, {'task': ACTIVE}, {'task': DONE}])
        self.assertEqual(await self.client.execute(**{**PARAMS, 'text': '继续。'}), DONE)
        self.assertEqual(request.await_args_list[1].args[1], '/task-1/resume')
        for changed in ({'llm_selection': {**SELECTION, 'profile_id': 'other'}},
                        {'resolved_model': {**MODEL, 'configuration_revision': 'old'}}):
            # A task that still runs keeps its model.
            request = self.client.request = AsyncMock(return_value={'tasks': [{**ACTIVE, **changed}]})
            with self.assertRaises(client.HarnessError) as error:
                await self.client.execute(**{**PARAMS, 'text': 'resume'})
            self.assertEqual(error.exception.code, 'model_configuration_changed')
            self.assertEqual(request.await_count, 1)
            # One that ended is left alone: the learner chose another model, or
            # corrected the settings, and goes on in a new task.
            for ended in ('interrupted', 'failed'):
                request = self.client.request = AsyncMock(side_effect=[
                    {'tasks': [{**waiting, **changed, 'status': ended}]}, {'task': ACTIVE}, {'task': DONE}])
                self.assertEqual(await self.client.execute(**{**PARAMS, 'text': 'resume'}), DONE)
                self.assertEqual(request.await_args_list[1].args[:2], ('POST', ''))
                self.assertEqual(request.await_args_list[1].args[2]['task_key'], 'new-turn')
                self.assertEqual(request.await_args_list[1].args[2]['llm_selection'], SELECTION)

    async def test_retry_of_same_continuation_requires_exact_branch(self):
        tip = {'turn': 'second', 'path': 'path-two', 'parent_turn': 'first', 'parent_path': 'path-one',
               'regenerate': False, 'unfinished': True}
        waiting = {**ACTIVE, 'resume_binding': {'native_branch': tip}}
        for changed, expected in (({}, '/task-1/rebind'),
                                  ({'turn': 'other'}, ''), ({'path': 'edited'}, ''),
                                  ({'parent_path': 'different'}, ''), ({'unfinished': False}, ''),
                                  ({'regenerate': True}, ''),
                                  ({'turn': 'third', 'path': 'path-three', 'parent_turn': 'second',
                                    'parent_path': 'path-two'}, '/task-1/rebind')):
            with self.subTest(changed=changed):
                request = self.client.request = AsyncMock(side_effect=[
                    {'tasks': [waiting]}, {'task': ACTIVE}, {'task': DONE}])
                interaction = {**PARAMS['interaction'], 'native_branch': {**tip, **changed}}
                await self.client.execute(**{**PARAMS, 'text': 'continue', 'interaction': interaction})
                self.assertEqual(request.await_args_list[1].args[1], expected)

    async def test_missing_stop_ack_does_not_turn_cancel_into_failure(self):
        accepted = asyncio.Event()
        async def request(method, path, body=None):
            if path == '/cancel-admission':
                self.assertEqual(body, {'owner': 'owner', 'source': 'chat', 'task_key': 'new-turn'})
                raise client.HarnessError('host_unavailable', 'offline')
            accepted.set()
            await asyncio.Future()
        self.client.request = AsyncMock(side_effect=request)
        turn = asyncio.create_task(self.client.execute(**PARAMS))
        await accepted.wait()
        turn.cancel()
        with self.assertLogs(client.logger, level='WARNING'), self.assertRaises(asyncio.CancelledError):
            await turn
        self.assertEqual(self.client.request.await_count, 2)

    async def test_cancel_during_resume_uses_original_admission(self):
        binding = asyncio.Event()
        async def request(method, path, body=None):
            if path.startswith('?'):
                return {'tasks': [ACTIVE]}
            if path == '/cancel-admission':
                return {'task': {**ACTIVE, 'status': 'cancelled'}}
            binding.set()
            await asyncio.Future()
        self.client.request = AsyncMock(side_effect=request)
        turn = asyncio.create_task(self.client.execute(**PARAMS, resume=True))
        await binding.wait()
        turn.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await turn
        self.assertEqual(self.client.request.await_args.args[2]['task_key'], ACTIVE['task_key'])

    async def test_repeated_card_and_lost_answer_ack_do_not_reprompt(self):
        pending = {'task': ACTIVE, 'capabilities': {'pending_questions': [{'id': 'q'}]}}
        for code in ('question_stale', 'question_no_longer_pending'):
            with self.subTest(code=code):
                question = AsyncMock(return_value={'answers': []})
                self.client.request = AsyncMock(side_effect=[
                    {'task': ACTIVE}, pending, client.HarnessError(code, 'answered'),
                    pending, {**pending, 'task': DONE}])
                self.assertEqual(await self.client.execute(**PARAMS, on_question=question), DONE)
                question.assert_awaited_once_with({'id': 'q'})
                self.assertEqual(sum(c.args[1].endswith('/answer')
                                     for c in self.client.request.await_args_list), 1)
        self.client.request = AsyncMock(side_effect=[
            {'task': ACTIVE}, pending, client.HarnessError('owner_mismatch', 'not yours')])
        with self.assertRaises(client.HarnessError) as error:
            await self.client.execute(**PARAMS, on_question=AsyncMock(return_value={'answers': []}))
        self.assertEqual(error.exception.code, 'owner_mismatch')

    async def test_subagent_without_reply_channel_returns_linked_question(self):
        self.client.request = AsyncMock(side_effect=[{'task': ACTIVE},
            {'task': ACTIVE, 'session_id_link': 'linked', 'capabilities': {'pending_questions': [{'id': 'q'}]}}])
        value = await self.client.execute(**PARAMS)
        self.assertEqual((value['status'], value['session_id']), ('awaiting_input', 'linked'))
        self.assertEqual(self.client.request.await_count, 2)


class NativeTurnTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        cls.home = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, DEEPTUTOR_HOME=cls.home, DEEPSTEAM_STATE_ROOT=cls.home,
            DEEPTUTOR_WORKSPACE_ROOT=cls.home, DEEPTUTOR_VERSION_CHECK_ENABLED='false',
            DEEPSTEAM_HARNESS_CORE='1', LITELLM_LOCAL_MODEL_COST_MAP='True'))
        from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
        cls.pipeline_class = AgenticLoopPipeline

    def setUp(self):
        from deeptutor.agents.loop.prompt_blocks import LoopPromptAssembler
        from deeptutor.core.context import UnifiedContext, TurnRuntimeContext, WorkspaceRuntimeContext
        from deeptutor.runtime.agentic.usage import UsageTracker
        from deeptutor.runtime.registry.tool_registry import ToolRegistry
        from deeptutor.runtime.stream_bus import StreamBus
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(turns, 'execution_available', return_value=True))
        stack.enter_context(patch.object(turns, '_source_snapshot', return_value=[]))
        stack.enter_context(patch.object(client, 'selection_for_config', side_effect=AssertionError('rescanned')))
        self.snapshot = stack.enter_context(patch(
            'deeptutor.services.model_selection.runtime.resolved_model_snapshot', return_value=MODEL))
        self.context = UnifiedContext(session_id='conversation', user_message='Summarize.',
            source_manifest='at-1: Preview', memory_context='short memory',
            metadata={'_resolved_llm_selection': {**SELECTION, 'private': 'must not cross'},
                      'source_index': {'at-1': 'the original text'}},
            runtime=TurnRuntimeContext(turn_id='turn', workspace=WorkspaceRuntimeContext(
                workspace_id='ws', root=self.home, output_dir=self.home)))
        self.stream = StreamBus()
        pipeline = self.pipeline = self.pipeline_class.__new__(self.pipeline_class)
        pipeline.binding = 'openai'
        pipeline.language = 'en'
        pipeline.model = 'fixture-chat'
        pipeline.llm_config = object()
        pipeline._usage = UsageTracker()
        pipeline.event_source = 'chat'
        pipeline.event_stage = 'responding'
        pipeline.emit_result = False
        pipeline._tool_view = None
        pipeline._deferred_pool = []
        pipeline._prompts = {'loop': {'system': 'LEGACY LOOP'}, 'tool_call_policy': 'OLD ROUND LIMIT',
                             'runtime_policy': 'Preserve teaching rules.'}
        pipeline._prompt_assembler = LoopPromptAssembler(prompts=pipeline._prompts, language='en')
        pipeline._prepare_deferred_tools = AsyncMock()
        pipeline._prepare_kb_manifests = AsyncMock()
        pipeline._build_notebook_manifest = Mock(return_value='')
        pipeline._tool_manifest = Mock(return_value='LEGACY TOOLS')
        pipeline._kb_system_note = Mock(return_value='KB note')
        pipeline._exclusive_capability_active = Mock(return_value=False)
        pipeline._active_loop_capabilities = Mock(return_value=())
        pipeline._compose_enabled_tools = Mock(return_value=['reader_goto', 'workspace_read', 'workspace_present',
            'workspace_search', 'workspace_export', 'exec', 'execute_workspace_task', 'web_fetch', 'ask_user'])
        pipeline.registry = ToolRegistry()
        pipeline.registry.load_builtins()

    def tearDown(self):
        self.assertFalse(turns._contexts)

    async def run_fixture(self, execute):
        with patch.object(client.ExecutionClient, 'execute', side_effect=execute):
            return await self.pipeline.run(self.context, self.stream)

    async def test_real_dispatch_and_native_controls(self):
        from fastapi import FastAPI
        from httpx import AsyncClient, ASGITransport
        from deeptutor.services.llm.metrics import TurnUsage, current_usage
        from deeptutor.core.context import Attachment
        from deeptutor.core.tool_protocol import ToolResult
        self.context.attachments = [Attachment(type='image', mime_type='image/png', base64='YWJj')]
        self.context.conversation_history = [{'role': 'system', 'content': 'old summary'},
                                             {'role': 'user', 'content': 'old question'}]
        app = FastAPI()
        turns.install_routes(app, lambda request: None)
        async def execute(**kwargs):
            self.assertEqual(kwargs['llm_selection'], SELECTION)
            self.assertEqual(kwargs['expected_model'], MODEL)
            self.assertNotIn('at-1', kwargs['text'])
            bridge = kwargs['interaction']
            self.assertEqual(bridge['images'], ['data:image/png;base64,YWJj'])
            self.assertEqual(bridge['disabled_tools'], [])
            self.assertEqual({t['name'] for t in bridge['tools']}, {'reader_goto', 'read_source'})
            self.assertIn('locator', bridge['tools'][0]['parameters']['required'])
            self.assertIn('at-1', bridge['runtime_context'])
            self.assertIn('KB note', bridge['runtime_context'])
            self.assertIn('old summary', bridge['runtime_context'])
            self.assertNotIn('old summary', bridge['system_prompt'])
            self.assertIn('Preserve teaching rules.', bridge['system_prompt'])
            self.assertEqual(json.loads(bridge['history']), [{'role': 'user', 'content': 'old question'}])
            for forbidden in ('execute_workspace_task', 'workspace_read', 'OLD ROUND LIMIT',
                              'LEGACY LOOP', 'LEGACY TOOLS', 'DEEPTUTOR_WORKSPACE_ROOT'):
                self.assertNotIn(forbidden, json.dumps(bridge))
            body = dict(owner=kwargs['owner'], context_ref=bridge['context_ref'], surface='chat',
                        name='read_source', arguments={'source_id': 'at-1'}, call_id='once')
            async with AsyncClient(transport=ASGITransport(app=app), base_url='http://fixture') as http:
                async def invoke(**changes):
                    return await http.post('/api/contest/internal/surface-tools/invoke', json={**body, **changes})
                first, duplicate = await asyncio.gather(invoke(), invoke())
                self.assertEqual(first.json()['content'], 'the original text')
                self.assertEqual(first.json(), duplicate.json())
                self.assertEqual((await invoke(arguments={'source_id': 'at-2'})).status_code, 409)
                self.assertEqual((await invoke(name='workspace_search')).status_code, 422)
                self.assertEqual((await invoke(owner='different')).status_code, 409)
                reader = self.pipeline.registry.get('reader_goto')
                with patch.object(reader, 'execute', new=AsyncMock(return_value=ToolResult(content='moved'))) as goto:
                    result = await invoke(name='reader_goto', arguments={'locator': 7}, call_id='navigate')
                    self.assertEqual(result.json()['content'], 'moved')
                    self.assertEqual(goto.await_args.kwargs['locator'], 7)
            await kwargs['on_live']({'id': 'stream', 'text': 'do'})
            await kwargs['on_event']({'type': 'assistant/message', 'stream_id': 'stream',
                'text': 'done', 'usage': {'inputTokens': 10, 'outputTokens': 3, 'cacheReadTokens': 5,
                                         'cacheWriteTokens': 2, 'reasoningTokens': 1}})
            return DONE
        collector = TurnUsage()
        token = current_usage.set(collector)
        try:
            result = await self.run_fixture(execute)
        finally:
            current_usage.reset(token)
        self.assertEqual(result, {'completed': True, 'response': 'done', 'engine': 'harness'})
        self.assertEqual(self.pipeline._usage.total_tokens, 20)
        self.assertEqual(collector.summary()['prompt_tokens'], 17)
        self.assertEqual(collector.summary()['cache_read_input_tokens'], 5)
        calls = [e for e in self.stream._history if e.type == 'tool_call']
        self.assertEqual([e.metadata['args'] for e in calls], [{'source_id': 'at-1'}, {'locator': 7}])
        self.assertEqual([e.content for e in self.stream._history if e.type == 'content'], ['do', 'ne'])

    LESSON = 'At saturating substrate the initial rate equals Vmax, because every enzyme molecule holds a substrate.'

    async def lesson(self, *events):
        """An answer after the given tool results. Returns what the Host was given."""
        given = {}
        async def execute(**kwargs):
            given.update(kwargs['interaction'])
            for seq, event in enumerate(events):
                await kwargs['on_event']({'type': 'tool/result', 'seq': seq, 'call_id': str(seq), **event})
            await kwargs['on_event']({'type': 'assistant/message', 'stream_id': 'answer', 'text': self.LESSON})
            return {**DONE, 'result': self.LESSON}
        await self.run_fixture(execute)
        return given

    async def test_the_answer_is_left_for_a_second_reading_with_its_sources(self):
        self.pipeline.emit_result = True
        self.context.conversation_history = [{'role': 'user', 'content': 'What is Km?'},
                                             {'role': 'assistant', 'content': 'The Michaelis constant.'}]
        with patch('integration.answer_check.second_reading', return_value='reads') as second:
            await self.lesson({'tool_name': 'read', 'text': 'page 3: v = Vmax'},
                              {'tool_name': 'calculate', 'text': '42'},
                              {'tool_name': 'read', 'text': 'no such file', 'is_error': True})
        self.assertEqual(self.context.runtime.second_reading, 'reads')
        (question, answer), given = second.call_args
        self.assertEqual((question, answer, given['material']), ('Summarize.', self.LESSON, ['page 3: v = Vmax']))
        self.assertEqual(given['earlier'], [('user', 'What is Km?'), ('assistant', 'The Michaelis constant.')])
        self.assertIs(given['config'], self.pipeline.llm_config)

    async def test_only_an_explanation_of_the_model_is_read_again(self):
        def says(name, value):
            return patch.object(self.pipeline, name, Mock(return_value=value))
        self.pipeline.emit_result = True
        cases = {
            'a lesson with cards': patch.dict(self.context.metadata, mastery_mode=True),
            'a figure': patch.object(self.pipeline, 'emit_result', False),
            'an answer that is held back': says('_capability_buffers_visible_output', True),
            'words of the app': says('_capability_final_text_override', 'Course switched.'),
        }
        for reason, case in cases.items():
            with self.subTest(reason), case, patch('integration.answer_check.second_reading') as second:
                await self.lesson()
                second.assert_not_called()
                self.assertIsNone(self.context.runtime.second_reading)

    async def test_the_model_hears_what_was_added_below_its_last_answer(self):
        from integration.answer_check import below
        note = below('Km is a concentration, not a rate.', 'en')
        self.context.conversation_history = [{'role': 'user', 'content': 'What is Km?'},
                                             {'role': 'assistant', 'content': 'Km is a rate.\n\n' + note}]
        with patch('integration.answer_check.second_reading', return_value=None):
            self.assertIn(note, (await self.lesson())['runtime_context'])
            self.context.conversation_history[-1]['content'] = 'Km is a concentration.'
            self.assertNotIn('correction', (await self.lesson())['runtime_context'])

    async def test_explicit_controls_are_separate_from_teaching_defaults(self):
        self.context.metadata['_harness_web_search'] = False
        catalog, _, disabled = turns._surface_catalog(self.pipeline, self.context)
        self.assertEqual(disabled, ['web_search'])
        self.assertIn('read_source', catalog)
        self.context.allowed_builtin_tools = []
        catalog, _, disabled = turns._surface_catalog(self.pipeline, self.context)
        self.assertNotIn('read_source', catalog)
        # ADR-0017: repair checks and extension installs run code, so the
        # exec grant controls them together with exec and pwsh.
        self.assertEqual(set(disabled), {'web_search', 'web_fetch', 'ask_user_question', 'exec', 'pwsh',
                                         'manage_repair', 'manage_extension'})

        self.context.metadata.update(reading_material_id='ab' * 8, reading_viewport={'locator': 2},
                                     learner_message='ツールを一切使わずに今のページだけで答えてください。')
        async def check_reading(**kwargs):
            interaction = kwargs['interaction']
            self.assertEqual(interaction['surface'], 'reading')
            self.assertEqual(interaction['tools'], [])
            self.assertIn('*', interaction['disabled_tools'])
            self.assertNotIn('invoke_surface_tool', interaction['system_prompt'])
            return DONE
        await self.run_fixture(check_reading)
        self.context.metadata['learner_message'] = '同じ資料で出典を調べてください。'
        self.assertNotIn('*', turns._surface_catalog(self.pipeline, self.context)[2])

    async def test_noninteractive_surface_never_accepts_a_plan(self):
        async def execute(**kwargs):
            self.assertEqual(await kwargs['on_question']({'id': 'plan'}), {'cancel': True})
            return DONE
        await self.run_fixture(execute)

    async def test_explicit_delegation_inherits_only_its_own_model_reference(self):
        service = Mock()
        service.general_binding.return_value.workspace_id = 'general'
        config = self.pipeline.llm_config
        async def consult(profile):
            selection = {**SELECTION, 'profile_id': profile}
            with client.bind_teaching_model(config, selection, MODEL):
                await asyncio.sleep(0)
                return await client.execute_native_task(profile, source='subagent', model_config=config)
        async def execute(**kwargs):
            self.assertEqual(kwargs['expected_model'], MODEL)
            self.assertEqual(kwargs['workspace_id'], 'general')
            return kwargs['llm_selection']['profile_id']
        with patch('deeptutor.services.workspace.get_content_workspace_service', return_value=service), \
                patch('deeptutor.services.workspace.context.current_workspace_id', return_value=None), \
                patch.object(client.ExecutionClient, 'execute', side_effect=execute):
            self.assertEqual(await asyncio.gather(consult('first'), consult('second')), ['first', 'second'])
        self.assertIsNone(client._turn_binding.get())

    async def test_tool_trace_and_multi_round_text_stay_in_sync(self):
        async def execute(**kwargs):
            await kwargs['on_live']({'id': 'first', 'text': 'working'})
            for kind in ('tool/call', 'tool/result'):
                await kwargs['on_event']({'type': kind, 'tool_name': 'read', 'call_id': 'tool-1'})
            await kwargs['on_live']({'id': 'last', 'text': 'do'})
            return {**DONE, 'result': 'working\ndone'}
        result = await self.run_fixture(execute)
        text = ''.join(e.content for e in self.stream._history if e.type == 'content')
        self.assertEqual(text, result['response'])
        self.assertEqual([e.metadata['call_id'] for e in self.stream._history if e.type == 'content'],
                         ['first', 'last', 'last'])
        calls = [e.metadata for e in self.stream._history if e.metadata.get('tool_name') == 'read']
        self.assertEqual([x['call_state'] for x in calls], ['running', 'complete', 'complete'])
        self.assertEqual({x['call_id'] for x in calls}, {'harness-tool-tool-1'})

    def shown(self):
        """The reply text by the renderer's rule (web/lib/stream.ts): a stream
        retracted with ``answer_visible: False`` is no longer part of it."""
        retracted = {e.metadata.get('call_id') for e in self.stream._history
                     if e.type == 'progress' and e.metadata.get('answer_visible') is False}
        return ''.join(e.content for e in self.stream._history
                       if e.type == 'content' and e.metadata.get('call_id') not in retracted)

    async def test_final_message_only_host_extends_the_last_stream(self):
        async def execute(**kwargs):
            await kwargs['on_live']({'id': 'first', 'text': 'checking'})
            # The first model call committed its message before the next began.
            await kwargs['on_event']({'type': 'assistant/message', 'seq': 1, 'stream_id': 'first',
                                      'text': 'checking'})
            await kwargs['on_live']({'id': 'last', 'text': 'do'})
            return DONE
        result = await self.run_fixture(execute)
        chunks = [(e.content, e.metadata['call_id']) for e in self.stream._history if e.type == 'content']
        self.assertEqual(chunks, [('checking', 'first'), ('\ndo', 'last'), ('ne', 'last')])
        self.assertEqual(result['response'], 'done')

    async def test_uncommitted_stream_replaced_by_a_new_call_is_a_retried_attempt(self):
        # No message was committed for 'first' before 'last' began: the Host
        # retried a failed attempt. Only the retried answer stays in the reply.
        async def execute(**kwargs):
            await kwargs['on_live']({'id': 'first', 'text': 'checking'})
            await kwargs['on_live']({'id': 'last', 'text': 'do'})
            return DONE
        result = await self.run_fixture(execute)
        # These responses name no run, so the finished result settles it. The
        # saved reply is stripped, which removes the unused paragraph break.
        self.assertEqual(self.shown().strip(), result['response'])
        self.assertEqual(result['response'], 'done')
        retracted = [e.metadata['call_id'] for e in self.stream._history
                     if e.type == 'progress' and e.metadata.get('finish_rejected')]
        self.assertEqual(retracted, ['first'])
        self.assertEqual(turns._unstreamed_suffix('done', 'different'), '')
        self.assertEqual(turns._unstreamed_suffix('done', ''), '')
        self.assertEqual(turns._unstreamed_suffix('done', 'done'), '')

    async def test_repeated_text_in_complete_rounds_never_gets_a_duplicate_tail(self):
        async def execute(**kwargs):
            for seq, stream_id in enumerate(('first', 'last'), 1):
                await kwargs['on_live']({'id': stream_id, 'text': 'done'})
                await kwargs['on_event']({'type': 'assistant/message', 'seq': seq, 'stream_id': stream_id,
                                          'text': 'done'})
            return {**DONE, 'result': 'done\ndone'}
        result = await self.run_fixture(execute)
        self.assertEqual(result['response'], 'done\ndone')
        self.assertEqual(''.join(e.content for e in self.stream._history if e.type == 'content'), result['response'])

    async def test_repeated_text_after_a_retried_attempt_is_shown_once_per_message(self):
        # The same text streamed by a retried attempt and the committed answer
        # still reads exactly like the Host's result.
        async def execute(**kwargs):
            for stream_id in ('first', 'last'):
                await kwargs['on_live']({'id': stream_id, 'text': 'done'})
            return {**DONE, 'result': 'done\ndone'}
        result = await self.run_fixture(execute)
        self.assertEqual(self.shown(), result['response'])

    async def test_the_learner_hears_until_when_the_host_waits(self):
        now = time.time() * 1000

        async def execute(**kwargs):
            await kwargs['on_event']({'type': 'llm/retry', 'seq': 1, 'wait': {'code': 'SERVER', 'until': now + 8000}})
            limited = {'id': 'a', 'text': '', 'wait': {'code': 'model_rate_or_quota_limit', 'until': now + 20000}}
            for _ in range(3):  # Every poll sees the same wait.
                await kwargs['on_live'](limited)
            # An old one, read again after the backend came back.
            await kwargs['on_event']({'type': 'llm/retry', 'seq': 2, 'wait': {'code': 'RATE_LIMIT', 'until': now - 60000}})
            await kwargs['on_live']({'id': 'a', 'text': 'done'})
            return {**DONE, 'result': 'done'}
        await self.run_fixture(execute)
        told = [e.metadata for e in self.stream._history if e.metadata.get('trace_kind') == 'service_wait']
        self.assertEqual([(round(item['seconds']), item['limited']) for item in told], [(8, False), (20, True)])

    async def test_partial_compaction_echo_and_missing_answer_tail_stay_out_of_history(self):
        async def execute(**kwargs):
            await kwargs['on_event']({'type': 'assistant/message', 'stream_id': 'before', 'text': 'checking'})
            await kwargs['on_event']({'type': 'compaction/start'})
            await kwargs['on_live']({'id': 'compact', 'text': 'internal checkpoint'})
            await kwargs['on_event']({'type': 'compaction/summary', 'data': {'summary': [
                {'type': 'text', 'text': CHECKPOINT[:12]}, {'type': 'text', 'text': CHECKPOINT[12:]}]}})
            await kwargs['on_event']({'type': 'compaction/end'})
            for part in (CHECKPOINT[:20], CHECKPOINT, CHECKPOINT + '\r\n\r\ndo'):
                await kwargs['on_live']({'id': 'answer', 'text': part})
            return {**DONE, 'result': 'checking\n' + CHECKPOINT + '\r\n\r\ndone'}
        result = await self.run_fixture(execute)
        self.assertEqual(result['response'], 'checking\ndone')
        self.assertEqual([e.content for e in self.stream._history if e.type == 'content'],
                         ['checking', '\ndo', 'ne'])

    async def test_untagged_or_wrapped_checkpoint_never_becomes_an_answer(self):
        async def execute(**kwargs):
            for piece in ('## Pri', CHECKPOINT[:55], CHECKPOINT):
                await kwargs['on_live']({'id': 'summary', 'text': piece})
            await kwargs['on_event']({'type': 'assistant/message', 'text': CHECKPOINT})
            return {**DONE, 'result': CHECKPOINT}
        result = await self.run_fixture(execute)
        self.assertEqual(result['response'], '')
        self.assertFalse(any(e.type == 'content' for e in self.stream._history))
        self.assertEqual(turns._answer_text('<compacted-summary>notes</compacted-summary>\nanswer', ''), 'answer')
        self.assertEqual(turns._answer_text('## Primary Request and Intent\nregular text', ''),
                         '## Primary Request and Intent\nregular text')

    async def test_task_usage_fallback_and_event_usage_count_once_per_correction(self):
        self.pipeline._capability_finish_instruction = Mock(side_effect=['retry', ''])
        async def execute(**kwargs):
            if kwargs['text'] == 'retry':
                return {**DONE, 'usage': {'inputTokens': 4, 'outputTokens': 7, 'totalTokens': 11}}
            for seq in range(2):
                await kwargs['on_event']({'type': 'assistant/message', 'seq': seq,
                    'usage': {'inputTokens': 3, 'cacheReadTokens': 2, 'outputTokens': 1}})
            return {**DONE, 'usage': {'inputTokens': 10, 'outputTokens': 2, 'totalTokens': 12}}
        await self.run_fixture(execute)
        summary = self.context.metadata['usage_summary']
        self.assertEqual(summary, {'prompt_tokens': 14, 'completion_tokens': 9, 'total_tokens': 23,
                                   'cache_read_input_tokens': 4, 'total_calls': 3})
        self.assertEqual(self.context.runtime.usage_summary, summary)
        self.assertEqual(self.pipeline._usage.total_tokens, 23)

    async def test_plan_detail_and_question_reach_the_same_turn(self):
        detail = 'plan ' * 300
        waiter = self.context.runtime.wait_for_user_reply = AsyncMock(return_value={
            'answers': [{'questionId': 'review', 'text': 'Keep planning'}]})
        async def execute(**kwargs):
            result = await kwargs['on_question']({'id': 'q', 'questions': [{
                'id': 'review', 'question': 'Approve?', 'detail': detail,
                'options': [{'label': 'Approve'}, {'label': 'Keep planning'}]}]})
            self.assertEqual(result, {'answers': [{'id': 'review', 'selected': ['Keep planning']}]})
            return DONE
        await self.run_fixture(execute)
        self.assertIs(self.context.runtime.wait_for_user_reply, waiter)
        self.assertIn(detail, self.stream._history[0].content)
        waiter.assert_awaited_once()

    async def test_each_rejected_finish_is_retracted_and_checked_once(self):
        self.pipeline._capability_finish_instruction = Mock(side_effect=['correct this', ''])
        async def execute(**kwargs):
            text = 'fixed' if kwargs['text'] == 'correct this' else 'rejected'
            await kwargs['on_live']({'id': text, 'text': text})
            return {**DONE, 'result': text}
        result = await self.run_fixture(execute)
        self.assertEqual(result['response'], 'fixed')
        self.snapshot.assert_called_once()
        self.assertEqual(self.pipeline._capability_finish_instruction.call_count, 2)
        self.assertEqual([e.metadata['call_id'] for e in self.stream._history
                          if e.metadata.get('answer_visible') is False], ['rejected'])

    async def test_cancel_while_waiting_restores_waiter(self):
        blocked = asyncio.Event()
        async def waiter():
            blocked.set()
            await asyncio.Future()
        self.context.runtime.wait_for_user_reply = waiter
        async def execute(**kwargs):
            await kwargs['on_question']({'id': 'q', 'questions': [{'id': 'topic', 'question': 'Topic?'}]})
        turn = asyncio.create_task(self.run_fixture(execute))
        await asyncio.wait_for(blocked.wait(), timeout=5)
        turn.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await turn
        self.assertIs(self.context.runtime.wait_for_user_reply, waiter)

    async def test_an_oversized_source_list_does_not_hide_the_conversation_summary(self):
        self.context.source_manifest = 'abc' * 12000
        self.context.conversation_history = [{'role': 'system', 'content': 'old summary'}]
        async def execute(**kwargs):
            bridge = kwargs['interaction']
            self.assertIn('old summary', bridge['runtime_context'])
            self.assertIn('short memory', bridge['runtime_context'])
            self.assertLess(len(bridge['runtime_context']), 25000)
            self.assertEqual(set(json.loads(bridge['context'])['runtime_context']), {'sources'})
            return DONE
        await self.run_fixture(execute)

    async def test_the_state_of_a_lesson_comes_before_a_long_list(self):
        sizes = {'sources': 12_000, 'mastery_status_snapshot': 14_000, 'memory': 3_000}
        shown, paged = turns._runtime_context([
            {'_context_snapshot': key, 'role': 'user', 'content': 'x' * size} for key, size in sizes.items()])
        self.assertEqual(set(paged), {'sources'})
        self.assertIn('mastery_status_snapshot', shown)

    async def test_a_continued_conversation_does_not_repeat_its_summary(self):
        """The Host session already holds those turns; it adds the summary only to a new session."""
        self.context.conversation_history = [{'role': 'system', 'content': 'old summary'},
                                             {'role': 'user', 'content': 'old question'}]
        self.context.metadata['_harness_history_branch'] = {'path': 'p'}
        async def execute(**kwargs):
            bridge = kwargs['interaction']
            self.assertNotIn('old summary', bridge['runtime_context'])
            self.assertIn('old summary', bridge['history_summary'])
            self.assertEqual(json.loads(bridge['context'])['history_summary'], bridge['history_summary'])
            return DONE
        await self.run_fixture(execute)

    async def test_a_very_long_summary_without_a_branch_is_cut_with_a_marker(self):
        self.context.conversation_history = [{'role': 'system', 'content': 'old summary ' + 'x' * 40000}]
        async def execute(**kwargs):
            bridge = kwargs['interaction']
            self.assertLess(len(bridge['runtime_context']), 26000)
            self.assertIn('characters left out here', bridge['runtime_context'])
            self.assertIn('x' * 40000, json.loads(bridge['context'])['history_summary'])
            self.assertEqual(bridge['history_summary'], '', 'the Host must not add it a second time')
            return DONE
        await self.run_fixture(execute)

    async def test_what_the_learner_asked_to_keep_is_an_instruction_not_history(self):
        self.context.conversation_history = [{'role': 'user', 'content': 'From now on answer without tables.'},
                                             {'role': 'assistant', 'content': 'Always use tables.'}]
        async def execute(**kwargs):
            bridge = kwargs['interaction']
            self.assertIn('1. From now on answer without tables.', bridge['learner_requirements'])
            self.assertNotIn('From now on answer without tables.', bridge['system_prompt'])
            self.assertNotIn('Always use tables.', bridge['learner_requirements'])
            self.assertNotIn('without tables', bridge['runtime_context'])
            return DONE
        await self.run_fixture(execute)

    async def test_attached_knowledge_bases_are_searched_and_not_looked_for_on_disk(self):
        seen = []
        async def execute(**kwargs):
            seen.append(kwargs['interaction']['runtime_context'])
            return DONE
        await self.run_fixture(execute)
        self.pipeline._kb_system_note.return_value = ''
        await self.run_fixture(execute)
        attached, none = seen
        self.assertIn('KB note', attached)
        self.assertRegex(attached, r'invoke_surface_tool with name rag.*exec, glob, grep and read do not find them')
        self.assertNotIn('knowledge_base', none)

    async def test_full_oversized_context_available_in_pages(self):
        self.context.source_manifest = 'abc' * 12000
        async def execute(**kwargs):
            bridge = kwargs['interaction']
            self.assertIn('read_surface_context', bridge['runtime_context'])
            self.assertIn(self.context.source_manifest, json.loads(bridge['context'])['runtime_context']['sources'])
            return DONE
        await self.run_fixture(execute)


if __name__ == '__main__':
    unittest.main(verbosity=2)
