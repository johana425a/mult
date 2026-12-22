"""Half a character never stops a question, an answer or a save (ADR 0078)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, Request, WebSocket  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import httpx  # noqa: E402

from integration.whole_text import (  # noqa: E402
    WholeDeltas, WholeTextMiddleware, load_json, whole_json, whole_text)

HALF, REST = '\ud83d', '\ude00'
SENTENCE = '笑脸😀和𝑥相加。'


def units(text, size=1):
    """The text in pieces of UTF-16 units, as JavaScript cuts it."""
    raw = text.encode('utf-16-le')
    return [raw[at:at + 2 * size].decode('utf-16-le', 'surrogatepass')
            for at in range(0, len(raw), 2 * size)]


class Texts(unittest.TestCase):
    def test_two_halves_become_one_character_and_a_lone_half_is_marked(self):
        for text, expected in (('', ''), ('细胞', '细胞'), ('𝑥😀', '𝑥😀'), (HALF + REST, '😀'),
                               ('a' + HALF, 'a\ufffd'), (REST + 'a', '\ufffda'),
                               (HALF + HALF + REST, '\ufffd😀')):
            self.assertEqual(whole_text(text), expected)

    def test_a_json_document_keeps_everything_but_the_half(self):
        value = {'half': 'a' + HALF, 'pair': '😀', 'reversed': REST + HALF, 'code': '\\ud83d',
                 'path': 'C:\\' + HALF, 'text': '\\frac{1}{2}\n"'}
        raw = json.dumps(value)
        for document in (raw, raw.encode(), raw.replace('ud83d', 'uD83D')):
            repaired = whole_json(document)
            self.assertEqual(len(repaired), len(document))
            decoded = load_json(document)
            json.dumps(decoded, ensure_ascii=False).encode('utf-8')
            self.assertEqual(decoded['half'], 'a\ufffd')
            self.assertEqual(decoded['pair'], '😀')
            self.assertEqual(decoded['reversed'], '\ufffd\ufffd')
            self.assertEqual(decoded['code'].lower(), '\\ud83d')
            self.assertEqual(decoded['path'], 'C:\\\ufffd')
            self.assertEqual(decoded['text'], value['text'])

    def test_a_document_without_a_half_is_the_same_object(self):
        raw = json.dumps({'text': SENTENCE}, ensure_ascii=False)
        self.assertIs(whole_json(raw), raw)


class Documents(unittest.TestCase):
    def test_the_letters_of_a_formula_in_a_pdf_are_whole(self):
        from deeptutor.utils.document_extractor import _pdf_text
        halves = ''.join(units('𝑥'))
        self.assertEqual(len(halves), 2)
        self.assertEqual(_pdf_text([f'--- Page 1 ---\nd{halves} = 1', '\ud835'], 'a.pdf'),
                         '--- Page 1 ---\nd𝑥 = 1\n\n\ufffd')


class Requests(unittest.TestCase):
    """What a page or the Host sends to one of the services."""

    def setUp(self):
        app = FastAPI()
        app.add_middleware(WholeTextMiddleware)

        @app.post('/json')
        async def body(request: Request):
            return {'length': len(await request.body()), 'value': await request.json()}

        @app.post('/raw')
        async def raw(request: Request):
            return {'body': (await request.body()).decode()}

        @app.websocket('/ws')
        async def socket(ws: WebSocket):
            await ws.accept()
            await ws.send_text(json.dumps(json.loads(await ws.receive_text()), ensure_ascii=False))
        self.client = TestClient(app)

    def test_a_request_with_a_half_is_answered(self):
        raw = json.dumps({'name': '表情' + HALF}).encode()
        parts = [raw[:-5], raw[-5:]]  # between the backslash and the end of the escape
        for content in (raw, iter(parts)):
            answer = self.client.post('/json', content=content, headers={'content-type': 'application/json; charset=utf-8'})
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(answer.json(), {'length': len(raw), 'value': {'name': '表情\ufffd'}})

    def test_other_bodies_are_not_touched(self):
        answer = self.client.post('/raw', content=b'print("\\ud83d")', headers={'content-type': 'text/plain'})
        self.assertEqual(answer.json(), {'body': 'print("\\ud83d")'})

    def test_a_socket_message_with_a_half_is_answered(self):
        with self.client.websocket_connect('/ws') as ws:
            ws.send_text(json.dumps({'content': '表情' + HALF + ' 你好'}))
            self.assertEqual(json.loads(ws.receive_text()), {'content': '表情\ufffd 你好'})

    def test_both_services_repair_what_they_receive(self):
        for path in ('portal/app.py', 'upstream/DeepTutor/deeptutor/api/main.py'):
            self.assertIn('app.add_middleware(WholeTextMiddleware)', (ROOT / path).read_text('utf-8'))


def chunk(finish=None, **delta):
    return SimpleNamespace(usage=None, choices=[SimpleNamespace(
        finish_reason=finish, delta=SimpleNamespace(**{'content': None, 'tool_calls': None, **delta}))])


def call(arguments, index=0, **first):
    return SimpleNamespace(index=index, id=first.get('id'), type='function',
                           function=SimpleNamespace(name=first.get('name'), arguments=arguments))


async def stream_of(chunks):
    for item in chunks:
        yield item


async def deltas(chunks):
    return [item.choices[0].delta async for item in WholeDeltas(stream_of(chunks))]


class Streams(unittest.TestCase):
    """A service that cuts a finished answer into pieces of UTF-16 units."""

    def test_every_piece_is_whole_and_nothing_is_lost(self):
        for size in (1, 2, 3, 5):
            got = asyncio.run(deltas([
                *(chunk(reasoning_content=piece) for piece in units(SENTENCE, size)),
                *(chunk(content=piece) for piece in units(SENTENCE, size)), chunk('stop')]))
            for field in ('reasoning_content', 'content'):
                pieces = [getattr(delta, field, None) or '' for delta in got]
                self.assertEqual(''.join(pieces), SENTENCE)
                for piece in pieces:
                    piece.encode('utf-8')

    def test_the_arguments_of_two_calls_are_not_mixed(self):
        first, second = (json.dumps({'code': text}, ensure_ascii=False) for text in ('😀', '𝑥'))
        chunks = [chunk(tool_calls=[call(a, 0), call(b, 1)])
                  for a, b in zip(units(first), units(second), strict=True)]
        got = asyncio.run(deltas(chunks))
        for index, expected in enumerate((first, second)):
            self.assertEqual(''.join(delta.tool_calls[index].function.arguments for delta in got), expected)

    def test_an_answer_that_ends_in_a_half_shows_an_unknown_character(self):
        got = asyncio.run(deltas([chunk(content='好' + HALF), chunk('length')]))
        self.assertEqual([delta.content for delta in got], ['好', '\ufffd'])

    def test_the_stream_can_still_be_closed(self):
        closed = mock.AsyncMock()
        self.assertIs(WholeDeltas(SimpleNamespace(close=closed)).close, closed)


def sse(text, size):
    base = {'id': 'x', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'mock'}
    frames = [{'content': piece} for piece in units(text, size)]
    lines = ['data: ' + json.dumps({**base, 'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]})
             for delta in frames]
    lines.append('data: ' + json.dumps({**base, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]}))
    return '\n\n'.join([*lines, 'data: [DONE]', '']).encode()


class Models(unittest.IsolatedAsyncioTestCase):
    """The two ways in which the app reads a chat-completions stream."""

    def transport(self):
        return httpx.MockTransport(lambda request: httpx.Response(
            200, content=sse(SENTENCE, 1), headers={'content-type': 'text/event-stream'}))

    async def test_the_shared_provider(self):
        from deeptutor.services.llm.provider_core import OpenAICompatProvider
        provider = OpenAICompatProvider(api_key='k', api_base='http://mock/v1', default_model='mock')
        provider._client = provider._client.with_options(http_client=httpx.AsyncClient(transport=self.transport()))
        pieces = []

        async def on_content(text):
            text.encode('utf-8')
            pieces.append(text)
        response = await provider.chat_stream(messages=[{'role': 'user', 'content': 'q'}], on_content_delta=on_content)
        self.assertEqual(response.finish_reason, 'stop')
        self.assertEqual((response.content, ''.join(pieces)), (SENTENCE, SENTENCE))

    async def test_an_agent_that_uses_the_client_itself(self):
        from openai import AsyncOpenAI
        from deeptutor.runtime.agentic.client import _sanitize_chat_client
        client = _sanitize_chat_client(AsyncOpenAI(
            api_key='k', base_url='http://mock/v1', http_client=httpx.AsyncClient(transport=self.transport())))
        stream = await client.chat.completions.create(
            model='mock', messages=[{'role': 'user', 'content': 'q'}], stream=True)
        pieces = [item.choices[0].delta.content or '' async for item in stream]
        self.assertEqual(''.join(pieces), SENTENCE)
        ''.join(pieces).encode('utf-8')

    async def test_a_half_that_a_model_writes_as_an_escape(self):
        from deeptutor.services.llm.provider_core.tool_arguments import load_tool_arguments
        self.assertEqual(load_tool_arguments('{"text": "a\\ud83d", "path": "C:\\\\ud83d"}'),
                         {'text': 'a\ufffd', 'path': 'C:\\ud83d'})


class HostAnswers(unittest.IsolatedAsyncioTestCase):
    async def test_a_preview_that_the_host_cut_can_be_passed_on(self):
        from integration import harness_bridge
        transport = harness_bridge.HarnessTransport(ROOT)
        cut = json.dumps({'preview': 'x' + HALF}).encode()
        for status in (200, 500):
            body = cut if status == 200 else json.dumps({'error': {'code': 'failed', 'message': 'x' + HALF}}).encode()
            client = httpx.AsyncClient(transport=httpx.MockTransport(
                lambda request, status=status, body=body: httpx.Response(status, content=body, headers={'content-type': 'application/json'})))
            with mock.patch.object(harness_bridge, '_internal_http_client', return_value=client), \
                    mock.patch.object(transport, 'token', return_value='t' * 40):
                if status == 200:
                    self.assertEqual(await transport.host('GET', '/x'), {'preview': 'x\ufffd'})
                else:
                    with self.assertRaises(harness_bridge.HarnessError) as failed:
                        await transport.host('GET', '/x')
                    self.assertEqual(failed.exception.message, 'x\ufffd')


if __name__ == '__main__':
    unittest.main()
