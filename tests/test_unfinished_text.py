"""Half a text never passes for a whole one (ADR 0074)."""
from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))
sys.path.insert(0, str(ROOT))

from fastapi import HTTPException  # noqa: E402

from deeptutor.agents import base_agent  # noqa: E402
from deeptutor.co_writer import edit_agent  # noqa: E402
from deeptutor.services.llm import factory  # noqa: E402
from deeptutor.services.llm.config import LLMConfig  # noqa: E402
from deeptutor.services.llm.exceptions import LLMConfigError  # noqa: E402
from deeptutor.services.llm.provider_core.base import LLMResponse  # noqa: E402
from deeptutor.services.llm.types import StreamOutcome  # noqa: E402

with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
    from deeptutor.api.routers import co_writer  # noqa: E402

DRAFT = '# 细胞膜\n\n细胞膜由磷脂双分子层构成。'
LOCALES = ROOT / 'upstream/DeepTutor/web/locales'


def config(**changes) -> LLMConfig:
    return LLMConfig(model='mock', api_key='key', base_url='http://127.0.0.1:9', **changes)


class CoWriterEdits(unittest.TestCase):
    """The agent and its routes, with a model that ends as the test says."""

    def setUp(self) -> None:
        self.saved: list[dict] = []
        self.asked: list[dict] = []
        self.text, self.reason, self.error, self.breaks = '改好的全文。', 'stop', None, 0

        async def stream(*, outcome, **request):
            self.asked.append(request)
            for part in (self.text[:3], self.text[3:]):
                if part:
                    yield part
            outcome.finish_reason, outcome.error = self.reason, self.error
            if self.breaks:
                self.breaks -= 1
                outcome.error = RuntimeError('peer closed connection')

        self.config = config()
        with (mock.patch.object(base_agent, 'get_agent_params', return_value={'temperature': 0.3, 'max_tokens': 4096}),
              mock.patch.object(base_agent, 'get_llm_config', lambda: self.config)):
            agent = edit_agent.EditAgent(language='zh')

        @contextlib.contextmanager
        def selected(*_args, **_kwargs):
            yield agent

        for target, name, value in (
            (base_agent, 'llm_stream', stream),
            (edit_agent, 'append_history', self.saved.append),
            (edit_agent, 'get_llm_config', lambda: self.config),
            (co_writer, '_selected_edit_agent', selected),
        ):
            patched = mock.patch.object(target, name, value)
            patched.start()
            self.addCleanup(patched.stop)

    def full(self):
        return asyncio.run(co_writer.edit_text(co_writer.EditRequest(text=DRAFT, instruction='改写')))

    def marked(self):
        return asyncio.run(co_writer.auto_mark_text(co_writer.AutoMarkRequest(text=DRAFT)))

    def selection(self):
        return asyncio.run(co_writer.edit_text_react(co_writer.ReactEditRequest(selected_text=DRAFT)))

    def streamed(self) -> list[tuple[str, dict]]:
        async def collect():
            request = co_writer.ReactEditRequest(selected_text=DRAFT)
            return [part async for part in co_writer._stream_react_edit(request, llm_selection=None)]

        events = []
        for part in asyncio.run(collect()):
            name, data = part.strip().split('\n', 1)
            events.append((name.removeprefix('event: '), json.loads(data.removeprefix('data: '))))
        return events

    def assertRefused(self, sentence: str) -> None:
        for edit in (self.full, self.marked, self.selection):
            with self.subTest(edit=edit.__name__), self.assertRaises(HTTPException) as refused:
                edit()
            self.assertEqual((502, sentence), (refused.exception.status_code, refused.exception.detail))
        name, payload = self.streamed()[-1]
        self.assertEqual(('error', {'detail': sentence}), (name, payload))
        self.assertEqual([], self.saved)
        for language in ('en', 'zh'):
            copy = json.loads((LOCALES / language / 'standalone.json').read_text(encoding='utf-8'))
            self.assertIn(sentence, copy)

    def test_a_finished_text_is_returned(self):
        self.assertEqual('改好的全文。', self.full()['edited_text'])
        self.assertEqual('改好的全文。', self.marked()['marked_text'])
        self.assertEqual('改好的全文。', self.selection()['edited_text'])
        self.assertEqual('result', self.streamed()[-1][0])
        self.assertEqual(4, len(self.saved))
        # Somebody is waiting: a busy provider is reported within seconds.
        self.assertEqual({1}, {request['max_retries'] for request in self.asked})

    def test_a_text_that_broke_off_is_asked_for_once_more(self):
        for edit in (self.full, self.marked, self.selection):
            self.breaks = 1
            self.assertIn(self.text, dict(edit()).values())
        self.breaks = 1
        events = self.streamed()
        shown = [(event['type'], event['content']) for name, event in events if name == 'stream' and event['stage'] == 'responding']
        start = max(place for place, (kind, _) in enumerate(shown) if kind == 'stage_start')
        self.assertEqual(self.text, ''.join(text for kind, text in shown[start:] if kind == 'content'))
        self.assertEqual(('result', self.text), (events[-1][0], events[-1][1]['edited_text']))

    def test_thoughts_are_not_shown_while_a_text_is_written(self):
        self.text = '<think>先看语气</think>\n改好的全文。'
        shown = [data.get('content') for name, data in self.streamed() if name == 'stream' and data.get('type') == 'content']
        self.assertEqual('改好的全文。', ''.join(shown))

    def test_a_text_that_stopped_at_the_limit_is_refused(self):
        self.reason = 'length'
        self.assertRefused('The model stopped before the whole text was written. Your draft is unchanged. '
                           'Edit a smaller part at a time.')

    def test_nothing_is_not_a_result(self):
        for self.text in ('', '  \n', '<think>想一想</think>'):
            self.assertRefused('The model returned no text. Your draft is unchanged. Try again, or choose another model.')

    def test_a_broken_connection_and_a_missing_model_say_so(self):
        self.error = RuntimeError('peer closed connection without sending complete message body http://10.0.0.1/v1')
        self.assertRefused('The model connection was interrupted. Check the network or proxy and retry; '
                           'the selected model has not been changed.')
        self.error = LLMConfigError('No active LLM model is configured.')
        with self.assertRaises(HTTPException) as refused:
            self.full()
        self.assertEqual((409, 'Connect or choose a model first.'),
                         (refused.exception.status_code, refused.exception.detail))

    def test_a_long_draft_gets_room_for_its_answer(self):
        def room() -> int:
            asyncio.run(co_writer.edit_text(co_writer.EditRequest(text='细胞膜的结构。' * 1500, instruction='改写')))
            return self.asked[-1].get('max_tokens') or self.asked[-1]['max_completion_tokens']

        self.assertGreater(room(), 8000)
        self.config = config(max_output_tokens=6000)
        self.assertEqual(6000, room())


class BrokenStreams(unittest.TestCase):
    """The real stream over a provider whose connection breaks after some text."""

    def setUp(self) -> None:
        self.replies: list[tuple[str, bool]] = []
        case = self

        class Provider:
            async def chat_stream_with_retry(self, *, on_content_delta, **_):
                text, broken = case.replies.pop(0)
                if text:
                    await on_content_delta(text)
                if broken:
                    return LLMResponse(content='Error calling LLM: connection reset', finish_reason='error')
                return LLMResponse(content=text, finish_reason='stop')

        @contextlib.contextmanager
        def borrowed(_config):
            yield Provider()

        patched = mock.patch.object(factory, 'borrow_runtime_provider', borrowed)
        patched.start()
        self.addCleanup(patched.stop)

    def read(self, outcome=None) -> list[str]:
        async def collect():
            async for part in factory.stream('问', model='mock', api_key='key', base_url='http://127.0.0.1:9',
                                             binding='openai', outcome=outcome):
                seen.append(part)

        self.replies = [('细胞膜由', True)]
        seen: list[str] = []
        try:
            asyncio.run(collect())
        finally:
            self.assertEqual(['细胞膜由'], seen)
        return seen

    def test_a_caller_always_learns_that_the_text_is_not_whole(self):
        with self.assertRaisesRegex(Exception, 'connection reset'):
            self.read()
        outcome = StreamOutcome()
        self.read(outcome)
        self.assertTrue(outcome.unfinished)
        self.assertFalse(outcome.truncated)
        self.assertIn('connection reset', str(outcome.error))

    def test_a_page_of_a_book_is_asked_for_once_more(self):
        from deeptutor.book.blocks import _llm_writer

        def prose() -> str:
            with mock.patch.object(_llm_writer, 'get_llm_config', config):
                return asyncio.run(_llm_writer.llm_prose(
                    user_prompt='写', system_prompt='', max_tokens=100, temperature=0.4, language='zh'))

        self.replies = [('细胞膜由', True), ('细胞膜由磷脂双分子层构成。', False)]
        self.assertEqual('细胞膜由磷脂双分子层构成。', prose())
        self.replies = [('<think>想', True), ('<think>想', True)]
        with self.assertRaisesRegex(Exception, 'connection reset'):
            prose()

    def test_a_figure_that_broke_off_is_looked_at_once_more(self):
        from deeptutor.services.llm import config as llm_config
        from deeptutor.tools.builtin import GeoGebraAnalysisTool

        def drawn(*replies):
            self.replies = [*replies]
            with (mock.patch.object(base_agent, 'get_agent_params', return_value={'temperature': 0.3, 'max_tokens': 4096}),
                  mock.patch.object(base_agent, 'get_llm_config', config), mock.patch.object(llm_config, 'get_llm_config', config)):
                return asyncio.run(GeoGebraAnalysisTool().execute(question='作图', image_base64='AAAA'))

        whole = ('{"commands": [{"command": "A = (0, 0)"}]}', False)
        half = (whole[0][:20], True)
        self.assertIn('A = (0, 0)', drawn(half, whole).content)
        refused = drawn(half, half)
        self.assertFalse(refused.success)
        self.assertIn('connection reset', refused.content)

    def judged(self, *replies) -> list[dict]:
        with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
            from deeptutor.api.routers import quiz_judge

        sent: list[dict] = []

        class Socket:
            async def accept(self):
                pass

            async def close(self, *_, **__):
                pass

            async def receive_json(self):
                return {'question': '什么是 Km？', 'user_answer': '底物浓度', 'language': 'zh'}

            async def send_json(self, frame):
                sent.append(frame)

        async def allowed(_socket):
            return None

        self.replies = list(replies)
        with (mock.patch.object(factory, 'get_llm_config', config),
              mock.patch('deeptutor.api.routers.auth.ws_require_auth', allowed)):
            asyncio.run(quiz_judge.websocket_quiz_judge(Socket()))
        return sent

    def test_a_judgment_is_shown_without_the_thoughts_behind_it(self):
        sent = self.judged(('<think>漏减 1，所以错。</think>\n\n⚠️ 部分正确', False))
        self.assertEqual([{'type': 'started'}, {'type': 'text', 'content': '⚠️ 部分正确'}, {'type': 'done', 'unseen_pictures': 0}], sent)
        self.assertEqual(['started', 'error'], [frame['type'] for frame in self.judged(('<think>还在想', False))])

    def test_half_a_judgment_is_not_a_verdict(self):
        half = ('✅ 正确', True)
        sent = self.judged(half, half)
        self.assertEqual(['started', 'text', 'started', 'text', 'error'], [frame['type'] for frame in sent])
        self.assertTrue(sent[-1]['content'].startswith('The model connection was interrupted.'))

    def test_a_judgment_that_broke_off_starts_over(self):
        for half in ('✅ 正', '<think>还在想'):
            sent = self.judged((half, True), ('✅ 正确', False))
            start = max(place for place, frame in enumerate(sent) if frame['type'] == 'started')
            self.assertEqual([{'type': 'text', 'content': '✅ 正确'}, {'type': 'done', 'unseen_pictures': 0}], sent[start + 1:])


if __name__ == '__main__':
    unittest.main()
