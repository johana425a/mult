"""Short tasks (a quiz, a translation, a title) with a model that thinks longer than their answer may get (ADR 0057)."""
import asyncio
import http.server
import json
import threading
from types import SimpleNamespace as NS

import pytest

from deeptutor.runtime.agentic.client import _sanitize_chat_client
from deeptutor.services.llm import room_to_think
from deeptutor.services.llm.factory import complete, stream
from deeptutor.services.llm.patience import while_it_writes
from deeptutor.services.llm.provider_core.base import until_silent
from deeptutor.services.llm.room_to_think import ROOM

THOUGHTS, ANSWER = 5_000, '{"questions": [1]}'


@pytest.fixture(autouse=True)
def nothing_known():
    room_to_think._THINK_LONG.clear()
    yield
    room_to_think._THINK_LONG.clear()


@pytest.fixture
def thinker():
    """A service whose model writes 5,000 tokens of thoughts before each answer."""
    asked, names = [], []

    class Service(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            longest, = lengths = [body[name] for name in ('max_tokens', 'max_completion_tokens') if name in body]
            asked.extend(lengths)
            names.append('max_completion_tokens' if 'max_completion_tokens' in body else 'max_tokens')
            enough = longest > THOUGHTS
            text, end = (ANSWER, 'stop') if enough else ('', 'length')
            if body.get('stream'):
                rows = [{'delta': {'reasoning_content': 'Hm.'}}, {'delta': {'content': text}}, {'delta': {}, 'finish_reason': end}]
                sent = ''.join('data: ' + json.dumps({'id': 'x', 'model': 'm', 'choices': [{'index': 0, **row}]}) + '\n\n' for row in rows) + 'data: [DONE]\n\n'
            else:
                sent = json.dumps({'id': 'x', 'object': 'chat.completion', 'created': 1, 'model': 'm', 'choices': [
                    {'index': 0, 'message': {'role': 'assistant', 'content': text, 'reasoning_content': 'Hm.'}, 'finish_reason': end}]})
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if body.get('stream') else 'application/json')
            self.end_headers()
            self.wfile.write(sent.encode())

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield NS(asked=asked, names=names, way={'model': 'm', 'api_key': 'k', 'binding': 'custom', 'base_url': f'http://127.0.0.1:{server.server_port}/v1'})
    server.shutdown()
    server.server_close()


def test_a_short_task_gets_its_answer_and_the_next_one_at_once(thinker):
    async def tasks():
        return [await complete('Quiz me', max_tokens=longest, max_retries=0, **thinker.way) for longest in (4_000, 300)]

    assert asyncio.run(tasks()) == [ANSWER, ANSWER]
    assert thinker.asked == [4_000, 4_000 + ROOM, 300 + ROOM]


def test_a_streamed_task_gets_its_answer(thinker):
    async def task():
        return ''.join([piece async for piece in stream('Translate', max_tokens=3_000, **thinker.way)])

    assert asyncio.run(task()).endswith('</think>' + ANSWER)
    assert thinker.asked == [3_000, 3_000 + ROOM]


@pytest.mark.parametrize('model, name', [('gpt-6-mini', 'max_completion_tokens'), ('other', 'max_tokens')])
def test_a_request_has_one_length_under_the_name_that_the_model_takes(thinker, model, name):
    for asked in ('max_tokens', 'max_completion_tokens'):
        way = {**thinker.way, 'model': model, asked: 12_000}
        assert asyncio.run(complete('Write a page', max_retries=0, **way)) == ANSWER
    assert thinker.asked == [12_000, 12_000] and thinker.names == [name, name]


def test_the_question_whether_a_service_answers_stays_short(thinker):
    assert asyncio.run(complete('Reply with OK.', max_tokens=64, max_retries=0, **thinker.way)) == ''
    assert thinker.asked == [64]


class Stream:
    """The rows of one answer, as the SDK hands them out."""

    def __init__(self, rows):
        self.rows, self.closed = iter(rows), False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self.rows)
        except StopIteration:
            raise StopAsyncIteration from None

    async def close(self):
        self.closed = True


def client_of(*replies):
    """The client of the agent loops, before a service that sends *replies*."""
    asked, waiting = [], list(replies)

    async def create(**request):
        asked.append(request)
        reply = waiting.pop(0)
        return Stream(reply) if request.get('stream') else reply

    return _sanitize_chat_client(NS(base_url='https://relay.example/v1', chat=NS(completions=NS(create=create)))), asked


def row(finish=None, **delta):
    return NS(choices=[NS(delta=NS(**{'content': None, 'tool_calls': None, 'reasoning_content': None, **delta}), finish_reason=finish)])


def whole(finish, **message):
    return NS(choices=[NS(message=NS(**{'content': None, 'tool_calls': None, 'reasoning_content': None, **message}), finish_reason=finish)])


async def read(client, **request):
    made = await client.chat.completions.create(model='m', messages=[], **request)
    if not request.get('stream'):
        return made.choices[0].message.content
    return [(item.choices[0].delta.content or item.choices[0].delta.reasoning_content, item.choices[0].finish_reason)
            async for item in made if item.choices]


def test_the_loops_of_a_quiz_go_on_with_a_second_stream():
    client, asked = client_of([row(reasoning_content='Hm.'), row('length'), NS(choices=[])],
                              [row(reasoning_content='Yes.'), row(content='Q1'), row('stop')], [row(content='Q2'), row('stop')])
    assert asyncio.run(read(client, stream=True, max_tokens=4_096)) == [('Hm.', None), ('Yes.', None), ('Q1', None), (None, 'stop')]
    assert asyncio.run(read(client, stream=True, max_completion_tokens=4_096)) == [('Q2', None), (None, 'stop')]
    assert [request.get('max_tokens') or request.get('max_completion_tokens') for request in asked] == [4_096, 4_096 + ROOM, 4_096 + ROOM]


def test_an_answer_of_a_loop_that_was_not_streamed():
    client, asked = client_of(whole('length', reasoning_content='Hm.'), whole('stop', content='Q1'))
    assert asyncio.run(read(client, max_tokens=4_096)) == 'Q1' and [item['max_tokens'] for item in asked] == [4_096, 4_096 + ROOM]


@pytest.mark.parametrize('request_, reply', [
    # A reader has seen the text, a tool call began, or the answer is only long.
    ({'stream': True, 'max_tokens': 4_096}, [row(content='A long answer'), row('length')]),
    ({'stream': True, 'max_tokens': 4_096}, [row(tool_calls=[NS(index=0, function=None)]), row('length')]),
    ({'max_tokens': 4_096}, whole('length', content='A long answer')),
    # There was room, or nobody said how much.
    ({'max_tokens': 16_384}, whole('length', reasoning_content='Hm.')),
    ({}, whole('length', reasoning_content='Hm.')),
    ({'max_tokens': 4_096}, whole('stop', reasoning_content='Hm.')),
])
def test_everything_else_is_asked_once(request_, reply):
    client, asked = client_of(reply)
    asyncio.run(read(client, **request_))
    assert len(asked) == 1 and not room_to_think._THINK_LONG


@pytest.mark.parametrize('model, request_, reply', [
    ('m', {'stream': True}, [row(reasoning_content='Hm.'), row(content='Half a ques'), row('length')]),
    ('m', {'stream': True}, [row(content='<think>Hm.'), row(content='</think>Half a ques'), row('length')]),
    ('gpt-6-mini', {'stream': True}, [row(content='Half a ques'), row('length')]),
    ('gpt-6-mini', {}, whole('length', content='Half a ques')),
])
def test_after_half_an_answer_the_next_request_has_room(model, request_, reply):
    """The learner may have seen it, so it is not asked for again; but the repair of a quiz question was cut too."""
    client, asked = client_of(reply, reply)

    async def twice():
        for _ in range(2):
            made = await client.chat.completions.create(model=model, messages=[], max_tokens=3_000, **request_)
            if request_:
                [_ async for _ in made]
    asyncio.run(twice())
    assert [request.get('max_tokens') or request.get('max_completion_tokens') for request in asked] == [3_000, 3_000 + ROOM]


async def _writes(pieces, pause):
    async def rows():
        for piece in range(pieces):
            await asyncio.sleep(pause)
            yield piece
    return [row async for row in until_silent(rows(), lambda _: True)]


def test_a_model_that_writes_is_not_given_up():
    async def ask(pieces, pause, inner=9):
        async with while_it_writes(.2):
            async with while_it_writes(inner):
                return len(await _writes(pieces, pause))

    assert asyncio.run(ask(12, .05)) == 12
    for silent in ((1, 5), (12, .05, .01)):
        with pytest.raises(TimeoutError):
            asyncio.run(ask(*silent))


def test_a_picture_is_described_as_long_as_the_model_writes(monkeypatch, tmp_path):
    from deeptutor.reading import captions
    from deeptutor.services.llm import image_description

    async def describe(*_, **__):
        return f'{len(await _writes(12, .05))} words'

    (tmp_path / 'a.png').write_bytes(b'picture')
    kept = {}
    store = NS(media_items=lambda _id: [{'name': 'a.png'}], media_path=lambda _id, name: tmp_path / name,
               update_media_captions=lambda _id, found: kept.update(found) or len(found))
    monkeypatch.setattr(captions, 'image_description_limits', lambda: (1, .2))
    monkeypatch.setattr(captions, 'complete_image_caption', describe)
    monkeypatch.setattr(image_description, '_ImageDescriptionClient', lambda *_, **__: NS(supports_multimodal_images=lambda: True))
    monkeypatch.setattr('integration.model_image_verification.require_verified_image_config', lambda _config: None)
    assert asyncio.run(captions.caption_material_media('m', store=store, llm_config=NS())) == 1
    assert kept == {'a.png': '12 words'}


def test_a_drawing_is_read_as_long_as_the_model_writes(monkeypatch):
    from deeptutor.agents.vision_solver import vision_solver_agent
    from deeptutor.services.llm import config, patience
    from deeptutor.tools.builtin import GeoGebraAnalysisTool

    async def process(**_):
        await _writes(12, .05)
        return {'has_image': True, 'final_ggb_commands': [{'command': 'A = (0, 0)'}]}

    agent = NS(process=process, format_ggb_block=lambda commands: commands[0]['command'])
    monkeypatch.setattr(vision_solver_agent, 'VisionSolverAgent', lambda **_: agent)
    monkeypatch.setattr(config, 'get_llm_config', lambda: NS(api_key='', base_url=''))
    monkeypatch.setattr(patience, 'LEARNER_WAITS_S', .2)
    reply = asyncio.run(GeoGebraAnalysisTool().execute(question='q', image_base64='AAAA'))
    assert reply.success and reply.content == 'A = (0, 0)'


def test_a_figure_that_nobody_saw_is_reported_with_the_reason(monkeypatch, tmp_path):
    from deeptutor.capabilities.reading.figure_view import ViewFigureTool
    from deeptutor.services.llm import client, config
    from deeptutor.services.rag.pipelines.llamaindex import config as limits

    async def refuse(*_, **__):
        raise RuntimeError('Error code: 429 - rate limit reached')

    async def silence(*_, **__):
        await asyncio.sleep(5)

    (tmp_path / 'a.png').write_bytes(b'picture')
    store = NS(media_items=lambda _id: [{'name': 'a.png', 'locator': 1, 'caption': '图 1 酶的结构'}], media_path=lambda _id, name: tmp_path / name,
               manifest=lambda _id: NS(unit='page', unit_count=3, revision='1', filename='书.pdf'))
    monkeypatch.setattr(ViewFigureTool, '_store', staticmethod(lambda: store))
    monkeypatch.setattr(ViewFigureTool, '_material_id', staticmethod(lambda _kwargs: 'm'))
    monkeypatch.setattr(config, 'get_llm_config', lambda: NS())
    monkeypatch.setattr('integration.model_image_verification.require_verified_image_config', lambda *_: None)
    monkeypatch.setattr(limits, 'image_description_limits', lambda: (1, .1))
    for answer, reason in ((refuse, 'service is busy'), (silence, 'was interrupted')):
        monkeypatch.setattr(client, 'LLMClient', lambda *_, answer=answer, **__: NS(supports_multimodal_images=lambda: True, complete=answer))
        result = asyncio.run(ViewFigureTool().execute(name='a.png'))
        assert not result.success and '图 1 酶的结构' in result.content
        assert reason in result.content.lower(), result.content
