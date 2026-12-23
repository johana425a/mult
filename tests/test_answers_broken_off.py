"""An answer whose stream just closes is not taken for a whole one, and nothing unseen gets a question refused (ADR 0100)."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]

from integration.model_failures import failure_details  # noqa: E402


def openai_events(text, ended, word='stop'):
    piece = lambda delta, finish=None: {'id': 'c', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'm',  # noqa: E731
                                        'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
    return [piece({'content': text}), *([piece({}, word)] if ended else [])]


def claude_events(text, ended):
    return [
        {'type': 'message_start', 'message': {'id': 'm', 'type': 'message', 'role': 'assistant', 'model': 'm', 'content': [],
                                              'stop_reason': None, 'stop_sequence': None, 'usage': {'input_tokens': 1, 'output_tokens': 1}}},
        {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
        {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': text}},
        *([{'type': 'content_block_stop', 'index': 0},
           {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn', 'stop_sequence': None}, 'usage': {'output_tokens': 2}},
           {'type': 'message_stop'}] if ended else [])]


@pytest.fixture
def answers():
    """A service that sends the events in this list in turn, each time closing the stream in good order."""
    left = type('Answers', (list,), {})()

    class Service(BaseHTTPRequestHandler):
        def do_POST(self):
            left.asked = json.loads(self.rfile.read(int(self.headers['content-length'])))
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.end_headers()
            for event in left.pop(0):
                self.wfile.write(f"event: {event.get('type', 'message')}\ndata: {json.dumps(event)}\n\n".encode())

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    left.url = f'http://127.0.0.1:{server.server_port}'
    yield left
    server.shutdown()
    server.server_close()


def provider_of(kind, url):
    if kind == 'claude':
        from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider
        return AnthropicProvider(api_key='sk-1', api_base=url, default_model='claude-sonnet-5-6')
    from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
    return OpenAICompatProvider(api_key='sk-1', api_base=url + '/v1', default_model='m')


async def ask(provider, seen=None):
    async def on_text(text):
        seen.append(text)
    return await provider.chat_stream_with_retry(messages=[{'role': 'user', 'content': 'Hi'}], retry_delays=(0.01,),
                                                 on_content_delta=None if seen is None else on_text)


@pytest.mark.parametrize('kind,events', [('openai', openai_events), ('claude', claude_events)])
def test_half_an_answer_is_a_failure_or_is_asked_for_again(kind, events, answers):
    async def run():
        provider = provider_of(kind, answers.url)
        answers.append(events('whole', True))
        assert (await ask(provider)).finish_reason == 'stop'

        # The reader has the first half, so the same text must not come twice.
        answers.append(events('half', False))
        seen = []
        broken = await ask(provider, seen)
        assert (seen, broken.finish_reason) == (['half'], 'error')
        assert failure_details(broken.failure)['code'] == 'model_connection_interrupted'

        # Nobody has seen anything yet: ask again.
        answers.append(events('whole', True))
        await ask(provider)
        answers.extend([events('half', False), events('whole', True)])
        again = await ask(provider)
        assert (again.content, again.finish_reason, len(answers)) == ('whole', 'stop', 0)
    asyncio.run(run())


@pytest.mark.parametrize('kind,events', [('openai', openai_events), ('claude', claude_events), ('quiz and report', openai_events)])
def test_a_character_that_nobody_sees_is_not_sent(kind, events, answers):
    async def run():
        answers.append(events('whole', True))
        parts = [{'type': 'text', 'text': 'mito\0chondria \\u0000'}]
        messages = [{'role': 'user', 'content': 'cell\0s'}, {'role': 'assistant', 'content': 'ok'}, {'role': 'user', 'content': parts}]
        if kind == 'quiz and report':
            from deeptutor.runtime.agentic.client import LLMClientConfig, _build_openai_client
            client = _build_openai_client(LLMClientConfig(binding='custom', model='m', api_key='sk-1', base_url=answers.url + '/v1',
                                                          api_version=None), disable_ssl_verify=False)
            assert [piece async for piece in await client.chat.completions.create(model='m', messages=messages, stream=True)]
        else:
            await provider_of(kind, answers.url).chat_stream_with_retry(messages=messages, retry_delays=(0.01,))
        sent = json.dumps(answers.asked['messages'])
        assert 'cells' in sent and json.dumps('mitochondria \\u0000') in sent
        assert parts[0]['text'] == 'mito\0chondria \\u0000'
    asyncio.run(run())


@pytest.mark.parametrize('word', ['content_filter', 'sensitive'])
def test_an_answer_that_a_safety_check_stopped_is_a_failure(word, answers):
    async def run():
        answers.append(openai_events('half', True, word))
        stopped = await ask(provider_of('openai', answers.url))
        assert (stopped.finish_reason, len(answers)) == ('error', 0)
        assert failure_details(RuntimeError(stopped.content))['code'] == 'model_declined'
    asyncio.run(run())


def test_a_service_that_seldom_marks_the_end_can_be_used(answers):
    async def run():
        provider = provider_of('openai', answers.url)
        for marks in ([False], [False], [True], [False, False], [False]):
            answers.extend(openai_events('whole', ended) for ended in marks)
            answer = await ask(provider)
            assert (answer.content, answer.finish_reason, len(answers)) == ('whole', 'stop', 0)
    asyncio.run(run())
