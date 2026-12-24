"""Learner journeys through the Harness turn bridge, end to end and offline.

Each test drives the real ``integration.harness_turn.run_pipeline`` with a
scripted Host: the fake ``ExecutionClient.execute`` replays the event sequence
a DeepSeek Harness task produces (``on_live`` partial text, ``on_event``
messages, tool cards, compaction, usage, ``on_question`` cards, ``on_task``
rebinding) and returns the task record. The pipeline, context and stream are
small fakes that record what the learner would see.

The product rule under test: a chat is never broken or interrupted by the
bridge, the learner never sees protocol text, duplicates or a raw error, and
usage is counted exactly once.

Run:  python -m pytest tests/test_harness_turn_journeys.py -q

No network, provider, Host or packaged runtime is needed. Only modules that are
not importable here (fastapi, httpx, the Host transport, heavy DeepTutor
package initialisers) are replaced, and every replacement is removed again in
``tearDownModule``.
"""
from __future__ import annotations

import json
import ast
import asyncio
from contextlib import ExitStack
from dataclasses import dataclass
import importlib
import importlib.util
from pathlib import Path
import re
import sys
import types
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DT = ROOT / 'upstream' / 'DeepTutor'
PKG = DT / 'deeptutor'

turns = None      # integration.harness_turn, loaded in setUpModule
execution = None  # integration.harness_execution
metrics = None    # deeptutor.services.llm.metrics
_STACK = ExitStack()


def _namespace(name, path=None):
    module = types.ModuleType(name)
    module.__path__ = [str(path)] if path is not None else []
    return module


def _module(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    return module


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _real_function(path, name):
    """Compile one dependency-free function from its real source file."""
    tree = ast.parse(Path(path).read_text(encoding='utf-8'))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    code = compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec')
    scope = {'Any': object}
    exec(code, scope)
    return scope[name]


@dataclass
class _LoopOutcome:
    """Field-for-field copy of deeptutor.agents.loop.agent_loop.LoopOutcome."""
    final_text: str = ''
    completed: bool = False
    provider_response_state: dict | None = None


class _HarnessError(Exception):
    def __init__(self, code='', message='', status=None):
        super().__init__(message)
        self.code, self.status = code, status


def setUpModule():
    global turns, execution, metrics
    _STACK.enter_context(patch.object(sys, 'path', [str(ROOT), str(DT), *sys.path]))
    tracked = ('deeptutor', 'integration', 'fastapi', 'httpx')
    saved = {k: v for k, v in sys.modules.items() if k.split('.')[0] in tracked}
    _STACK.callback(sys.modules.update, saved)
    _STACK.callback(lambda: [sys.modules.pop(k) for k in list(sys.modules) if k.split('.')[0] in tracked])
    for key in list(sys.modules):
        if key.split('.')[0] in tracked:
            sys.modules.pop(key)

    class HTTPException(Exception):
        def __init__(self, status_code, detail=None):
            super().__init__(status_code, detail)
            self.status_code, self.detail = status_code, detail

    sys.modules['fastapi'] = _module('fastapi', HTTPException=HTTPException, Request=object)
    sys.modules['httpx'] = _module('httpx')
    sys.modules['integration'] = _namespace('integration', ROOT / 'integration')
    sys.modules['integration.harness_bridge'] = _module(
        'integration.harness_bridge', HarnessError=_HarnessError, HarnessTransport=lambda *_a, **_k: None,
        _internal_http_client=lambda *_a, **_k: None, GATEWAY='http://fixture-host')

    for name, path in (('deeptutor', PKG), ('deeptutor.core', PKG / 'core'),
                       ('deeptutor.services', PKG / 'services'), ('deeptutor.services.llm', PKG / 'services' / 'llm'),
                       ('deeptutor.agents', PKG / 'agents'), ('deeptutor.agents.loop', PKG / 'agents' / 'loop'),
                       ('deeptutor.multi_user', PKG / 'multi_user'),
                       ('deeptutor.services.model_selection', PKG / 'services' / 'model_selection'),
                       ('deeptutor.learning', PKG / 'learning')):
        sys.modules[name] = _namespace(name, path)
    _load('deeptutor.core.stream', PKG / 'core' / 'stream.py')
    metrics = _load('deeptutor.services.llm.metrics', PKG / 'services' / 'llm' / 'metrics.py')
    sys.modules['deeptutor.agents.loop.agent_loop'] = _module(
        'deeptutor.agents.loop.agent_loop', LoopOutcome=_LoopOutcome)
    sys.modules['deeptutor.agents.loop.pipeline'] = _module(
        'deeptutor.agents.loop.pipeline',
        _normalise_user_reply=_real_function(PKG / 'agents' / 'loop' / 'pipeline.py', '_normalise_user_reply'))
    sys.modules['deeptutor.multi_user.context'] = _module(
        'deeptutor.multi_user.context', get_current_user=lambda: NS(id='learner', is_admin=True))
    sys.modules['deeptutor.services.model_selection.runtime'] = _module(
        'deeptutor.services.model_selection.runtime',
        resolved_model_snapshot=lambda _config: {'model': 'deepseek-chat', 'provider': 'deepseek',
                                                 'configuration_revision': 'r1'})
    execution = importlib.import_module('integration.harness_execution')
    turns = importlib.import_module('integration.harness_turn')
    _STACK.enter_context(patch.object(turns, 'execution_available', lambda *_a: True))
    _STACK.enter_context(patch.object(turns, '_source_snapshot', lambda *_a: []))
    _STACK.enter_context(patch.object(turns, '_surface_catalog', lambda *_a: ({
        'mastery_quiz': {'name': 'mastery_quiz'}, 'mastery_switch': {'name': 'mastery_switch'}}, set(), [])))


def tearDownModule():
    _STACK.close()


CHECKPOINT = ('## Primary Request and Intent\n- learner reviews enzyme kinetics\n\n'
              '## Key Technical Concepts\n- Km, Vmax\n\n'
              '## Files and Code\n- textbook.md\n\n'
              '## Errors and Fixes\n- none\n\n'
              '## Current Work\n- explain Km')


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class Stream:
    """Records the turn's event stream exactly as the bridge emits it."""

    def __init__(self):
        self.events = []

    async def content(self, text, **kw):
        self.events.append(('content', text, kw.get('metadata') or {}))

    async def tool_call(self, name, args, **kw):
        self.events.append(('tool_call', name, {**(kw.get('metadata') or {}), 'args': args}))

    async def tool_result(self, tool_name, result, **kw):
        self.events.append(('tool_result', tool_name, {**(kw.get('metadata') or {}), 'result': result}))

    async def progress(self, text, **kw):
        self.events.append(('progress', text, kw.get('metadata') or {}))

    async def emit(self, event):
        self.events.append((getattr(event.type, 'value', event.type), event.content, event.metadata or {}))

    def shown(self):
        """What the learner reads, by the renderer's rule (web/lib/stream.ts).

        Content is appended in order, minus every call_id that a
        ``call_status``/``complete``/``answer_visible: false`` marker retracts.
        """
        retracted = {meta.get('call_id') for kind, _text, meta in self.events
                     if kind == 'progress' and meta.get('trace_kind') == 'call_status'
                     and meta.get('call_state') == 'complete' and meta.get('answer_visible') is False}
        return ''.join(text for kind, text, meta in self.events
                       if kind == 'content' and meta.get('call_id') not in retracted)

    def of(self, kind):
        return [e for e in self.events if e[0] == kind]


class Usage:
    def __init__(self):
        self.calls = []
        self.model = None

    def add_from_response(self, usage):
        self.calls.append(dict(usage))


class Pipeline:
    """The handful of AgenticLoopPipeline hooks the bridge consults."""

    event_source = 'chat'
    event_stage = 'responding'
    llm_config = object()
    _tool_view = None
    _deferred_pool = ()

    def __init__(self, *, finish=(), override=None, settle=None, dispatch_meta=None):
        self.finish = list(finish)
        self.finish_calls = []
        self.override = override or (lambda _context, _final: None)
        self.settle_result = settle
        self.settle_calls = 0
        self.dispatch_meta = dispatch_meta or {}
        self.dispatched = []
        self._usage = Usage()

    async def _prepare_deferred_tools(self, context):
        pass

    async def _prepare_kb_manifests(self, context):
        pass

    def _capability_pre_loop_seed(self, context):
        return ''

    def _active_loop_capabilities(self, context):
        return ()

    def _build_loop_messages(self, *, context, enabled_tools, kb_seed, include_tool_manifest):
        return [{'role': 'system', 'content': 'You are a tutor.'},
                {'role': 'user', 'content': context.user_message}]

    def _capability_buffers_visible_output(self, context):
        return False

    def _capability_finish_instruction(self, context, final):
        self.finish_calls.append(final)
        return self.finish.pop(0) if self.finish else ''

    def _capability_final_text_override(self, context, final):
        return self.override(context, final)

    async def _capability_settle_finish(self, context):
        self.settle_calls += 1
        if callable(self.settle_result):
            return self.settle_result(context)
        return bool(self.settle_result)

    async def _dispatch_tool_calls(self, *, tool_calls, context, stream, iteration_index, stage):
        call = tool_calls[0]
        self.dispatched.append(call['name'])
        meta = dict(self.dispatch_meta.get(call['name']) or {})
        if call['name'] == 'mastery_switch':
            context.metadata['mastery_path_id'] = 'path-new'
        if meta:
            # The real dispatcher posts the card as the tool's own result.
            await stream.tool_result(tool_name=call['name'], result='card', metadata={'tool_metadata': meta})
        return NS(pause=call['name'] == 'ask_user', terminate=False, sources=[], model_messages=[],
                  tool_metadata_by_id={call['id']: meta}, tool_messages=[{'content': 'ok'}])

    async def _await_user_reply_and_resolve(self, *, context, stream, dispatch):
        return await context.runtime.wait_for_user_reply() is not None


def make_context(language='en', *, mastery=False, waiter=None, message='Explain Km.', metadata=None):
    extensions = {}
    return NS(
        extension=lambda name: extensions.setdefault(name, {}),
        session_id='session-1', user_message=message, language=language,
        active_capability='mastery' if mastery else 'chat',
        metadata={'_resolved_llm_selection': {'profile_id': 'p', 'model_id': 'deepseek-chat'},
                  **({'mastery_mode': True} if mastery else {}), **(metadata or {})},
        knowledge_bases=[], source_manifest='', allowed_builtin_tools=None,
        capability_output=NS(answer_published=False),
        runtime=NS(turn_id='turn-1', wait_for_user_reply=waiter,
                   workspace=NS(workspace_id='ws-1', output_dir='/tmp/deepsteam-journeys')))


def task(task_id, result='', status='completed', **extra):
    return {'id': task_id, 'status': status, 'result': result, 'session_id': 'host-session', **extra}


class Host:
    """Replays one scripted coroutine per Harness task (round) of the turn."""

    def __init__(self, *rounds):
        self.rounds = list(rounds)
        self.calls = []

    def client(self):
        host = self

        class Client:
            def __init__(self, *_a, **_k):
                pass

            async def execute(self, **kw):
                host.calls.append(kw)
                script = host.rounds.pop(0)
                return await script(kw)

        return Client


class JourneyCase(unittest.IsolatedAsyncioTestCase):
    async def run_turn(self, host, pipeline=None, context=None):
        self.pipeline = pipeline or Pipeline()
        self.context = context or make_context()
        self.stream = Stream()
        self.host = host
        with patch.object(execution, 'ExecutionClient', host.client()):
            outcome = await turns.run_pipeline(self.pipeline, self.context, self.stream)
        await asyncio.sleep(0)
        self.assertEqual(turns._contexts, {}, 'a settled turn must release its teaching context')
        self.assertEqual(host.rounds, [], 'every scripted Host round must run')
        return outcome

    def assertNoProtocolLeak(self, *needles):
        everything = ''.join(str(e[1]) for e in self.stream.events if e[0] == 'content')
        for needle in ('Primary Request and Intent', 'due_reviews', 'Next: m', 'Pose.',
                       'CAPABILITY_FINISH_REJECTED', 'Traceback', *needles):
            self.assertNotIn(needle, everything)


async def say(kw, stream_id, text, *, usage=None, live=True, seq=None):
    """Stream text live in two pieces, then complete the assistant message."""
    if live:
        await kw['on_live']({'id': stream_id, 'text': text[:max(1, len(text) // 2)]})
        await kw['on_live']({'id': stream_id, 'text': text})
    event = {'type': 'assistant/message', 'stream_id': stream_id, 'text': text}
    if seq is not None:
        event['seq'] = seq
    if usage:
        event['usage'] = usage
    await kw['on_event'](event)


async def tool(kw, name, call_id, seq, *, result='done', error=False):
    await kw['on_event']({'type': 'tool/call', 'tool_name': name, 'call_id': call_id, 'call_seq': seq,
                          'arguments': {'path': 'notes.md'}})
    await kw['on_event']({'type': 'tool/result', 'tool_name': name, 'call_id': call_id, 'call_seq': seq,
                          'text': result, 'is_error': error})


# ---------------------------------------------------------------------------
# Ordinary chat
# ---------------------------------------------------------------------------


class PlainAnswerJourneys(JourneyCase):
    async def test_streamed_answer_completes_once(self):
        answer = 'Km is the substrate concentration at half of Vmax.'

        async def round_one(kw):
            await say(kw, 's1', answer)
            return task('t1', answer)

        outcome = await self.run_turn(Host(round_one))
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.final_text, answer)
        self.assertEqual(self.stream.shown(), answer)
        self.assertEqual(len(self.host.calls), 1)
        self.assertEqual(self.host.calls[0]['text'], 'Explain Km.')
        self.assertTrue(self.context.capability_output.answer_published)
        self.assertNoProtocolLeak()

    async def test_zh_answer_completes_once(self):
        answer = 'Km 是反应速度达到最大速度一半时的底物浓度。'

        async def round_one(kw):
            await say(kw, 's1', answer)
            return task('t1', answer)

        outcome = await self.run_turn(Host(round_one), context=make_context('zh', message='讲讲 Km'))
        self.assertEqual(self.stream.shown(), answer)
        self.assertEqual(outcome.final_text, answer)

    async def test_final_longer_than_stream_adds_only_the_suffix(self):
        async def round_one(kw):
            await kw['on_live']({'id': 's1', 'text': 'Km is the substrate'})
            return task('t1', 'Km is the substrate concentration at half Vmax.')

        outcome = await self.run_turn(Host(round_one))
        contents = [e[1] for e in self.stream.of('content')]
        self.assertEqual(contents, ['Km is the substrate', ' concentration at half Vmax.'])
        self.assertEqual(self.stream.shown(), outcome.final_text)

    async def test_final_only_host_without_live_text(self):
        async def round_one(kw):
            return task('t1', 'Complete answer from an older Host.')

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), 'Complete answer from an older Host.')
        self.assertEqual(self.stream.of('content')[0][2]['call_kind'], 'llm_final_response')
        self.assertTrue(outcome.completed)

    async def test_a_capability_that_took_the_answer_gets_no_empty_answer_note(self):
        # A drawing written into the answer goes to the canvas (ADR 0045).
        pipeline = Pipeline(override=lambda _context, _final: '')
        pipeline._capability_buffers_visible_output = lambda _context: True

        async def round_one(kw):
            await say(kw, 's1', '```mermaid\ngraph TD\n A-->B\n```')
            return task('t1', '```mermaid\ngraph TD\n A-->B\n```')

        outcome = await self.run_turn(Host(round_one), pipeline)
        self.assertEqual((self.stream.shown(), outcome.final_text, outcome.completed), ('', '', True))

    async def test_multi_message_task_strips_each_echo(self):
        async def round_one(kw):
            await say(kw, 's1', 'First I check the notes.')
            await tool(kw, 'read', 'c1', 3)
            await say(kw, 's2', 'Km measures affinity.')
            return task('t1', 'First I check the notes.\nKm measures affinity.')

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), 'First I check the notes.\nKm measures affinity.')
        self.assertEqual(outcome.final_text, 'First I check the notes.\nKm measures affinity.')
        self.assertEqual(self.stream.shown().count('Km measures affinity.'), 1)
        self.assertEqual(len(self.host.calls), 1, 'a read followed by text needs no continuation')

    async def test_repeated_identical_messages_never_get_a_duplicate_tail(self):
        async def round_one(kw):
            await say(kw, 's1', 'done')
            await say(kw, 's2', 'done')
            return task('t1', 'done\ndone')

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), 'done\ndone')
        self.assertEqual(outcome.final_text, 'done\ndone')

    async def test_tool_call_and_result_cards_are_paired(self):
        async def round_one(kw):
            await tool(kw, 'grep', 'c1', 4)
            await tool(kw, 'grep', 'c1', 9, result='permission denied', error=True)
            await say(kw, 's1', 'Found it.')
            return task('t1', 'Found it.')

        await self.run_turn(Host(round_one))
        calls = self.stream.of('tool_call')
        results = self.stream.of('tool_result')
        self.assertEqual([c[2]['call_id'] for c in calls], ['harness-tool-4:c1', 'harness-tool-9:c1'])
        self.assertEqual([r[2]['call_id'] for r in results], ['harness-tool-4:c1', 'harness-tool-9:c1'])
        self.assertEqual([r[2]['call_state'] for r in results], ['complete', 'error'])
        self.assertEqual({c[2]['tool_call_id'] for c in calls}, {'c1'})
        status = [p[2] for p in self.stream.of('progress') if p[2].get('trace_kind') == 'call_status']
        self.assertEqual([s['call_state'] for s in status], ['complete', 'error'])

    async def test_surface_tool_events_are_not_duplicated_as_cards(self):
        async def round_one(kw):
            kw['on_task'](task('t1', status='running'))
            await kw['on_event']({'type': 'tool/call', 'tool_name': 'invoke_surface_tool', 'call_seq': 3})
            await kw['on_event']({'type': 'tool/result', 'tool_name': 'invoke_surface_tool', 'call_seq': 3})
            await say(kw, 's1', 'Done.')
            return task('t1', 'Done.')

        await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.of('tool_call'), [])
        self.assertEqual(self.stream.shown(), 'Done.')

    async def test_a_shortened_copy_of_an_old_result_is_no_new_step(self):
        # The Host shortens old results to save space. The copy names no tool.
        async def round_one(kw):
            kw['on_task'](task('t1', status='running'))
            await tool(kw, 'grep', 'c1', 4)
            await kw['on_event']({'type': 'tool/result', 'call_id': 'c1', 'text': 'head [...] tail', 'seq': 9})
            await say(kw, 's1', 'Done.')
            return task('t1', 'Done.')

        await self.run_turn(Host(round_one))
        self.assertEqual([r[2]['tool_name'] for r in self.stream.of('tool_result')], ['grep'])


# ---------------------------------------------------------------------------
# Compaction
# ---------------------------------------------------------------------------


class CompactionJourneys(JourneyCase):
    async def test_summary_mid_turn_and_echo_are_never_shown(self):
        async def round_one(kw):
            await say(kw, 'before', 'Checking.')
            await kw['on_event']({'type': 'compaction/start'})
            await kw['on_live']({'id': 'compact', 'text': CHECKPOINT[:40], 'purpose': 'compaction'})
            await kw['on_event']({'type': 'compaction/summary', 'data': {'summary': [
                {'type': 'text', 'text': CHECKPOINT[:30]}, {'type': 'text', 'text': CHECKPOINT[30:]}]}})
            await kw['on_event']({'type': 'compaction/end'})
            for piece in (CHECKPOINT[:25], CHECKPOINT, CHECKPOINT + '\n\nKm is half-saturation.'):
                await kw['on_live']({'id': 'answer', 'text': piece})
            await kw['on_event']({'type': 'assistant/message', 'stream_id': 'answer',
                                  'text': CHECKPOINT + '\n\nKm is half-saturation.'})
            return task('t1', 'Checking.\n' + CHECKPOINT + '\n\nKm is half-saturation.')

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), 'Checking.\nKm is half-saturation.')
        self.assertEqual(outcome.final_text, 'Checking.\nKm is half-saturation.')
        # The learner is told what happens while nothing is written.
        self.assertEqual([meta['call_state'] for _, _, meta in self.stream.events
                          if meta.get('trace_kind') == 'context_condensing'], ['running', 'complete'])
        self.assertNoProtocolLeak('learner reviews enzyme kinetics')

    async def test_untagged_checkpoint_only_turn_stays_quiet(self):
        async def round_one(kw):
            for piece in ('## Pri', CHECKPOINT[:60], CHECKPOINT):
                await kw['on_live']({'id': 'summary', 'text': piece})
            await kw['on_event']({'type': 'assistant/message', 'text': CHECKPOINT, 'seq': 4})
            return task('t1', CHECKPOINT)

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.of('content'), [])
        self.assertEqual(outcome.final_text, '')
        self.assertEqual(len(self.host.calls), 1, 'a checkpoint is not an empty answer to re-ask')

    async def test_tagged_checkpoint_before_answer(self):
        tagged = '<compacted-summary>private notes</compacted-summary>\nKm is affinity.'

        async def round_one(kw):
            await kw['on_live']({'id': 's1', 'text': '<compacted'})
            await kw['on_live']({'id': 's1', 'text': tagged})
            await kw['on_event']({'type': 'assistant/message', 'stream_id': 's1', 'text': tagged})
            return task('t1', tagged)

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), 'Km is affinity.')
        self.assertEqual(outcome.final_text, 'Km is affinity.')


# ---------------------------------------------------------------------------
# Read-only stop, empty answers and finish guards
# ---------------------------------------------------------------------------


class RecoveryJourneys(JourneyCase):
    async def test_read_then_stop_gets_one_quiet_continuation(self):
        async def round_one(kw):
            await say(kw, 'a', 'Let me read the notes.')
            await tool(kw, 'read', 'c1', 2)
            await kw['on_event']({'type': 'assistant/message', 'stream_id': 'b', 'text': ''})
            return task('t1', 'Let me read the notes.')

        async def round_two(kw):
            await say(kw, 'c', 'Km is the half-saturation constant.')
            return task('t2', 'Km is the half-saturation constant.')

        outcome = await self.run_turn(Host(round_one, round_two))
        self.assertEqual(len(self.host.calls), 2)
        self.assertEqual(self.host.calls[1]['text'], turns._continuation_prompt('en'))
        self.assertFalse(self.host.calls[1]['resume'])
        self.assertEqual(self.stream.shown(), 'Let me read the notes.\nKm is the half-saturation constant.')
        self.assertEqual(outcome.final_text, 'Km is the half-saturation constant.')
        self.assertNotIn('interrupted', self.stream.shown())

    async def test_provider_retry_mid_stream_shows_the_answer_once(self):
        # The provider times out half-way through the answer and the Host
        # retries the step with a new model call that streams it all again.
        answer = 'Km is the substrate concentration at which the rate is half of Vmax.'
        for zh in (False, True):
            text = '米氏常数 Km 是反应速率达到最大速率一半时的底物浓度。' if zh else answer
            for explicit in (False, True):
                with self.subTest(zh=zh, host_attempt_event=explicit):
                    async def round_one(kw):
                        await kw['on_live']({'id': 'try-1', 'run_id': 'run-1', 'text': text[:5]})
                        await kw['on_live']({'id': 'try-1', 'run_id': 'run-1', 'text': text[:12]})
                        if explicit:
                            # A Host that projects its failed-attempt record.
                            await kw['on_event']({'type': 'assistant/attempt', 'seq': 3, 'stream_id': 'try-1'})
                        for size in (3, len(text) // 2, len(text)):
                            await kw['on_live']({'id': 'try-2', 'run_id': 'run-1', 'text': text[:size]})
                        await kw['on_event']({'type': 'assistant/message', 'seq': 6, 'stream_id': 'try-2', 'text': text})
                        return task('t1', text)

                    outcome = await self.run_turn(Host(round_one), context=make_context('zh' if zh else 'en'))
                    self.assertEqual(self.stream.shown(), text, 'the learner reads one copy of the answer')
                    self.assertEqual(outcome.final_text, text)
                    self.assertEqual(self.stream.of('error'), [])
                    retracted = [p[2]['call_id'] for p in self.stream.of('progress') if p[2].get('finish_rejected')]
                    self.assertEqual(retracted, ['try-1'])

    async def test_a_host_that_names_no_run_shows_a_repeated_answer_once(self):
        # Older Hosts leave run_id out. The text itself then tells a retry from
        # a second message, and no repeated words appear on screen meanwhile.
        text = '米氏常数 Km 是反应速率达到最大速率一半时的底物浓度。'

        async def round_one(kw):
            await kw['on_live']({'id': 'try-1', 'text': text[:12]})
            for size in (3, 12, 14, len(text)):
                await kw['on_live']({'id': 'try-2', 'text': text[:size]})
                self.assertEqual(self.stream.shown().count(text[:3]), 1)
            await kw['on_event']({'type': 'assistant/message', 'seq': 6, 'stream_id': 'try-2', 'text': text})
            return task('t1', text)

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown().strip(), text)
        self.assertEqual(outcome.final_text, text)

    async def test_a_host_that_names_no_run_rewords_the_retried_answer(self):
        async def round_one(kw):
            await kw['on_live']({'id': 'try-1', 'text': 'Km is the conc'})
            await kw['on_live']({'id': 'try-2', 'text': 'Km equals the substrate concentration.'})
            return task('t1', 'Km equals the substrate concentration.')

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown().strip(), outcome.final_text)

    async def test_a_host_that_names_no_run_keeps_two_real_messages(self):
        first, second = 'Let me check the units.', 'Let me now give Km: 2 mM.'

        async def round_one(kw):
            await kw['on_live']({'id': 'a', 'text': first})
            for size in (7, len(second)):
                await kw['on_live']({'id': 'b', 'text': second[:size]})
            return task('t1', first + '\n' + second)

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), first + '\n' + second)
        self.assertEqual(outcome.final_text, first + '\n' + second)

    async def test_a_message_that_names_no_stream_is_not_shown_twice(self):
        text = 'Vmax is reached when the enzyme is saturated.'

        async def round_one(kw):
            await kw['on_live']({'id': 'live-1', 'text': text[:20]})
            await kw['on_event']({'type': 'assistant/message', 'seq': 4, 'text': text})
            return task('t1', text)

        await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), text)

    async def test_a_failed_task_names_only_its_unfinished_message(self):
        async def round_one(kw):
            await say(kw, 'step-1', 'Let me read your notes.')
            await tool(kw, 'read', 'c1', 3)
            await kw['on_live']({'id': 'step-2', 'run_id': 'run-1', 'text': 'Km is the'})
            return task('t1', status='failed', error={'code': 'SERVER', 'message': 'HTTP 502'})

        await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.of('error')[-1][2]['uncommitted_call_ids'], ['step-2'])

    async def test_provider_retry_before_any_text_changes_nothing(self):
        answer = 'Vmax is reached when the enzyme is saturated.'

        async def round_one(kw):
            await kw['on_live']({'id': 'try-1', 'run_id': 'run-1', 'text': ''})
            await say(kw, 'try-2', answer)
            return task('t1', answer)

        await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), answer)
        self.assertFalse([p for p in self.stream.of('progress') if p[2].get('finish_rejected')])

    async def test_text_before_a_tool_is_kept_when_the_next_call_streams(self):
        # Two committed steps (text + tool, then the answer) are not a retry.
        async def round_one(kw):
            await kw['on_live']({'id': 'step-1', 'run_id': 'run-1', 'text': 'Let me read your notes.'})
            await kw['on_event']({'type': 'assistant/message', 'seq': 2, 'stream_id': 'step-1',
                                  'text': 'Let me read your notes.'})
            await tool(kw, 'read', 'c1', 3)
            await kw['on_live']({'id': 'step-2', 'run_id': 'run-1', 'text': 'Your notes define Km.'})
            await kw['on_event']({'type': 'assistant/message', 'seq': 6, 'stream_id': 'step-2',
                                  'text': 'Your notes define Km.'})
            return task('t1', 'Let me read your notes.\nYour notes define Km.')

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), 'Let me read your notes.\nYour notes define Km.')
        self.assertEqual(outcome.final_text, 'Let me read your notes.\nYour notes define Km.')
        self.assertFalse([p for p in self.stream.of('progress') if p[2].get('finish_rejected')])

    async def test_a_retry_after_a_committed_tool_step_retracts_only_the_failed_attempt(self):
        lead, answer = 'Let me read your notes.', 'Your notes define Km as the half-saturation constant.'

        async def round_one(kw):
            await kw['on_live']({'id': 'step-1', 'run_id': 'run-1', 'text': lead})
            await kw['on_event']({'type': 'assistant/message', 'seq': 2, 'stream_id': 'step-1', 'text': lead})
            await tool(kw, 'read', 'c1', 3)
            await kw['on_live']({'id': 'step-2a', 'run_id': 'run-1', 'text': answer[:15]})
            await kw['on_live']({'id': 'step-2b', 'run_id': 'run-1', 'text': answer})
            await kw['on_event']({'type': 'assistant/message', 'seq': 8, 'stream_id': 'step-2b', 'text': answer})
            return task('t1', lead + '\n' + answer)

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(self.stream.shown(), lead + '\n' + answer)
        self.assertEqual(outcome.final_text, lead + '\n' + answer)
        self.assertEqual(self.stream.shown().count(answer[:15]), 1)

    async def test_live_answer_after_read_needs_no_continuation(self):
        async def round_one(kw):
            await kw['on_live']({'id': 'first', 'text': 'working'})
            await tool(kw, 'read', 'c1', 2)
            await kw['on_live']({'id': 'last', 'text': 'do'})
            return task('t1', 'working\ndone')

        outcome = await self.run_turn(Host(round_one))
        self.assertEqual(len(self.host.calls), 1)
        self.assertEqual(self.stream.shown(), 'working\ndone')
        self.assertEqual(outcome.final_text, 'working\ndone')

    async def test_read_then_stop_twice_ends_with_a_visible_note(self):
        async def stalled(kw, lead):
            if lead:
                await say(kw, 'a', '我先看一下资料。')
            await tool(kw, 'read', 'c' + str(len(self.host.calls)), 2)
            return task('t' + str(len(self.host.calls)), '我先看一下资料。' if lead else '')

        async def round_one(kw):
            return await stalled(kw, True)

        async def round_two(kw):
            return await stalled(kw, False)

        outcome = await self.run_turn(Host(round_one, round_two), context=make_context('zh'))
        note = turns._incomplete_finish_note('zh')
        self.assertTrue(outcome.completed)
        self.assertIn(note, outcome.final_text)
        self.assertEqual(self.stream.shown(), '我先看一下资料。\n\n' + note)
        self.assertEqual(self.host.calls[1]['text'], turns._continuation_prompt('zh'))

    async def test_continuation_reusing_an_earlier_stream_id_is_still_shown(self):
        async def round_one(kw):
            await say(kw, 'a', 'Let me read.')
            await tool(kw, 'read', 'c1', 2)
            return task('t1', 'Let me read.')

        async def round_two(kw):
            # The Host labels a message with the newest live response that
            # started before it, which can be the previous round's.
            await kw['on_event']({'type': 'assistant/message', 'stream_id': 'a', 'text': 'Km is affinity.'})
            return task('t2', 'Km is affinity.')

        outcome = await self.run_turn(Host(round_one, round_two))
        self.assertEqual(outcome.final_text, 'Km is affinity.')
        self.assertIn('Km is affinity.', self.stream.shown())
        self.assertEqual(self.stream.shown().count('Km is affinity.'), 1)

    async def test_empty_final_is_asked_once_then_noted(self):
        async def empty(kw):
            return task('t' + str(len(self.host.calls)), '')

        outcome = await self.run_turn(Host(empty, empty))
        self.assertEqual(self.host.calls[1]['text'], turns._empty_final_prompt('en'))
        self.assertEqual(outcome.final_text, turns._empty_final_note('en'))
        self.assertEqual(self.stream.shown(), turns._empty_final_note('en'))

    async def test_finish_guard_unmet_once_retracts_and_corrects(self):
        pipeline = Pipeline(finish=['Pose the quiz with the card tool.', ''])

        async def round_one(kw):
            await say(kw, 'r1', 'Which is right? A B C D')
            return task('t1', 'Which is right? A B C D')

        async def round_two(kw):
            await say(kw, 'r2', 'Here is the fixed answer.')
            return task('t2', 'Here is the fixed answer.')

        outcome = await self.run_turn(Host(round_one, round_two), pipeline)
        self.assertEqual(self.host.calls[1]['text'], 'Pose the quiz with the card tool.')
        self.assertEqual(self.stream.shown(), 'Here is the fixed answer.')
        retracted = [p[2] for p in self.stream.of('progress') if p[2].get('finish_rejected')]
        self.assertEqual([r['call_id'] for r in retracted], ['r1'])
        self.assertEqual(pipeline.finish_calls, ['Which is right? A B C D', 'Here is the fixed answer.'])
        self.assertEqual(outcome.final_text, 'Here is the fixed answer.')
        self.assertEqual(pipeline.settle_calls, 1, 'the ordinary finish still asks to settle')

    async def test_every_message_of_a_rejected_round_is_retracted(self):
        pipeline = Pipeline(finish=['fix it', ''])

        async def round_one(kw):
            await say(kw, 'r1a', 'Let me think.')
            await tool(kw, 'grep', 'c1', 3)
            await say(kw, 'r1b', 'Which is right? A B C D')
            return task('t1', 'Let me think.\nWhich is right? A B C D')

        async def round_two(kw):
            await say(kw, 'r2', 'Corrected answer.')
            return task('t2', 'Corrected answer.')

        await self.run_turn(Host(round_one, round_two), pipeline)
        retracted = [p[2]['call_id'] for p in self.stream.of('progress') if p[2].get('finish_rejected')]
        self.assertEqual(retracted, ['r1a', 'r1b'])
        self.assertEqual(self.stream.shown(), 'Corrected answer.')

    async def test_finish_guard_unmet_twice_settles_without_error(self):
        for settled in (True, False):
            with self.subTest(settled=settled):
                pipeline = Pipeline(finish=['fix it', 'still not fixed'], settle=settled)

                async def round_one(kw):
                    await say(kw, 'r1', 'first answer')
                    return task('t1', 'first answer')

                async def round_two(kw):
                    await say(kw, 'r2', 'second answer')
                    return task('t2', 'second answer')

                outcome = await self.run_turn(Host(round_one, round_two), pipeline)
                self.assertTrue(outcome.completed)
                self.assertEqual(outcome.final_text, 'second answer')
                self.assertEqual(self.stream.shown(), 'second answer')
                self.assertEqual(self.stream.of('error'), [])
                self.assertEqual(len(self.host.calls), 2, 'never a third model round')
                retracted = [p[2]['call_id'] for p in self.stream.of('progress') if p[2].get('finish_rejected')]
                self.assertEqual(retracted, ['r1'], 'the kept answer is never retracted')
                self.assertNoProtocolLeak()

    async def test_failed_correction_round_keeps_the_first_answer(self):
        pipeline = Pipeline(finish=['fix it'])

        async def round_one(kw):
            await say(kw, 'r1', 'A complete first answer.')
            return task('t1', 'A complete first answer.')

        async def round_two(kw):
            return task('t2', status='failed', error={'code': 'PROVIDER_TIMEOUT', 'message': 'upstream timeout'})

        outcome = await self.run_turn(Host(round_one, round_two), pipeline)
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.final_text, 'A complete first answer.')
        self.assertEqual(self.stream.of('error'), [])
        self.assertEqual(self.stream.shown(), 'A complete first answer.')
        self.assertNoProtocolLeak('upstream timeout')

    async def test_failed_continuation_round_keeps_lead_in_and_note(self):
        async def round_one(kw):
            await say(kw, 'a', 'Let me read.')
            await tool(kw, 'read', 'c1', 2)
            return task('t1', 'Let me read.')

        async def round_two(kw):
            return task('t2', status='failed', error={'code': 'PROVIDER_TIMEOUT', 'message': 'timeout'})

        outcome = await self.run_turn(Host(round_one, round_two))
        self.assertTrue(outcome.completed)
        self.assertEqual(self.stream.of('error'), [])
        self.assertEqual(self.stream.shown(), 'Let me read.\n\n' + turns._incomplete_finish_note('en'))


# ---------------------------------------------------------------------------
# Host failure, cancellation and usage
# ---------------------------------------------------------------------------


class TerminalJourneys(JourneyCase):
    async def test_failed_and_cancelled_tasks_end_with_one_terminal_event(self):
        for status in ('failed', 'cancelled'):
            with self.subTest(status=status):
                async def round_one(kw):
                    kw['on_task'](task('t-' + status, status='running'))
                    await say(kw, 's1', 'Partial')
                    return task('t-' + status, status=status,
                                error={'code': 'MODEL_OUTPUT_LIMIT', 'message': 'limit', 'retryable': True})

                outcome = await self.run_turn(Host(round_one))
                self.assertFalse(outcome.completed)
                self.assertEqual(outcome.final_text, '')
                errors = self.stream.of('error')
                self.assertEqual(len(errors), 1)
                meta = errors[0][2]
                self.assertEqual(meta['task_id'], 't-' + status)
                self.assertEqual(meta['status'], status)
                self.assertTrue(meta['turn_terminal'])
                self.assertEqual(meta['error_code'], 'MODEL_OUTPUT_LIMIT')
                self.assertTrue(meta['retryable'])
                self.assertFalse(self.context.capability_output.answer_published)

    async def test_string_error_and_missing_error_are_normalised(self):
        for error in ('plain text failure', None):
            with self.subTest(error=error):
                async def round_one(kw):
                    return task('t1', status='failed', error=error, recovery='Retry later.')

                outcome = await self.run_turn(Host(round_one))
                meta = self.stream.of('error')[0][2]
                self.assertIsInstance(meta['execution_error'], dict)
                self.assertEqual(meta['error_code'], 'failed')
                self.assertEqual(outcome.final_text, '')

    async def test_empty_round_then_failed_follow_up_ends_calmly_without_replay(self):
        # Round 0 completed with nothing visible; its quiet follow-up failed.
        # An error here would be resumed by the turn runtime from round 0,
        # replaying round 0's cards and usage. The turn ends calmly instead.
        async def round_one(kw):
            await tool(kw, 'write', 'c1', 2)
            return task('t1', '', usage={'inputTokens': 3, 'outputTokens': 1, 'totalTokens': 4})

        async def round_two(kw):
            return task('t2', status='failed', error={'code': 'X', 'message': 'boom'})

        outcome = await self.run_turn(Host(round_one, round_two))
        self.assertTrue(outcome.completed)
        self.assertEqual(self.stream.of('error'), [])
        self.assertEqual(outcome.final_text, turns._empty_final_note('en'))
        self.assertEqual(self.stream.shown(), turns._empty_final_note('en'))
        self.assertEqual(len(self.host.calls), 2)
        self.assertEqual(len(self.stream.of('tool_call')), 1)
        self.assertNoProtocolLeak('boom')

    async def test_cancelled_follow_up_round_is_marked_and_not_resumable(self):
        async def round_one(kw):
            return task('t1', '')

        async def round_two(kw):
            return task('t2', status='cancelled', error={'code': 'cancelled', 'message': 'Stopped.'})

        outcome = await self.run_turn(Host(round_one, round_two))
        self.assertFalse(outcome.completed)
        [error] = self.stream.of('error')
        self.assertTrue(error[2]['follow_up_round'])
        self.assertEqual(error[2]['harness_round'], 1)
        self.assertEqual(error[2]['task_id'], 't2')

    async def test_round_zero_failure_stays_resumable(self):
        async def round_one(kw):
            return task('t1', status='failed', error={'code': 'SERVER', 'message': 'boom'})

        await self.run_turn(Host(round_one))
        [error] = self.stream.of('error')
        self.assertNotIn('follow_up_round', error[2])
        self.assertEqual(error[2]['harness_round'], 0)

    async def test_resumed_attempt_replaying_host_events_never_double_counts_usage(self):
        # The turn runtime resumes a failed round-0 task: the Host re-admits it
        # and replays its earlier events (same seq) before the new ones.
        collector = metrics.TurnUsage()
        token = metrics.current_usage.set(collector)

        async def first(kw):
            kw['on_task']({'id': 't1', 'status': 'running'})
            await say(kw, 's1', 'Km is', usage={'inputTokens': 10, 'outputTokens': 2}, seq=4)
            return task('t1', status='failed', error={'code': 'SERVER', 'message': 'reset'})

        async def resumed(kw):
            kw['on_task']({'id': 't1', 'status': 'running'})
            await say(kw, 's1', 'Km is', usage={'inputTokens': 10, 'outputTokens': 2}, seq=4)
            await say(kw, 's2', 'Km is the half-Vmax concentration.',
                      usage={'inputTokens': 6, 'outputTokens': 3}, seq=7)
            # The aggregate repeats both calls and must not be added either.
            return task('t1', 'Km is\nKm is the half-Vmax concentration.',
                        usage={'inputTokens': 16, 'outputTokens': 5, 'totalTokens': 21})

        try:
            await self.run_turn(Host(first))
            first_pipeline = self.pipeline
            await self.run_turn(Host(resumed))
        finally:
            metrics.current_usage.reset(token)
        self.assertEqual(len(collector.calls), 2)
        self.assertEqual(sum(c['total_tokens'] for c in collector.calls), 12 + 9)
        self.assertEqual(len(first_pipeline._usage.calls) + len(self.pipeline._usage.calls), 2)

    async def test_usage_counts_once_across_messages_aggregate_and_rounds(self):
        pipeline = Pipeline(finish=['fix it', ''])
        collector = metrics.TurnUsage()
        token = metrics.current_usage.set(collector)

        async def round_one(kw):
            await say(kw, 's1', 'one', usage={'inputTokens': 10, 'cacheReadTokens': 5, 'outputTokens': 2})
            await say(kw, 's2', 'two', usage={'inputTokens': 4, 'outputTokens': 1, 'reasoningTokens': 3})
            # The aggregate repeats the same calls and must not be added.
            return task('t1', 'one\ntwo', usage={'inputTokens': 19, 'outputTokens': 3, 'totalTokens': 22})

        async def round_two(kw):
            await say(kw, 's3', 'three')
            return task('t2', 'three', usage={'inputTokens': 7, 'outputTokens': 1, 'totalTokens': 8})

        try:
            await self.run_turn(Host(round_one, round_two), pipeline)
        finally:
            metrics.current_usage.reset(token)
        summary = self.context.metadata['usage_summary']
        self.assertEqual(summary['total_calls'], 3)
        self.assertEqual(summary['prompt_tokens'], 15 + 4 + 7)
        self.assertEqual(summary['completion_tokens'], 2 + 1 + 1)
        self.assertEqual(summary['total_tokens'], 17 + 5 + 8)
        self.assertEqual(summary['cache_read_input_tokens'], 5)
        self.assertEqual(self.context.runtime.usage_summary, summary)
        self.assertEqual(len(pipeline._usage.calls), 3)
        self.assertEqual(sum(c['total_tokens'] for c in pipeline._usage.calls), 30)
        self.assertEqual(len(collector.calls), 3)

    async def test_failed_task_usage_is_still_recorded(self):
        async def round_one(kw):
            return task('t1', status='failed', error={'code': 'X', 'message': 'x'},
                        usage={'inputTokens': 3, 'outputTokens': 1})

        await self.run_turn(Host(round_one))
        self.assertEqual(self.context.metadata['usage_summary']['total_tokens'], 4)


# ---------------------------------------------------------------------------
# Learner question cards
# ---------------------------------------------------------------------------


class QuestionJourneys(JourneyCase):
    QUESTION = {'id': 'q1', 'questions': [{'id': 'level', 'question': 'Which level?', 'header': 'Level',
                                           'options': [{'label': 'Basic'}, {'label': 'Exam'}]}]}

    async def ask(self, waiter, record=None, language='en'):
        replies = []

        async def round_one(kw):
            replies.append(await kw['on_question'](record or self.QUESTION))
            await say(kw, 's1', 'Thanks.')
            return task('t1', 'Thanks.')

        context = make_context(language, waiter=waiter)
        await self.run_turn(Host(round_one), context=context)
        self.assertIs(context.runtime.wait_for_user_reply, waiter, 'the native waiter is restored')
        return replies[0]

    async def test_answered_card_selects_the_option(self):
        async def waiter():
            return {'answers': [{'questionId': 'level', 'text': 'Exam'}]}

        self.assertEqual(await self.ask(waiter), {'answers': [{'id': 'level', 'selected': ['Exam']}]})
        self.assertEqual(self.pipeline.dispatched, ['ask_user'])

    async def test_the_card_is_the_only_row_of_a_question(self):
        async def waiter():
            return {'answers': [{'questionId': 'level', 'text': 'Exam'}]}

        async def round_one(kw):
            asked = {'tool_name': 'ask_user_question', 'call_id': 'c1', 'call_seq': 3}
            await kw['on_event']({'type': 'tool/call', **asked, 'arguments': self.QUESTION})
            await kw['on_question'](self.QUESTION)
            await kw['on_event']({'type': 'tool/result', **asked, 'text': 'Exam'})
            await tool(kw, 'read', 'c2', 5)
            await say(kw, 's1', 'Thanks.')
            return task('t1', 'Thanks.')

        await self.run_turn(Host(round_one), context=make_context('en', waiter=waiter))
        self.assertEqual(self.pipeline.dispatched, ['ask_user'])
        rows = [event for kind in ('tool_call', 'tool_result') for event in self.stream.of(kind)]
        self.assertEqual([event[1] for event in rows], ['read', 'read'])
        policy = (Path(turns.__file__).parent / 'harness/permission_policy.mjs').read_text(encoding='utf-8')
        named = re.search(r'MODEL_QUESTION_TOOLS = Object\.freeze\(new Set\(\[(.*?)\]\)\)', policy)[1]
        self.assertEqual({name.strip(" '") for name in named.split(',')}, turns._QUESTION_TOOLS)

    async def test_typed_answer_is_free_text(self):
        async def waiter():
            return '只讲考试重点'

        self.assertEqual(await self.ask(waiter, language='zh'),
                         {'answers': [{'id': 'level', 'selected': [], 'custom': '只讲考试重点'}]})

    async def test_multi_select_answer_is_split(self):
        record = {'id': 'q2', 'questions': [{'id': 'topics', 'question': 'Pick', 'multiSelect': True,
                                             'options': [{'label': 'Km'}, {'label': 'Vmax'}, {'label': 'Kcat'}]}]}

        async def waiter():
            return {'answers': [{'questionId': 'topics', 'text': 'Km、Vmax'}]}

        self.assertEqual(await self.ask(waiter, record),
                         {'answers': [{'id': 'topics', 'selected': ['Km', 'Vmax']}]})

    async def test_cancelled_card_releases_the_host(self):
        async def waiter():
            return None

        self.assertEqual(await self.ask(waiter), {'cancel': True})
        self.assertEqual(self.stream.shown(), 'Thanks.')

    async def test_noninteractive_surface_cancels_without_consent(self):
        self.assertEqual(await self.ask(None), {'cancel': True})
        self.assertEqual(self.pipeline.dispatched, [])

    async def test_permission_card_answer_and_detail(self):
        record = {'id': 'perm', 'questions': [{
            'id': 'terminal_permission', 'question': 'Run this command?', 'detail': '```\nls -la\n```',
            'options': [{'label': 'Deny'}, {'label': 'Allow once'}]}]}

        async def waiter():
            return {'answers': [{'questionId': next(iter(self.card_ids)), 'text': 'Allow once'}]}

        self.card_ids = []
        original = Pipeline._dispatch_tool_calls

        async def capture(pipeline, **kw):
            self.card_ids.append(__import__('json').loads(kw['tool_calls'][0]['arguments'])['questions'][0]['id'])
            return await original(pipeline, **kw)

        with patch.object(Pipeline, '_dispatch_tool_calls', capture):
            reply = await self.ask(waiter, record)
        self.assertEqual(reply, {'answers': [{'id': 'terminal_permission', 'selected': ['Allow once']}]})
        self.assertIn('ls -la', ''.join(e[1] for e in self.stream.of('content')))
        # The card holds the program. The answer, which is copied and read aloud, does not.
        self.assertEqual(self.stream.shown(), 'Thanks.')

    def capture_cards(self):
        """Record each ask_user card the learner is shown, in order."""
        cards = []
        original = Pipeline._dispatch_tool_calls

        async def capture(pipeline, **kw):
            cards.append(__import__('json').loads(kw['tool_calls'][0]['arguments'])['questions'])
            return await original(pipeline, **kw)

        return cards, patch.object(Pipeline, '_dispatch_tool_calls', capture)

    async def test_several_permission_questions_are_asked_one_at_a_time(self):
        # The Host can batch a command review, a desktop grant and a question.
        # Each is shown on its own; none is declined for the learner.
        record = {'id': 'perm', 'questions': [
            {'id': 'terminal_permission', 'question': 'Run the tests?', 'detail': '```\npytest -q\n```',
             'options': [{'label': 'Deny'}, {'label': 'Allow once'}]},
            {'id': 'desktop_permission', 'question': 'Open the browser window?',
             'options': [{'label': 'Keep desktop off'}, {'label': 'Allow this task'}]},
            {'id': 'other', 'question': 'Which chapter next?', 'options': [{'label': '3'}, {'label': '4'}]}]}
        cards, patch_cards = self.capture_cards()
        picks = iter(['Allow once', 'Keep desktop off'])

        async def waiter():
            card = cards[-1][0]
            if card['id'] == 'other':
                return {'answers': [{'questionId': 'other', 'text': '4'}]}
            return {'answers': [{'questionId': card['id'], 'text': next(picks)}]}

        with patch_cards:
            reply = await self.ask(waiter, record)
        self.assertEqual([len(card) for card in cards], [1, 1, 1])
        self.assertTrue(cards[0][0]['id'].startswith('terminal_permission_'))
        self.assertTrue(cards[1][0]['id'].startswith('desktop_permission_'))
        self.assertEqual(reply, {'answers': [
            {'id': 'terminal_permission', 'selected': ['Allow once']},
            {'id': 'desktop_permission', 'selected': ['Keep desktop off']},
            {'id': 'other', 'selected': ['4']}]})
        self.assertIn('pytest -q', ''.join(e[1] for e in self.stream.of('content')))

    async def test_dismissing_the_second_permission_card_cancels_only_then(self):
        record = {'id': 'perm', 'questions': [
            {'id': 'terminal_permission', 'question': 'Run?', 'detail': 'ls',
             'options': [{'label': 'Deny'}, {'label': 'Allow once'}]},
            {'id': 'desktop_permission', 'question': 'Desktop?',
             'options': [{'label': 'Keep desktop off'}, {'label': 'Allow this task'}]}]}
        cards, patch_cards = self.capture_cards()

        async def waiter():
            if len(cards) == 1:
                return {'answers': [{'questionId': cards[0][0]['id'], 'text': 'Allow once'}]}
            return None  # the learner closed the second card

        with patch_cards:
            self.assertEqual(await self.ask(waiter, record), {'cancel': True})
        self.assertEqual(len(cards), 2)

    async def test_long_permission_prompt_is_shortened_on_the_card_and_shown_in_full(self):
        long_prompt = 'Allow DeepSteam to reorganise these files? ' + 'notes/chapter.md ' * 80 + 'END-OF-LIST'
        record = {'id': 'perm', 'questions': [{
            'id': 'desktop_permission', 'question': long_prompt,
            'options': [{'label': 'Keep desktop off'}, {'label': 'Allow this task'}]}]}
        cards, patch_cards = self.capture_cards()

        async def waiter():
            return {'answers': [{'questionId': cards[-1][0]['id'], 'text': 'Allow this task'}]}

        with patch_cards:
            reply = await self.ask(waiter, record)
        self.assertEqual(reply, {'answers': [{'id': 'desktop_permission', 'selected': ['Allow this task']}]})
        self.assertLessEqual(len(cards[0][0]['prompt']), 800)
        self.assertNotIn('END-OF-LIST', cards[0][0]['prompt'])
        self.assertIn('END-OF-LIST', self.stream.shown(), 'the full text stays readable above the card')

    async def test_terminal_permission_without_command_detail_still_asks(self):
        record = {'id': 'perm', 'questions': [{
            'id': 'terminal_permission', 'question': 'Run the formatter on notes.md?',
            'options': [{'label': 'Deny'}, {'label': 'Allow once'}]}]}
        cards, patch_cards = self.capture_cards()

        async def waiter():
            return {'answers': [{'questionId': cards[-1][0]['id'], 'text': 'Deny'}]}

        with patch_cards:
            reply = await self.ask(waiter, record)
        self.assertEqual(len(cards), 1, 'the learner decides; nothing is declined silently')
        self.assertEqual(reply, {'answers': [{'id': 'terminal_permission', 'selected': ['Deny']}]})

    async def test_unknown_permission_options_are_never_presented(self):
        record = {'id': 'perm', 'questions': [{
            'id': 'terminal_permission', 'question': 'Run?', 'detail': 'ls',
            'options': [{'label': 'Deny'}, {'label': 'Allow forever'}]}]}

        async def waiter():
            raise AssertionError('an unknown grant must never be offered')

        self.assertEqual(await self.ask(waiter, record), {'cancel': True})


# ---------------------------------------------------------------------------
# Mastery turns
# ---------------------------------------------------------------------------


def card_override(context, final):
    """Mastery's final_text_override: a posted card ends the turn on the card."""
    state = context.metadata.setdefault('_card_state', {})
    if state.pop('posted', False) and not final.strip():
        return ''
    return None


class MasteryJourneys(JourneyCase):
    def mastery_pipeline(self, **kw):
        pipeline = Pipeline(override=card_override, **kw)
        original = pipeline._dispatch_tool_calls

        async def dispatch(**call):
            result = await original(**call)
            if call['tool_calls'][0]['name'] in {'mastery_quiz', 'mastery_explain'}:
                call['context'].metadata.setdefault('_card_state', {})['posted'] = True
            return result

        pipeline._dispatch_tool_calls = dispatch
        return pipeline

    async def test_a_new_session_starts_from_the_lesson_that_the_learner_saw(self):
        # The earlier teaching loop left its tool calls behind. They hold no
        # word that the Host could use, so the visible conversation counts.
        async def answer(kw):
            await say(kw, 's1', 'Two layers.')
            return task('t1', 'Two layers.')

        context = make_context('en', mastery=True)
        context.runtime.model_history = [{'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'c1'}]},
                                         {'role': 'tool', 'tool_call_id': 'c1', 'content': 'posted'}]
        lesson = {'role': 'assistant', 'content': '[Shown to the learner on a card]\n' + 'A membrane has two layers. ' * 1200}
        context.conversation_history = [{'role': 'system', 'content': 'Began with cells.'},
                                        {'role': 'user', 'content': 'Teach me membranes.'}, lesson]
        await self.run_turn(Host(answer), self.mastery_pipeline(), context)
        interaction = self.host.calls[0]['interaction']
        self.assertEqual([{'role': 'user', 'content': 'Teach me membranes.'}, lesson], json.loads(interaction['history']))
        self.assertIn('[Conversation summary]\nBegan with cells.',
                      interaction['history_summary'] or interaction['runtime_context'])

    async def test_posted_card_suppresses_surrounding_prose(self):
        pipeline = self.mastery_pipeline(dispatch_meta={'mastery_quiz': {'mastery_quiz': {'id': 'card-1'}}})

        async def round_one(kw):
            await say(kw, 's1', 'Ask a discriminating card.\n关于 Km，下列哪项正确？A ... Correct A.')
            entry = turns._contexts[kw['interaction']['context_ref']]
            result = await turns._invoke(entry, 'mastery_quiz', {'question': 'Km?'}, 'quiz-1')
            self.assertTrue(result['terminate'])
            await say(kw, 's2', 'The card is above; answer it.')
            return task('t1', 'Ask a discriminating card.\n关于 Km，下列哪项正确？A ... Correct A.\n'
                              'The card is above; answer it.')

        outcome = await self.run_turn(Host(round_one), pipeline, make_context('zh', mastery=True))
        self.assertEqual(self.stream.of('content'), [], 'the card is the whole visible artefact')
        self.assertEqual(outcome.final_text, '')
        cards = [e for e in self.stream.of('tool_result') if e[1] == 'mastery_quiz']
        self.assertEqual(len(cards), 1)
        self.assertEqual(len(self.host.calls), 1)

    async def test_card_posted_while_settling_reaches_the_learner(self):
        card = {'mastery_quiz': {'id': 'server-card'}, 'mastery_question': {'question': 'Km?'}}

        def settle(context):
            # MasteryLoopCapability.settle_finish queues the server-built card.
            if not context.metadata.get('_settled_once'):
                context.metadata['_settled_once'] = True
                context.metadata.setdefault('_settled_cards', []).append(
                    {'tool_name': 'mastery_quiz', 'content': 'posted', 'metadata': card})
            return True

        for unmet in (['Pose the card.', 'Still no card.'], []):
            with self.subTest(rounds=len(unmet) or 1):
                pipeline = self.mastery_pipeline(finish=list(unmet), settle=settle)

                async def answer(kw):
                    await say(kw, 'r' + str(len(self.host.calls)), 'Which is right?\nA. 1\nB. 2\nC. 3')
                    return task('t' + str(len(self.host.calls)), 'Which is right?\nA. 1\nB. 2\nC. 3')

                rounds = [answer, answer] if unmet else [answer]
                outcome = await self.run_turn(Host(*rounds), pipeline, make_context('en', mastery=True))
                cards = [e for e in self.stream.of('tool_result') if e[2].get('tool_metadata') == card]
                self.assertEqual(len(cards), 1, 'the settled card is published exactly once')
                calls = [e for e in self.stream.of('tool_call') if e[2]['call_id'] == cards[0][2]['call_id']]
                self.assertEqual(len(calls), 1, 'the card has its paired call')
                self.assertEqual(self.stream.shown(), '', 'the card is the whole visible artefact')
                self.assertEqual(outcome.final_text, '')
                self.assertTrue(outcome.completed)
                self.assertEqual(self.stream.of('error'), [])
                self.assertNotIn('_settled_cards', self.context.metadata)

    async def test_planning_notes_are_stripped_from_teaching(self):
        text = ('Pose. 先复习竞争性抑制。\n'
                'due_reviews 3. Next: m1_kp5 (别构调节)\n'
                'Next: m1_kp6\n'
                '竞争性抑制剂提高表观 Km，不改变 Vmax。')

        async def round_one(kw):
            await say(kw, 's1', text)
            return task('t1', text)

        outcome = await self.run_turn(Host(round_one), self.mastery_pipeline(), make_context('zh', mastery=True))
        expected = '先复习竞争性抑制。\n竞争性抑制剂提高表观 Km，不改变 Vmax。'
        self.assertEqual(self.stream.shown(), expected)
        self.assertEqual(outcome.final_text, expected)
        self.assertNoProtocolLeak()

    async def test_provider_retry_mid_stream_in_mastery_shows_the_teaching_once(self):
        text = ('Pose. 先复习竞争性抑制。\n'
                '竞争性抑制剂提高表观 Km，不改变 Vmax。')

        async def round_one(kw):
            await kw['on_live']({'id': 'try-1', 'run_id': 'run-1', 'text': text[:14]})
            await kw['on_live']({'id': 'try-2', 'run_id': 'run-1', 'text': text[:10]})
            await kw['on_live']({'id': 'try-2', 'run_id': 'run-1', 'text': text})
            await kw['on_event']({'type': 'assistant/message', 'seq': 5, 'stream_id': 'try-2', 'text': text})
            return task('t1', text)

        outcome = await self.run_turn(Host(round_one), self.mastery_pipeline(), make_context('zh', mastery=True))
        expected = '先复习竞争性抑制。\n竞争性抑制剂提高表观 Km，不改变 Vmax。'
        self.assertEqual(self.stream.shown(), expected)
        self.assertEqual(outcome.final_text, expected)
        self.assertEqual(self.stream.shown().count('先复习竞争性抑制'), 1)
        self.assertNoProtocolLeak()

    async def test_planning_only_reply_becomes_a_short_continue(self):
        async def round_one(kw):
            await say(kw, 's1', 'due_reviews 2. Next: m1_kp5\nPose.')
            return task('t1', 'due_reviews 2. Next: m1_kp5\nPose.')

        outcome = await self.run_turn(Host(round_one), self.mastery_pipeline(), make_context('en', mastery=True))
        self.assertEqual(outcome.final_text, turns._planning_continue('en'))
        self.assertEqual(self.stream.shown(), turns._planning_continue('en'))
        self.assertNoProtocolLeak()

    async def test_mastery_messages_keep_their_boundary(self):
        async def round_one(kw):
            await say(kw, 's1', 'Km 是半饱和常数。')
            await say(kw, 's2', '它反映亲和力。')
            return task('t1', 'Km 是半饱和常数。\n它反映亲和力。')

        outcome = await self.run_turn(Host(round_one), self.mastery_pipeline(), make_context('zh', mastery=True))
        self.assertEqual(self.stream.shown(), 'Km 是半饱和常数。\n它反映亲和力。')
        self.assertEqual(outcome.final_text, self.stream.shown())

    async def test_mastery_unstreamed_tail_is_not_lost(self):
        async def round_one(kw):
            await say(kw, 's1', 'Km 是半饱和常数。')
            # The last message never reached this poll as an event.
            return task('t1', 'Km 是半饱和常数。\n它反映亲和力。')

        outcome = await self.run_turn(Host(round_one), self.mastery_pipeline(), make_context('zh', mastery=True))
        self.assertEqual(self.stream.shown(), 'Km 是半饱和常数。\n它反映亲和力。')
        self.assertEqual(outcome.final_text, self.stream.shown())

    async def test_rejected_mastery_prose_never_leaks_after_correction(self):
        pipeline = self.mastery_pipeline(finish=['Use mastery_quiz instead of prose.', ''])

        async def round_one(kw):
            await say(kw, 'r1', 'Which is correct?\nA. one\nB. two\nC. three')
            return task('t1', 'Which is correct?\nA. one\nB. two\nC. three')

        async def round_two(kw):
            await say(kw, 'r2', '我们换一种方式复习。')
            return task('t2', '我们换一种方式复习。')

        outcome = await self.run_turn(Host(round_one, round_two), pipeline, make_context('zh', mastery=True))
        self.assertEqual(self.stream.shown(), '我们换一种方式复习。')
        self.assertNotIn('Which is correct', ''.join(e[1] for e in self.stream.of('content')))
        self.assertEqual(outcome.final_text, '我们换一种方式复习。')

    async def test_empty_final_after_graded_card_gets_the_grade_sentence(self):
        for language, expected in (('zh', '这道题答对了'), ('en', 'Correct')):
            with self.subTest(language=language):
                grade = {'result': {'is_correct': True}, 'mastered': False,
                         'next': {'knowledge_point_name': '别构调节'}}
                context = make_context(language, mastery=True, metadata={'mastery_card_grade': {'mastery_grade': grade}})

                async def round_one(kw):
                    return task('t1', '')

                outcome = await self.run_turn(Host(round_one), self.mastery_pipeline(), context)
                self.assertIn(expected, outcome.final_text)
                self.assertIn('别构调节', outcome.final_text)
                self.assertEqual(self.stream.shown(), outcome.final_text)
                self.assertEqual(len(self.host.calls), 1, 'a graded turn is not re-asked')

    async def test_grade_from_tool_then_empty_final(self):
        grade = {'result': {'is_correct': False}, 'mastered': False, 'next': {}}
        pipeline = self.mastery_pipeline(dispatch_meta={'mastery_grade': {'mastery_grade': grade}})

        async def round_one(kw):
            entry = turns._contexts[kw['interaction']['context_ref']]
            await turns._invoke(entry, 'mastery_grade', {'answer': 'B'}, 'grade-1')
            return task('t1', '')

        outcome = await self.run_turn(Host(round_one), pipeline, make_context('en', mastery=True))
        self.assertEqual(outcome.final_text, turns._mastery_grade_fallback(grade, 'en'))
        self.assertEqual(self.stream.shown(), outcome.final_text)

    async def test_topic_switch_mid_turn_shows_only_the_receipt(self):
        for language in ('zh', 'en'):
            with self.subTest(language=language):
                pipeline = self.mastery_pipeline()
                context = make_context(language, mastery=True, metadata={'mastery_path_id': 'path-old'})
                context.metadata['mastery_policy'] = NS(allows_tool=lambda name: True)

                async def round_one(kw):
                    await say(kw, 's1', 'Switching you to the new course. Next: m2_kp1')
                    entry = turns._contexts[kw['interaction']['context_ref']]
                    result = await turns._invoke(entry, 'mastery_switch', {'path_id': 'path-new'}, 'switch-1')
                    self.assertTrue(result['mastery_changed'])
                    # A late message and a late question belong to the old topic.
                    await say(kw, 's2', 'Old topic question?')
                    self.assertEqual(await kw['on_question']({'id': 'late', 'questions': [{'id': 'x'}]}),
                                     {'cancel': True})
                    return task('t1', 'Switching you to the new course. Next: m2_kp1\nOld topic question?')

                outcome = await self.run_turn(Host(round_one), pipeline, context)
                receipt = outcome.final_text
                self.assertIn('已切换课程' if language == 'zh' else 'Course switched', receipt)
                self.assertEqual(self.stream.shown(), receipt)
                self.assertEqual(len(self.host.calls), 1)
                self.assertEqual(context.metadata['source_index'], {})
                self.assertEqual(pipeline.settle_calls, 0, 'a closed topic has no finish to settle')

    async def test_policy_blocks_a_tool_without_breaking_the_turn(self):
        pipeline = self.mastery_pipeline()
        context = make_context('en', mastery=True)
        context.metadata['mastery_policy'] = NS(allows_tool=lambda name: name == 'mastery_status',
                                                refusal=lambda name: f'{name} is not part of this step')

        async def round_one(kw):
            entry = turns._contexts[kw['interaction']['context_ref']]
            result = await turns._invoke(entry, 'mastery_quiz', {}, 'quiz-blocked')
            self.assertFalse(result['terminate'])
            self.assertEqual(result['content'], 'mastery_quiz is not part of this step')
            await say(kw, 's1', 'Let us check your status first.')
            return task('t1', 'Let us check your status first.')

        outcome = await self.run_turn(Host(round_one), pipeline, context)
        self.assertEqual(pipeline.dispatched, [])
        self.assertEqual(context.extension('mastery')['refused_calls'], [('mastery_quiz', {})])
        self.assertEqual(self.stream.shown(), 'Let us check your status first.')
        self.assertTrue(outcome.completed)


# ---------------------------------------------------------------------------
# A turn fails on the learning side: the conversation must keep going
# ---------------------------------------------------------------------------


class FakeTaskService:
    """The Host's execution-task API as ExecutionClient.request sees it."""

    def __init__(self, tasks=(), *, busy=0, pages=None):
        self.tasks = {t['id']: dict(t) for t in tasks}
        self.calls = []
        self.busy = busy
        self.pages = pages

    async def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == 'GET' and path.startswith('?'):
            return {'tasks': [dict(t) for t in self.tasks.values()]}
        if method == 'POST' and path == '':
            occupied = [t for t in self.tasks.values() if t.get('conversation_id') == body.get('conversation_id')
                        and t.get('surface') == body.get('surface') and t['status'] in execution.OCCUPYING]
            if occupied and self.busy:
                self.busy -= 1
                raise _HarnessError('execution_conversation_busy', 'execution_conversation_busy', 409)
            new = {'id': 'task-new', 'status': 'running', 'run_id': 'run-new', 'task_key': body['task_key'],
                   'conversation_id': body.get('conversation_id'), 'surface': body.get('surface')}
            self.tasks['task-new'] = new
            return {'task': dict(new)}
        if method == 'POST' and path.endswith('/cancel'):
            task_id = path.split('/')[1]
            stop = (body or {}).get('interaction') or {}
            self.tasks[task_id]['status'] = 'failed' if stop.get('stop_reason') == 'turn_failed' else 'cancelled'
            return {'task': dict(self.tasks[task_id])}
        if method == 'POST' and path.endswith('/resume'):
            task_id = path.split('/')[1]
            self.tasks[task_id].update(status='running', run_id='run-2')
            return {'task': dict(self.tasks[task_id])}
        if method == 'GET':
            task_id = path.split('?')[0].strip('/')
            if self.pages:
                return self.pages(self, task_id)
            current = self.tasks[task_id]
            if current['status'] == 'running':
                current['status'] = 'completed'
            return {'task': dict(current), 'events': [], 'next_seq': 0}
        raise AssertionError((method, path))


def client_for(service):
    client = execution.ExecutionClient()
    client.request = service.request
    return client


EXECUTE = dict(text='Summarise chapter 3', workspace_id='ws-1', source='chat', task_key='turn-2-key',
               owner='learner', conversation_id='session-1', surface='chat', llm_selection={})


class BridgeFailureJourneys(JourneyCase):
    async def test_a_callback_failure_ends_the_host_task_as_resumable(self):
        # A file card could not be attached, or an answer could not be posted.
        service = FakeTaskService(pages=lambda svc, task_id: {
            'task': dict(svc.tasks[task_id]), 'events': [{'seq': 1, 'type': 'tool/call'}], 'next_seq': 1})

        async def on_event(_event):
            raise RuntimeError('USER_INPUT_UNAVAILABLE: card could not be shown')

        with self.assertRaises(RuntimeError):
            await client_for(service).execute(**EXECUTE, on_event=on_event)
        stop = [c for c in service.calls if c[1] == '/task-new/cancel']
        self.assertEqual(len(stop), 1, 'the Host task must not keep the conversation busy')
        self.assertEqual(stop[0][2]['interaction'], {'stop_reason': 'turn_failed', 'run_id': 'run-new'})
        self.assertEqual(service.tasks['task-new']['status'], 'failed')

    async def test_a_learner_stop_during_the_failure_stop_ends_the_task_cancelled(self):
        # The turn failed here, the failure stop is slow, and the learner
        # presses Stop meanwhile. Their Stop must reach the Host, so a later
        # "继续" cannot resume a task they stopped.
        failure_stop_sent = asyncio.Event()

        class SlowStopService(FakeTaskService):
            async def request(self, method, path, body=None):
                if method == 'POST' and path == '/cancel-admission':
                    self.calls.append((method, path, body))
                    for item in self.tasks.values():
                        if item.get('task_key') == body['task_key'] and (
                                body.get('run_id') in (None, item.get('run_id'))):
                            item['status'] = 'cancelled'
                    return {'cancelled': True}
                if method == 'POST' and path.endswith('/cancel'):
                    failure_stop_sent.set()
                    await asyncio.sleep(1)  # the Host settles the failure stop slowly
                    current = self.tasks[path.split('/')[1]]
                    if current['status'] == 'cancelled':  # the learner's Stop wins on the Host
                        self.calls.append((method, path, body))
                        return {'task': dict(current)}
                return await super().request(method, path, body)

        service = SlowStopService(pages=lambda svc, task_id: {
            'task': dict(svc.tasks[task_id]), 'events': [{'seq': 1, 'type': 'tool/call'}], 'next_seq': 1})

        async def on_event(_event):
            raise RuntimeError('USER_INPUT_UNAVAILABLE: card could not be shown')

        turn = asyncio.create_task(client_for(service).execute(**EXECUTE, on_event=on_event))
        await asyncio.wait_for(failure_stop_sent.wait(), 5)
        turn.cancel()  # the learner presses Stop
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(turn, 5)
        stops = [c for c in service.calls if c[1] == '/cancel-admission']
        self.assertEqual(len(stops), 1, "the learner's Stop is sent")
        self.assertEqual(stops[0][2]['task_key'], EXECUTE['task_key'])
        self.assertEqual(stops[0][2]['run_id'], 'run-new')
        await asyncio.gather(*list(execution._pending_stops), return_exceptions=True)
        self.assertEqual(service.tasks['task-new']['status'], 'cancelled')

    async def test_an_unreachable_host_keeps_its_task_for_a_reattach(self):
        def pages(svc, task_id):
            raise _HarnessError('execution_connection_interrupted', 'Task progress is saved.', 503)

        service = FakeTaskService(pages=pages)
        with self.assertRaises(_HarnessError):
            await client_for(service).execute(**EXECUTE)
        self.assertFalse([c for c in service.calls if c[1].endswith('/cancel')])
        self.assertEqual(service.tasks['task-new']['status'], 'running')

    async def test_next_message_stops_the_task_an_earlier_failed_turn_left_running(self):
        stale = {'id': 'task-old', 'status': 'running', 'run_id': 'r1', 'owner': 'learner',
                 'conversation_id': 'session-1', 'surface': 'chat', 'native_workspace_id': 'ws-1'}
        other = {**stale, 'id': 'task-other-chat', 'conversation_id': 'session-2'}
        service = FakeTaskService([stale, other], busy=1)
        done = await client_for(service).execute(**EXECUTE)
        self.assertEqual(done['status'], 'completed')
        self.assertEqual(service.tasks['task-old']['status'], 'cancelled')
        self.assertEqual(service.tasks['task-other-chat']['status'], 'running', 'other chats are untouched')

    async def test_a_conversation_that_stays_busy_ends_calmly_and_bounded(self):
        stale = {'id': 'task-old', 'status': 'cancelling', 'run_id': 'r1', 'owner': 'learner',
                 'conversation_id': 'session-1', 'surface': 'chat', 'native_workspace_id': 'ws-1'}
        service = FakeTaskService([stale], busy=10 ** 6)
        with patch.dict('os.environ', {execution.BUSY_SECONDS_ENV: '0.3'}):
            with self.assertRaises(_HarnessError) as caught:
                await asyncio.wait_for(client_for(service).execute(**EXECUTE), 5)
        self.assertEqual(caught.exception.code, 'execution_conversation_busy')
        self.assertNotIn('execution_conversation_busy', str(caught.exception))

    async def test_a_subtask_never_stops_its_parent(self):
        parent = {'id': 'task-parent', 'status': 'running', 'run_id': 'r1', 'owner': 'learner',
                  'conversation_id': 'session-1', 'surface': 'chat', 'native_workspace_id': 'ws-1'}
        service = FakeTaskService([parent], busy=1)
        with self.assertRaises(_HarnessError):
            await client_for(service).execute(**EXECUTE, parent_task_id='task-parent')
        self.assertEqual(service.tasks['task-parent']['status'], 'running')

    async def test_continue_resumes_a_failed_task_in_its_own_session(self):
        failed = {'id': 'task-old', 'status': 'failed', 'run_id': 'r1', 'task_key': 'turn-1-key', 'owner': 'learner',
                  'conversation_id': 'session-1', 'surface': 'chat', 'source': 'chat', 'native_workspace_id': 'ws-1'}
        service = FakeTaskService([failed])
        for phrase in ('继续', 'Continue', '続ける', '続けてください。', '再開'):
            with self.subTest(phrase=phrase):
                service.tasks['task-old'].update(status='failed')
                service.calls.clear()
                done = await client_for(service).execute(**{**EXECUTE, 'text': phrase},
                                                         interaction={'surface': 'chat'})
                self.assertEqual(done['id'], 'task-old')
                self.assertIn(('POST', '/task-old/resume'), [c[:2] for c in service.calls])
                self.assertNotIn(('POST', ''), [c[:2] for c in service.calls], 'no new task is started')

    async def test_an_ordinary_question_mentioning_continue_starts_a_new_task(self):
        for text in ('Continue with chapter 4 please', '继续讲第四章', '続けて第4章を説明して'):
            self.assertFalse(execution._resume_command(text), text)

    async def test_turn_ends_calmly_with_its_task_id_when_the_bridge_fails(self):
        async def round_one(kw):
            kw['on_task']({'id': 'task-7', 'status': 'running', 'session_id': 'host-session'})
            await say(kw, 's1', 'Reading the notes')
            raise RuntimeError('USER_INPUT_UNAVAILABLE: Reopen this conversation to answer the pending question.')

        outcome = await self.run_turn(Host(round_one))
        self.assertFalse(outcome.completed)
        [error] = self.stream.of('error')
        self.assertEqual(error[2]['task_id'], 'task-7', 'Continue and the in-turn retry resume this task')
        self.assertEqual(error[2]['error_code'], 'user_input_unavailable')
        self.assertTrue(error[2]['retryable'])
        self.assertTrue(error[2]['turn_terminal'])
        self.assertNotIn('Reopen this conversation', error[1])
        self.assertEqual(self.stream.shown(), 'Reading the notes', 'the partial answer is kept')

    async def test_a_failed_follow_up_round_keeps_the_completed_answer(self):
        answer = 'Km is the substrate concentration at half of Vmax.'

        async def round_one(kw):
            await say(kw, 's1', answer)
            return task('t1', answer)

        async def round_two(kw):
            kw['on_task']({'id': 't2', 'status': 'running'})
            raise _HarnessError('execution_task_missing', 'gone', 404)

        pipeline = Pipeline(finish=['Add a worked example.'])
        outcome = await self.run_turn(Host(round_one, round_two), pipeline)
        self.assertTrue(outcome.completed)
        self.assertEqual(self.stream.of('error'), [])
        self.assertIn(answer, self.stream.shown())

    async def test_a_replaced_run_is_not_turned_into_a_resumable_failure(self):
        async def round_one(kw):
            kw['on_task']({'id': 'task-7', 'status': 'running'})
            raise _HarnessError('execution_run_changed', 'This task has restarted.', 409)

        with self.assertRaises(_HarnessError):
            await self.run_turn(Host(round_one))
        turns._contexts.clear()


# ---------------------------------------------------------------------------
# Answers that claim a lookup nobody made (ADR-0024)
# ---------------------------------------------------------------------------


class EvidenceJourneys(JourneyCase):
    CLAIM = '我查过了，以上内容已核实，答案是 B。'

    def round(self, task_id, text, *tools, error=False):
        async def script(kw):
            for index, name in enumerate(tools):
                await tool(kw, name, f'{task_id}-c{index}', index + 1, error=error)
            await say(kw, task_id + '-s', text)
            return task(task_id, text)
        return script

    async def test_a_false_claim_is_withdrawn_and_really_looked_up(self):
        host = Host(self.round('t1', self.CLAIM), self.round('t2', self.CLAIM, 'web_search'))
        outcome = await self.run_turn(host, context=make_context('zh'))
        self.assertEqual(self.host.calls[1]['text'], turns.evidence_guard.correction_prompt('any', 'zh'))
        self.assertEqual(outcome.final_text, self.CLAIM)
        self.assertEqual(self.stream.shown(), self.CLAIM, 'the unchecked first answer is retracted')

    async def test_a_repeated_false_claim_is_labelled_by_the_server(self):
        host = Host(self.round('t1', self.CLAIM), self.round('t2', self.CLAIM))
        outcome = await self.run_turn(host, context=make_context('zh'))
        labelled = self.CLAIM + '\n\n' + turns.evidence_guard.unverified_note('any', 'zh')
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.final_text, labelled)
        self.assertEqual(self.stream.shown(), labelled)
        self.assertEqual(len(self.host.calls), 2, 'never a third model round')

    async def test_a_failed_tool_is_not_a_lookup(self):
        host = Host(self.round('t1', self.CLAIM, 'web_search', error=True),
                    self.round('t2', '这次没有查到结果，下面的内容未经查证。'))
        await self.run_turn(host, context=make_context('zh'))
        self.assertEqual(self.stream.shown(), '这次没有查到结果，下面的内容未经查证。')

    async def test_a_search_that_failed_is_named_under_an_answer_that_hides_it(self):
        answer = '第四版通常标注为2016年出版。'
        host = Host(self.round('t1', answer, 'web_search', error=True))
        outcome = await self.run_turn(host, context=make_context('zh', message='第四版是哪一年出版的？'))
        self.assertEqual(outcome.final_text, answer + '\n\n（未经查证：本轮联网查询没有成功，以上内容来自模型自身的知识，'
                         '可能不是最新的，请核对后再使用。）')
        self.assertEqual(self.stream.shown(), outcome.final_text)
        self.assertEqual(len(self.host.calls), 1, 'the answer stays, and the model is not asked again')

    async def test_a_checked_answer_is_never_sent_back(self):
        host = Host(self.round('t1', self.CLAIM, 'read'))
        await self.run_turn(host, context=make_context('zh'))
        self.assertEqual(self.stream.shown(), self.CLAIM)
        self.assertEqual(len(self.host.calls), 1)

    async def test_a_true_report_of_a_tool_is_never_withdrawn(self):
        # Reported by the acceptance run: each of these was sent back although the tool had run.
        for name, answer in (('read', '工具返回了：第 1 行是 Km。'),
                             ('write', '我调用了 write 工具，已经把笔记保存到 笔记.md。'),
                             ('todo_write', '已调用工具更新了待办。')):
            with self.subTest(tool=name):
                await self.run_turn(Host(self.round('t1', answer, name)), context=make_context('zh'))
                self.assertEqual(self.stream.shown(), answer)
                self.assertEqual(len(self.host.calls), 1)
                await self.run_turn(Host(self.round('t1', answer), self.round('t2', '还没有做。')), context=make_context('zh'))
                self.assertEqual(self.stream.shown(), '还没有做。', 'the same words without the call are withdrawn')

    async def test_a_requested_lookup_cannot_be_skipped(self):
        host = Host(self.round('t1', 'Version 3.'), self.round('t2', 'Version 4.', 'web_fetch'))
        await self.run_turn(host, context=make_context(message='Search the web for the latest version.'))
        self.assertEqual(self.stream.shown(), 'Version 4.')

    async def test_the_learning_state_is_read_before_it_is_reported(self):
        # Round 13 of the final test: the tools were offered and none was called.
        guess, question = '当前学习状态为空。想从哪里开始？', '查询当前的学习状态'
        host = Host(self.round('t1', guess), self.round('t2', '你上次学到 Km。', 'learning_status'))
        await self.run_turn(host, context=make_context('zh', message=question))
        self.assertEqual(self.host.calls[1]['text'], turns.evidence_guard.correction_prompt('status', 'zh'))
        self.assertEqual(self.stream.shown(), '你上次学到 Km。')

    async def test_a_guess_about_the_learning_state_is_labelled(self):
        guess, question = '当前学习状态为空。', '查询当前的学习状态'
        # An unrelated lookup in the second round does not stand in for the read.
        host = Host(self.round('t1', guess), self.round('t2', guess, 'web_search'))
        outcome = await self.run_turn(host, context=make_context('zh', message=question))
        self.assertEqual(outcome.final_text, guess + '\n\n' + turns.evidence_guard.unverified_note('status', 'zh'))

    async def test_a_failed_second_round_keeps_the_answer_but_labels_it(self):
        async def broken(kw):
            await tool(kw, 'web_search', 'c1', 1)
            return task('t2', status='failed', error={'code': 'PROVIDER_TIMEOUT', 'message': 'upstream timeout'})

        outcome = await self.run_turn(Host(self.round('t1', self.CLAIM), broken), context=make_context('zh'))
        # The search came after this answer was written, so it proves nothing for it.
        labelled = self.CLAIM + '\n\n' + turns.evidence_guard.unverified_note('any', 'zh')
        self.assertEqual(outcome.final_text, labelled)
        self.assertEqual(self.stream.shown(), labelled)

    async def test_a_teaching_tool_counts_only_when_it_succeeded(self):
        for succeeded, expected in ((('read_source',), {'any', 'material', 'tool'}), ((), set())):
            with self.subTest(succeeded=succeeded):
                pipeline = Pipeline()
                dispatch = pipeline._dispatch_tool_calls

                async def reported(**kw):
                    result = await dispatch(**kw)
                    result.succeeded_tools = succeeded
                    return result

                pipeline._dispatch_tool_calls = reported
                entry = {'pipeline': pipeline, 'context': make_context(), 'stream': Stream(), 'calls': {},
                         'evidence': set()}
                await turns._dispatch_surface_tool(entry, 'read_source', {}, 'c1')
                self.assertEqual(entry['evidence'], expected)

    async def test_earlier_reading_supports_a_follow_up(self):
        rows = [{'role': 'assistant', 'events': [{'type': 'tool_result', 'content': 'Km = 5', 'metadata': {
            'tool_name': 'read_document', 'call_state': 'complete'}}]}]

        async def get_messages(_session_id):
            return rows

        store = _module('deeptutor.services.session', get_session_store=lambda: NS(get_messages=get_messages))
        answer = '根据讲义，Km 等于 5。'
        with patch.dict(sys.modules, {'deeptutor.services.session': store}):
            await self.run_turn(Host(self.round('t1', answer)), context=make_context('zh'))
            self.assertEqual(self.stream.shown(), answer)
            rows[0]['events'][0]['metadata']['call_state'] = 'error'
            await self.run_turn(Host(self.round('t1', answer), self.round('t2', answer, 'read')),
                                context=make_context('zh'))
            self.assertEqual(len(self.host.calls), 2)



class LearnerRequirementJourneys(JourneyCase):
    TABLE = '| 抑制 | Km |\n| --- | --- |\n| 竞争性 | 升高 |'
    PROSE = '竞争性抑制使 Km 升高。'
    BAN = '以后不要用表格'

    def asked(self, message='比较两种抑制', **metadata):
        return make_context('zh', message=message, metadata={'_learner_messages': [self.BAN, '什么是 Km？'], **metadata})

    def round(self, task_id, text):
        async def script(kw):
            await say(kw, task_id + '-s', text)
            return task(task_id, text)
        return script

    async def test_an_answer_against_an_earlier_wish_is_rewritten_once(self):
        host = Host(self.round('t1', self.TABLE), self.round('t2', self.PROSE))
        outcome = await self.run_turn(host, context=self.asked())
        self.assertEqual(host.calls[1]['text'], turns.learner_requirements.correction_prompt([self.BAN], 'zh'))
        self.assertEqual(outcome.final_text, self.PROSE)
        self.assertEqual(self.stream.shown(), self.PROSE, 'the answer with the table is retracted')

    async def test_a_second_miss_ends_the_turn_calmly(self):
        host = Host(self.round('t1', self.TABLE), self.round('t2', self.TABLE))
        outcome = await self.run_turn(host, context=self.asked())
        self.assertTrue(outcome.completed)
        self.assertEqual(self.stream.shown(), self.TABLE)
        self.assertEqual(len(host.calls), 2, 'never a third model round')

    async def test_a_failed_rewrite_keeps_an_answer_on_screen(self):
        async def broken(kw):
            return task('t2', status='failed', error={'code': 'PROVIDER_TIMEOUT', 'message': 'upstream timeout'})

        outcome = await self.run_turn(Host(self.round('t1', self.TABLE), broken), context=self.asked())
        self.assertTrue(outcome.completed)
        self.assertEqual(self.stream.shown(), self.TABLE)

    async def test_an_unusable_rewrite_keeps_the_first_answer(self):
        async def failed(kw):
            await say(kw, 't2-s', '竞争')
            return task('t2', status='failed', error={'code': 'PROVIDER_TIMEOUT', 'message': 'upstream timeout'})

        async def not_started(kw):
            raise RuntimeError('HOST_GONE')

        async def lead_in_only(kw):
            await say(kw, 't2-s', '好的，换一种。')
            await tool(kw, 'workspace_present', 'c1', 1)
            await say(kw, 't2-e', '', live=False)
            return task('t2', '好的，换一种。')

        claim = '以上内容已核实。\n\n' + self.TABLE
        labelled = claim + '\n\n' + turns.evidence_guard.unverified_note('any', 'zh')
        for name, second in (('empty', self.round('t2', '')), ('blank', self.round('t2', ' \n ')), ('failed', failed),
                             ('not started', not_started), ('lead-in only', lead_in_only)):
            for first, expected in ((self.TABLE, self.TABLE), (claim, labelled)):
                with self.subTest(second=name, first=first):
                    outcome = await self.run_turn(Host(self.round('t1', first), second), context=self.asked())
                    self.assertEqual((outcome.completed, outcome.final_text), (True, expected))
                    self.assertEqual(self.stream.shown(), expected)

    async def ends_after_a_tool(self, first, text, name='workspace_present', *, closing=True, **metadata):
        async def second(kw):
            await say(kw, 't2-s', text)
            await tool(kw, name, 'c1', 1)
            if closing:
                await say(kw, 't2-e', '', live=False)
            return task('t2', text)

        outcome = await self.run_turn(Host(self.round('t1', first), second), context=self.asked(**metadata))
        self.assertEqual(outcome.final_text, self.stream.shown())
        return outcome.final_text

    async def test_a_rewrite_that_stops_after_its_lead_in_is_no_answer(self):
        first = '竞争性抑制与底物争夺活性中心，非竞争性抑制结合在别处。\n\n' + self.TABLE
        for text in ('我先看看你的讲义。', '好的，先查一下讲义里的说法。', '正在查看你的讲义……', '好的，改成文字版。', '收到。', 'Checking your notes first.',
                     'I need to check the chapter first.', 'Let me look at your notes.'):
            for name in ('workspace_present', 'invoke_surface_tool'):  # a Host tool and a teaching tool
                for closing in (True, False):
                    with self.subTest(text=text, name=name, closing=closing):
                        self.assertEqual(await self.ends_after_a_tool(first, text, name, closing=closing), first)

    async def test_a_short_rewrite_followed_by_a_tool_call_is_kept(self):
        for text in ('酶是生物催化剂，能降低活化能，不改变平衡点。需要的话我再举个例子。', '酶是生物催化剂，降低活化能。我会把它记进你的笔记。', '先转录，再翻译。', '会，Km 升高。',
                     'Enzymes lower the activation energy. Let me know if you want an example.'):
            with self.subTest(text=text):
                self.assertEqual(await self.ends_after_a_tool('酶是生物催化剂，能降低活化能。' * 30, text, _learner_messages=['以后每个回答不超过100字']), text)
        table = '| 抑制 | Km | Vmax |\n| --- | --- | --- |\n' + '| 竞争性抑制剂与底物争夺活性中心 | 升高 | 不变 |\n' * 20
        prose = '竞争性抑制剂与底物争夺活性中心，使 Km 升高而 Vmax 不变；非竞争性抑制剂结合在别处，使 Vmax 降低。'
        self.assertEqual(await self.ends_after_a_tool(table, prose), prose)

    async def test_a_lead_in_is_no_short_answer_either(self):
        for text in ('以下是精简版：', '好的，精简一下。', 'Here is the short version:', '我先压缩一下。'):
            with self.subTest(text=text):
                first = '酶是生物催化剂，能降低活化能。' * 30
                self.assertEqual(await self.ends_after_a_tool(first, text, _learner_messages=['以后每个回答不超过100字']), first)

    async def test_stop_during_the_rewrite_leaves_the_first_answer_on_screen(self):
        async def stopped(kw):
            return task('t2', status='cancelled')

        async def torn_down(kw):
            raise asyncio.CancelledError

        outcome = await self.run_turn(Host(self.round('t1', self.TABLE), stopped), context=self.asked())
        self.assertFalse(outcome.completed)
        self.assertEqual(self.stream.shown(), self.TABLE)
        with self.assertRaises(asyncio.CancelledError):
            await self.run_turn(Host(self.round('t1', self.TABLE), torn_down), context=self.asked())
        self.assertEqual(self.stream.shown(), self.TABLE)

    async def test_the_rewrite_replaces_the_answer_even_when_it_was_never_streamed(self):
        async def silent(kw):
            return task('t2', self.PROSE)

        await self.run_turn(Host(self.round('t1', self.TABLE), silent), context=self.asked())
        self.assertEqual(self.stream.shown(), self.PROSE)

    async def test_a_newer_request_a_condition_or_a_lesson_is_never_rewritten(self):
        for context in (self.asked('把上面的内容总结成表格'), self.asked('再来一张对比表'), self.asked('请列表比较两种抑制'),
                        self.asked('我不是说了要表格吗'), self.asked(mastery_mode=True),
                        make_context('zh', message='比较两种抑制', metadata={'_learner_messages': ['以后不要用表格，除非是对比题']})):
            with self.subTest(message=context.user_message):
                host = Host(self.round('t1', self.TABLE))
                outcome = await self.run_turn(host, context=context)
                self.assertEqual((len(host.calls), outcome.final_text), (1, self.TABLE))

    async def test_an_answer_that_follows_the_wish_or_a_newer_one_costs_nothing(self):
        for message, answer in (('比较两种抑制', self.PROSE), ('用表格比较两种抑制', self.TABLE)):
            with self.subTest(message=message):
                host = Host(self.round('t1', answer))
                await self.run_turn(host, context=self.asked(message))
                self.assertEqual(self.stream.shown(), answer)

    async def test_a_missing_lookup_and_a_missed_wish_share_one_rewrite(self):
        host = Host(self.round('t1', '以上内容已核实。\n\n' + self.TABLE), self.round('t2', self.PROSE))
        await self.run_turn(host, context=self.asked())
        self.assertIn(self.BAN, host.calls[1]['text'])
        self.assertIn(turns.evidence_guard.correction_prompt('any', 'zh'), host.calls[1]['text'])
        self.assertEqual(self.stream.shown(), self.PROSE)

if __name__ == '__main__':
    unittest.main(verbosity=2)
