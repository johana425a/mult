"""The Host calls a model provider exactly as the backend does (ADR 0100).

Each conversation goes the old way and the new way to the same scripted
provider. What the provider receives and what the agent gets back must agree.
"""
import asyncio
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading

import pytest

from deeptutor.services.llm import request_limits
from deeptutor.services.llm.config import LLMConfig
from integration import model_connection, model_failures
from integration.model_text_protocols import calls_for_host
from integration.unified_model_runtime import UnifiedModelRuntime

ROOT = Path(__file__).resolve().parent.parent
NODE = os.environ.get('DEEPSTEAM_TEST_NODE') or shutil.which('node')
pytestmark = pytest.mark.skipif(not NODE or not (ROOT / 'integration/harness/node_modules/undici').is_dir(),
                                reason='needs Node.js and the packages of the Host')


class Provider(BaseHTTPRequestHandler):
    """Gives the scripted replies in turn and writes down what it was asked."""
    protocol_version = 'HTTP/1.1'

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        server = self.server
        if self.path == '/read-calls':
            if server.reader_broken:
                return self.answer(500, '{}', 'application/json')
            return self.answer(200, json.dumps(calls_for_host(body['text'], body['tools'], body['calls'])), 'application/json')
        server.asked.append({'path': self.path, 'key': self.headers['Authorization'], 'extra': self.headers.get('X-Extra'), 'body': body})
        status, text, *headers = server.replies.pop(0)
        self.answer(status, text, 'text/event-stream' if status == 200 else 'application/json', dict(*headers))

    def answer(self, status, text, kind, headers=None):
        data = text.encode()
        self.send_response(status)
        for name, value in {'Content-Type': kind, 'Content-Length': str(len(data)), **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


@pytest.fixture(scope='module')
def provider():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    server.asked, server.replies, server.reader_broken = [], [], False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = f'http://127.0.0.1:{server.server_port}'
    yield server
    server.shutdown()


@pytest.fixture
def host(provider):
    process = subprocess.Popen([NODE, str(ROOT / 'tests/host_models_runner.mjs'), provider.url + '/read-calls'],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8')

    def ask(plan, body):
        process.stdin.write(json.dumps({'plan': plan, 'body': body}) + '\n')
        process.stdin.flush()
        return json.loads(process.stdout.readline())['text']
    provider.reader_broken = False
    yield ask
    process.stdin.close()
    process.wait(20)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(model_failures.invoke_with_recovery, '__kwdefaults__',
                        {**model_failures.invoke_with_recovery.__kwdefaults__, 'delays': (0, 0)})
    request_limits._REFUSED.clear()


def config(provider, name='openai', model='gpt-6-luna', effort=None, **more):
    # The backend knows OpenAI itself by this name in the address.
    base = provider.url + ('/api.openai.com/v1' if name == 'openai' else '/v1')
    return LLMConfig(**{'model': model, 'api_key': 'sk-1', 'base_url': base, 'effective_url': base, 'provider_name': name,
                        'binding': name, 'reasoning_effort': effort, 'max_output_tokens': 9000, **more})


def frames(text):
    """What the agent reads: joined text and thoughts, calls, the end, the error."""
    result = {'content': '', 'reasoning': '', 'calls': [], 'finish': None, 'usage': None, 'error': None}
    for line in text.split('\n'):
        if not line.startswith('data: ') or line == 'data: [DONE]':
            continue
        value = json.loads(line[6:])
        if 'error' in value:
            result['error'] = {key: value['error'][key] for key in ('code', 'status', 'phase', 'retryable', 'message', 'attempts', 'partial_output')}
            continue
        choice = value['choices'][0]
        result['content'] += choice['delta'].get('content') or ''
        result['reasoning'] += choice['delta'].get('reasoning_content') or ''
        result['calls'] += [(call['id'], call['function']['name'], json.loads(call['function']['arguments']))
                            for call in choice['delta'].get('tool_calls') or []]
        result['finish'] = choice['finish_reason'] or result['finish']
        result['usage'] = value.get('usage') or result['usage']
    return result


def differences(new, old, place=''):
    """Where two requests differ; short enough to read."""
    if isinstance(new, dict) and isinstance(old, dict):
        return [found for key in {**old, **new} for found in differences(new.get(key, '-'), old.get(key, '-'), f'{place}.{key}')]
    if isinstance(new, list) and isinstance(old, list) and len(new) == len(old):
        return [found for index, pair in enumerate(zip(new, old)) for found in differences(*pair, f'{place}[{index}]')]
    if isinstance(new, list) and isinstance(old, list):
        return [(place, f'{len(new)} instead of {len(old)}')]
    return [] if new == old else [(place, new, old)]


class Both:
    """The same conversation over the backend and over the Host."""

    def __init__(self, provider, host, settings):
        self.provider, self.host, self.settings = provider, host, settings
        self.runtime = UnifiedModelRuntime(resolver=lambda _: (settings, {'profile_id': 'p', 'model_id': 'm'}, {
            'provider': 'x', 'model': settings.model, 'provider_label': 'x', 'configuration_revision': '1',
            'capabilities': {'tools': True, 'vision': True, 'json_output': True}}), user_loader=lambda: None)
        self.loop = asyncio.new_event_loop()
        self.plan = model_connection.connection_plan(settings)
        assert self.plan

    def old(self, body, replies):
        async def run():
            execution = self.runtime.freeze(surface='workspace')
            answer = await self.runtime.completion({**deepcopy(body), 'stream': True, 'model': execution['execution_id']},
                                                   'Bearer ' + execution['provider']['api_key'])
            return ''.join([part async for part in answer.body_iterator])
        return self.record(lambda: self.loop.run_until_complete(run()), replies)

    def new(self, body, replies):
        return self.record(lambda: self.host(self.plan, body), replies)

    def record(self, run, replies):
        self.provider.asked, self.provider.replies = [], list(replies)
        text = run()
        assert not self.provider.replies
        return self.provider.asked, frames(text)

    def agree(self, body, replies, *, ids=True):
        asked, got = self.new(body, replies)
        expected_asked, expected = self.old(body, replies)
        if not ids:
            for result in (got, expected):
                result['calls'] = [call[1:] for call in result['calls']]
        assert differences(asked, expected_asked) == []
        assert got == expected
        return asked, got


@pytest.fixture
def both(provider, host):
    made = []

    def make(**settings):
        made.append(Both(provider, host, config(provider, **settings)))
        return made[-1]
    yield make
    for pair in made:
        pair.loop.close()


def sse(*events, done=True):
    return ''.join(f'data: {json.dumps(event, ensure_ascii=False)}\n\n' for event in events) + ('data: [DONE]\n\n' if done else '')


def chunk(delta, finish=None, **more):
    return {'id': 'c', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'm',
            'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}], **more}


USAGE = {'prompt_tokens': 12, 'completion_tokens': 5, 'total_tokens': 17, 'prompt_tokens_details': {'cached_tokens': 4}}
CHAT = (200, sse(chunk({'role': 'assistant', 'content': ''}), chunk({'content': '你好，'}), chunk({'content': '细胞膜。'}),
                 chunk({}, 'stop'), {'id': 'c', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'm', 'choices': [], 'usage': USAGE}))


def response_event(kind, **fields):
    return {'type': kind, 'sequence_number': 0, **fields}


def finished(status='completed', output=(), **more):
    return response_event(f'response.{status}', response={'id': 'r', 'object': 'response', 'created_at': 1, 'model': 'm', 'status': status,
        'output': list(output), 'parallel_tool_calls': True, 'tool_choice': 'auto', 'tools': [],
        'usage': {'input_tokens': 20, 'output_tokens': 9, 'total_tokens': 29, 'input_tokens_details': {'cached_tokens': 8},
                  'output_tokens_details': {'reasoning_tokens': 3}}, **more})


RESPONSES = (200, sse(
    response_event('response.reasoning_summary_text.delta', item_id='rs_1', output_index=0, summary_index=0, delta='想一想'),
    response_event('response.output_text.delta', item_id='m', output_index=1, content_index=0, delta='你好', logprobs=[]),
    finished(), done=False))
THOUGHT = {'type': 'reasoning', 'id': 'rs_1', 'summary': [], 'encrypted_content': 'sealed', 'status': None}
CALL = {'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1', 'name': 'read', 'arguments': '{"path": "a.txt"}', 'status': 'completed'}
RESPONSES_CALL = (200, sse(
    response_event('response.output_item.done', output_index=0, item=THOUGHT),
    response_event('response.output_item.added', output_index=1, item={**CALL, 'arguments': '', 'status': 'in_progress'}),
    response_event('response.function_call_arguments.delta', item_id='fc_1', output_index=1, delta='{"path": '),
    response_event('response.function_call_arguments.delta', item_id='fc_1', output_index=1, delta='"a.txt"}'),
    response_event('response.output_item.done', output_index=1, item=CALL), finished(), done=False))

TOOL = {'type': 'function', 'function': {'name': 'read', 'description': 'Read a file', 'parameters': {
    'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}}
SURFACE = {'type': 'function', 'function': {'name': 'invoke_surface_tool', 'parameters': {
    'type': 'object', 'properties': {'name': {'type': 'string'}, 'arguments': {'type': 'object'}}}}}
PICTURE = {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AAAA'}}
QUESTION = {'messages': [{'role': 'developer', 'content': '规则一'}, {'role': 'user', 'content': '什么是细胞膜？'}],
            'max_completion_tokens': 4096}
CONVERSATIONS = {
    'question': QUESTION,
    'question with tools': {**QUESTION, 'tools': [TOOL], 'tool_choice': 'auto'},
    'no length': {'messages': [{'role': 'user', 'content': 'x'}]},
    'more than the model writes': {**QUESTION, 'max_completion_tokens': 50_000},
    'after a tool': {**QUESTION, 'tools': [TOOL], 'messages': [
        {'role': 'system', 'content': [{'type': 'text', 'text': '规则一'}, {'type': 'text', 'text': '规则二'}]},
        {'role': 'user', 'content': [{'type': 'text', 'text': '看图'}, PICTURE, {'type': 'text', 'text': ''}]},
        {'role': 'assistant', 'content': '', 'tool_calls': [
            {'id': 'call_7|fc_7', 'type': 'function', 'function': {'name': 'read', 'arguments': '{"path": "ä"}'}},
            {'id': 'call_8', 'type': 'function', 'function': {'name': 'read', 'arguments': ''}}]},
        {'role': 'tool', 'tool_call_id': 'call_7|fc_7', 'content': '内容'},
        {'role': 'tool', 'tool_call_id': 'call_8', 'content': ''}]},
    'longer conversation': {**QUESTION, 'tools': [TOOL, SURFACE], 'temperature': 0.2, 'messages': [
        {'role': 'developer', 'content': '规则一'}, {'role': 'developer', 'content': '规则二'},
        {'role': 'user', 'content': '第一问'}, {'role': 'assistant', 'content': '第一答'},
        {'role': 'developer', 'content': '中途的提示'}, {'role': 'user', 'content': [PICTURE]},
        {'role': 'assistant', 'content': None}, {'role': 'user', 'content': '第三问', 'unknown_field': 1}]},
    'wants json': {**QUESTION, 'response_format': {'type': 'json_object'}},
    'wants a schema': {**QUESTION, 'response_format': {'type': 'json_schema', 'json_schema': {'name': 'a', 'schema': {'type': 'object'}}}},
    'must call': {**QUESTION, 'tools': [TOOL], 'tool_choice': 'required'},
}
MODELS = [
    dict(name='openai', model='gpt-6-luna'), dict(name='openai', model='gpt-6-luna', effort='low'),
    dict(name='openai', model='gpt-6.2-sol', effort='high'), dict(name='openai', model='gpt-5.4', effort='none'),
    dict(name='openai', model='gpt-4o', max_output_tokens=None), dict(name='custom', model='gpt-6-luna', effort='medium'),
    dict(name='custom', model='some-local-model'), dict(name='openrouter', model='anthropic/claude-sonnet-5.6', effort='high'),
    dict(name='mistral', model='mistral-large-latest'), dict(name='moonshot', model='kimi-k3', effort='high'),
    dict(name='gemini', model='gemini-3-pro', effort='low'), dict(name='dashscope', model='qwen3-max', effort='high'),
    dict(name='zhipu', model='glm-5.3', effort='high'), dict(name='custom', model='deepseek-v4-pro', effort='high'),
    dict(name='minimax', model='MiniMax-M3'), dict(name='ollama', model='qwen3'), dict(name='groq', model='llama-4'),
    dict(name='siliconflow', model='deepseek-ai/DeepSeek-V4'), dict(name='volcengine', model='doubao-seed-2'),
]


@pytest.mark.parametrize('settings', MODELS, ids=lambda item: '-'.join(str(value) for value in item.values()))
def test_every_provider_receives_the_same_request(both, settings):
    from deeptutor.services.provider_registry import find_by_name
    if not find_by_name(settings['name']):
        pytest.fail(settings['name'] + ' is no provider')
    pair = both(**settings)
    reply = RESPONSES if pair.plan['shape']['protocol'] == 'responses' else CHAT
    for name, body in CONVERSATIONS.items():
        asked, got = pair.agree(body, [reply])
        assert got['content'].startswith('你好'), name


@pytest.mark.parametrize('settings', [
    dict(name='anthropic', model='claude-opus-5-6'), dict(name='azure_openai', model='gpt-4o'),
    dict(name='openai_codex', model='gpt-5.4'), dict(name='github_copilot', model='gpt-5.4'),
    dict(name='deepseek', model='deepseek-v4-pro')], ids=lambda item: item['name'])
def test_connections_that_only_the_backend_knows_stay_there(provider, monkeypatch, settings):
    monkeypatch.setenv(model_connection.SWITCH, '1')
    assert model_connection.host_connection(config(provider, **settings)) is None


def test_the_way_from_before_is_a_choice(provider, monkeypatch):
    monkeypatch.setenv(model_connection.SWITCH, '0')
    runtime = UnifiedModelRuntime(resolver=lambda _: (config(provider), {}, {'provider': 'x', 'model': 'gpt-6-luna', 'provider_label': 'x',
        'capabilities': {'tools': True}}), user_loader=lambda: None)
    assert 'host_connection' not in runtime.freeze(surface='workspace', prefer_harness=True)
    monkeypatch.delenv(model_connection.SWITCH)
    assert runtime.freeze(surface='workspace', prefer_harness=True)['host_connection']['keys'] == ['sk-1']
    # The classroom and every public answer never see a key.
    assert 'host_connection' not in runtime.freeze(surface='workspace')
    assert 'host_connection' not in runtime.freeze(surface='classroom', prefer_harness=True)


def call(index, id=None, name=None, arguments=None):
    return chunk({'tool_calls': [{**({} if index is None else {'index': index}), **({'id': id} if id else {}), 'type': 'function',
                                  'function': {**({'name': name} if name else {}), **({'arguments': arguments} if arguments is not None else {})}}]})


BROKEN_LATEX = '{"path": "矩阵 \\begin{pmatrix} 和 \\frac{1}{2}"}'
ANSWERS = {
    'calls in pieces': [call(0, 'a', 'read', ''), call(0, None, None, '{"path":'), call(1, 'b', 'read', '{"path": "2"}'), call(0, None, None, ' "1"}'), chunk({}, 'tool_calls')],
    'one index for all': [call(0, 'a', 'read', '{"path": "1"}'), call(0, 'b', 'read', '{"path": "2"}'), chunk({}, 'stop')],
    'no index': [call(None, 'a', 'read', '{"path": '), call(None, None, None, '"1"}'), call(None, 'b', 'read', '{"path": "2"}'), chunk({}, 'stop')],
    'a teaching tool by its own name': [call(0, 'a', 'show_quiz', '{"count": 3}'), chunk({}, 'tool_calls')],
    'formula in the arguments': [call(0, 'a', 'read', BROKEN_LATEX), chunk({}, 'tool_calls')],
    'broken arguments': [call(0, 'a', 'read', '{"path": "路径名"1""'), chunk({}, 'tool_calls')],
    'no arguments': [call(0, 'a', 'read'), chunk({}, 'tool_calls')],
    'thoughts': [chunk({'reasoning_content': '想'}), chunk({'reasoning': '一想'}), chunk({'content': '答'}), chunk({}, 'stop')],
    'think tag': [chunk({'content': part}) for part in ('\n<thi', 'nk>先', '想 a < b', '</th', 'ink>\n\n答', '案 <think> 标签')] + [chunk({}, 'stop')],
    'unclosed think tag': [chunk({'content': '<think>只有想法 <b'}), chunk({}, 'length')],
    'text list': [chunk({'content': [{'type': 'text', 'text': '你'}, {'type': 'text', 'text': '好'}]}), chunk({}, 'stop')],
    'cut answer': [chunk({'content': '半句'}, 'length')],
    'code is no call': [chunk({'content': '写法：```\n<tool_call>{"name": "read"}</tool_call>\n``` 完'}), chunk({}, 'stop')],
    'a sign': [chunk({'content': 'a <'}), chunk({'content': 't 而 b < tool'}), chunk({}, 'stop')],
    'empty': [chunk({}, 'stop')],
}
WRITTEN = {
    'json': ['好的。<tool', '_call>{"name": "read", "arguments": {"path": "1"}}</tool_call>'],
    'deepseek': ['<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>read\n```json\n{"path": "1"}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>'],
    'qwen coder': ['先看。', '<function=read>\n<parameter=path>\n1\n</parameter>\n</function>'],
    'glm': ['<tool_call>read\n<arg_key>path</arg_key>\n<arg_value>1</arg_value>\n</tool_call>'],
    'not a call': ['<tool_call>这不是调用'],
}


def test_answers_are_read_the_same(both):
    pair = both(name='custom', model='some-local-model')
    for name, events in ANSWERS.items():
        _, got = pair.agree({**QUESTION, 'tools': [TOOL, SURFACE]}, [(200, sse(*events))])
        assert got['error'] is None, name
    for name, parts in WRITTEN.items():
        _, got = pair.agree({**QUESTION, 'tools': [TOOL]}, [(200, sse(*[chunk({'content': part}) for part in parts], chunk({}, 'stop')))], ids=False)
        assert got['calls'] == ([] if name == 'not a call' else [('read', {'path': '1'})]), name


def test_half_characters_never_leave_the_host(both):
    pair = both(name='custom', model='some-local-model')
    events = 'data: ' + json.dumps(chunk({'content': 'A\ud835'})) + '\n\ndata: ' + json.dumps(chunk({'content': '\udc65B\ud83d'})) + '\n\n'
    _, got = pair.agree(QUESTION, [(200, events + sse(chunk({}, 'stop')))])
    assert got['content'] == 'A𝑥B\ufffd'


def test_calls_over_the_responses_api_and_the_thoughts_that_led_to_them(both):
    pair = both(effort='low')
    body = {**QUESTION, 'tools': [TOOL]}
    _, got = pair.agree(body, [RESPONSES_CALL])
    assert got['calls'] == [('call_1|fc_1', 'read', {'path': 'a.txt'})]
    after = {**body, 'messages': [*body['messages'],
        {'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'call_1|fc_1', 'type': 'function', 'function': {'name': 'read', 'arguments': '{"path":"a.txt"}'}}]},
        {'role': 'tool', 'tool_call_id': 'call_1|fc_1', 'content': '内容'}]}
    asked, _ = pair.agree(after, [RESPONSES])
    assert {'type': 'reasoning', 'id': 'rs_1', 'summary': [], 'encrypted_content': 'sealed'} in asked[0]['body']['input']
    # A refused thought costs one more request and no answer.
    refusal = (400, json.dumps({'error': {'message': 'The encrypted content could not be verified.', 'type': 'invalid_request_error'}}))
    asked, got = pair.agree(after, [refusal, RESPONSES])
    assert len(asked) == 2 and got['content'] == '你好'
    # A new question goes without the thoughts of the last one.
    asked, _ = pair.agree({**after, 'messages': [*after['messages'], {'role': 'user', 'content': '下一问'}]}, [RESPONSES])
    assert not [item for item in asked[0]['body']['input'] if item.get('type') == 'reasoning']


def error(message, **fields):
    return json.dumps({'error': {'message': message, **fields}}, ensure_ascii=False)


FAILURES = {
    'wrong key': ([(401, error('Incorrect API key provided'))], 'model_authentication_required'),
    'empty balance': ([(402, error('Insufficient Balance'))], 'model_rate_or_quota_limit'),
    'used up': ([(429, error('You exceeded your current quota, please check your plan and billing details'))] * 2, 'model_rate_or_quota_limit'),
    'no such model': ([(404, error('The model `x` does not exist'))], 'model_not_found'),
    'no service there': ([(404, error('Invalid URL (POST /chat/completions)'))], 'model_address_wrong'),
    'too long': ([(400, error("This model's maximum context length is 65536 tokens. However, you requested 70000 tokens"))], 'model_context_exceeded'),
    'small window': ([(400, error("This model's maximum context length is 8192 tokens. However, you requested 9000 tokens"))], 'model_window_too_small'),
    'refused': ([(400, error('Invalid value for messages'))], 'model_request_rejected'),
    'overloaded': ([(503, error('Server is overloaded'))] * 3, 'model_overloaded'),
    'bad gateway': ([(502, '<html>Bad gateway</html>')] * 3, 'model_connection_interrupted'),
    'unknown': ([(418, error('teapot'))], 'model_execution_failed'),
    'error in the stream': ([(200, sse(chunk({'content': '半'}), {'error': {'message': 'The server had an error', 'type': 'server_error'}}))], 'model_overloaded'),
}


def test_failures_have_the_same_names(both):
    pair = both(name='custom', model='some-local-model')
    for name, (replies, code) in FAILURES.items():
        _, got = pair.agree(QUESTION, replies)
        assert got['error']['code'] == code, name


def test_the_website_of_a_service_is_not_an_answer(both):
    """An address without /v1: a relay answers with its start page and the status 200, and that page was read as the model's words."""
    pair = both(name='custom', model='some-local-model')
    asked, got = pair.agree(QUESTION, [(200, '<!doctype html><html><div id="root"></div></html>', {'Content-Type': 'text/html; charset=utf-8'})])
    assert got['error']['code'] == 'model_address_wrong' and got['error']['attempts'] == 1 and not got['content']


def test_a_provider_that_asks_for_a_long_wait_is_not_asked_again(both):
    # The backend loses this wish on the way, and asked twice more in vain.
    pair = both(name='custom', model='some-local-model')
    _, got = pair.new(QUESTION, [(503, error('Server is overloaded'), {'Retry-After': '60'})])
    assert got['error']['code'] == 'model_overloaded' and got['error']['attempts'] == 1


def test_what_passes_is_tried_again_and_what_was_shown_is_not(both):
    pair = both(name='custom', model='some-local-model')
    asked, got = pair.agree(QUESTION, [(503, error('Server is overloaded')), (429, error('Rate limit reached')), (429, error('Rate limit reached')), CHAT])
    assert got['content'] == '你好，细胞膜。' and got['error'] is None
    asked, got = pair.agree(QUESTION, [(200, sse(chunk({'content': '半句'}), {'error': {'message': 'overloaded'}}))])
    assert got['content'] == '半句' and got['error']['partial_output'] is True


def test_a_failure_inside_the_responses_stream(both):
    pair = both()
    failed = response_event('response.failed', response={**finished('failed')['response'], 'error': {'code': 'server_error', 'message': 'The server had an error'}})
    _, got = pair.agree(QUESTION, [(200, sse(failed, done=False))] * 2 + [RESPONSES])
    assert got['content'] == '你好'
    _, got = pair.agree(QUESTION, [(200, sse(finished('incomplete', incomplete_details={'reason': 'max_output_tokens'}), done=False))])
    assert got['finish'] == 'length'


def test_a_stream_without_its_end_is_not_a_finished_answer(both):
    pair = both()
    begun = sse(response_event('response.output_text.delta', item_id='m', output_index=0, content_index=0, delta='半句', logprobs=[]), done=False)
    _, got = pair.new(QUESTION, [(200, begun)])
    assert got['content'] == '半句' and got['error']['code'] == 'model_connection_interrupted'


def test_a_refused_setting_is_left_out_and_remembered(both):
    pair = both(name='custom', model='some-local-model')
    temperature = (400, error("Unsupported value: 'temperature' does not support 0.7 with this model."))
    tokens = (400, error("Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."))
    length = (400, error('max_completion_tokens is too large: 4096. This model supports at most 2048 completion tokens'))
    asked, _ = pair.agree(QUESTION, [temperature, tokens, length, CHAT])
    assert asked[-1]['body']['max_completion_tokens'] == 2048 and 'temperature' not in asked[-1]['body']
    asked, _ = pair.agree(QUESTION, [CHAT])
    assert asked[0]['body']['max_completion_tokens'] == 2048


def test_levels_and_tools_a_relay_refuses(both):
    pair = both(name='custom', model='gpt-5.4', effort='max')
    asked, _ = pair.agree(QUESTION, [(400, error("Unsupported value: 'reasoning_effort' does not support 'xhigh'. Supported values are: 'low', 'medium', and 'high'.")), CHAT])
    assert asked[-1]['body']['reasoning_effort'] == 'high'
    asked, _ = pair.agree({**QUESTION, 'tools': [TOOL]}, [(400, error("Function tools with reasoning_effort are not supported in chat")), CHAT])
    assert asked[-1]['body']['reasoning_effort'] == 'none'


@pytest.mark.parametrize('refusal, level', [
    ('"gemma3:4b" does not support thinking', None),
    ("invalid reasoning value: 'max' (must be \"high\", \"medium\", \"low\", or \"none\")", 'high')])
def test_a_thinking_strength_that_ollama_refuses(both, refusal, level):
    pair = both(name='custom', model='some-local-model', effort='max')
    asked, got = pair.agree(QUESTION, [(400, error(refusal)), CHAT])
    assert asked[-1]['body'].get('reasoning_effort') == level and got['content']


def test_a_service_that_does_not_know_the_count_of_tokens(both):
    pair = both(name='custom', model='some-local-model')
    asked, got = pair.agree(QUESTION, [(400, error("Unrecognized request argument supplied: stream_options")), CHAT])
    assert 'stream_options' in asked[0]['body'] and 'stream_options' not in asked[-1]['body'] and got['content']


CALL = {'id': 'call_1', 'type': 'function', 'function': {'name': 'read', 'arguments': '{}'}}
#: The second step came without a thought, as DeepSeek often does it.
TWO_STEPS = [{'role': 'user', 'content': '读一读'}, {'role': 'assistant', 'content': None, 'reasoning_content': '先看第一页', 'tool_calls': [CALL]},
             {'role': 'tool', 'tool_call_id': 'call_1', 'content': '一'}, {'role': 'assistant', 'content': None, 'tool_calls': [{**CALL, 'id': 'call_2'}]},
             {'role': 'tool', 'tool_call_id': 'call_2', 'content': '二'}]


@pytest.mark.parametrize('refusal, thoughts', [
    ('The `reasoning_content` in the thinking mode must be passed back to the API.', ['先看第一页', ' ']),
    ('thinking is enabled but reasoning_content is missing in assistant tool call message at index 3', ['先看第一页', ' ']),
    ("property 'reasoning_content' is unsupported", [None, None])])
def test_a_service_that_wants_every_thought_and_one_that_wants_none(both, refusal, thoughts):
    pair = both(name='custom', model='some-local-model')
    asked, got = pair.agree({**QUESTION, 'messages': TWO_STEPS}, [(400, error(refusal)), CHAT])
    assert [item.get('reasoning_content') for item in asked[-1]['body']['messages'] if item['role'] == 'assistant'] == thoughts and got['content']
    asked, _ = pair.agree({**QUESTION, 'messages': TWO_STEPS}, [CHAT])
    assert [item.get('reasoning_content') for item in asked[0]['body']['messages'] if item['role'] == 'assistant'] == thoughts


def test_two_calls_of_another_model_have_an_id_each(both):
    """OpenAI answers "Duplicate item found with id" otherwise."""
    pair = both()
    body = {**QUESTION, 'messages': [{'role': 'user', 'content': '两页'}, {'role': 'assistant', 'content': None, 'tool_calls': [CALL, {**CALL, 'id': 'call_2'}]},
                                     *({'role': 'tool', 'tool_call_id': name, 'content': '一'} for name in ('call_1', 'call_2'))]}
    asked, _ = pair.agree(body, [RESPONSES])
    ids = [item['id'] for item in asked[0]['body']['input'] if 'id' in item]
    assert len(ids) == len(set(ids)) == 2


@pytest.mark.parametrize('ids, given, expected', [
    (('call_0',), ('call_0', 'call_1'), ['call_1', 'call_2']), (('functions.read:0', 'functions.read:1'), ('functions.read:0',), ['functions.read:2']),
    (('read',), ('read', 'read_2'), ['read_2', 'read_3']), (('call_0',), ('call_7',), ['call_7'])])
def test_a_service_that_counts_its_calls_from_zero_again(both, ids, given, expected):
    pair = both(name='custom', model='some-local-model')
    history = [{'role': 'user', 'content': '1'}, {'role': 'assistant', 'content': None, 'tool_calls': [{**CALL, 'id': name} for name in ids]},
               *({'role': 'tool', 'tool_call_id': name, 'content': '一'} for name in ids)]
    answer = (200, sse(chunk({'tool_calls': [{'index': place, **CALL, 'id': name} for place, name in enumerate(given)]}), chunk({}, 'tool_calls')))
    _, got = pair.agree({**QUESTION, 'messages': history, 'tools': [TOOL]}, [answer])
    assert [call[0] for call in got['calls']] == expected


def test_a_service_without_the_responses_api_gets_chat_completions(both):
    pair = both(effort='low')
    missing = (404, error('Unknown path /v1/responses'))
    for _ in range(2):
        asked, got = pair.agree(QUESTION, [missing, CHAT])
        assert [item['path'] for item in asked] == ['/api.openai.com/v1/responses', '/api.openai.com/v1/chat/completions'] and got['content']
    asked, _ = pair.agree(QUESTION, [CHAT])
    assert asked[0]['path'].endswith('/chat/completions')


def test_a_status_that_a_relay_does_not_know(both):
    pair = both()
    body = {**QUESTION, 'messages': [{'role': 'user', 'content': '1'}, {'role': 'assistant', 'content': '2'}, {'role': 'user', 'content': '3'}]}
    asked, _ = pair.agree(body, [(400, error("Unknown parameter: 'input[1].status'.", code='unknown_parameter', param='input[1].status')), RESPONSES])
    assert 'status' not in asked[1]['body']['input'][1]
    asked, _ = pair.agree(body, [RESPONSES])
    assert 'status' not in asked[0]['body']['input'][1]


def test_keys_take_turns(both):
    pair = both(name='custom', model='some-local-model', api_key=['sk-1', 'sk-2', 'sk-3'], extra_headers={'X-Extra': 'yes'})
    asked, _ = pair.agree(QUESTION, [CHAT])
    asked, _ = pair.agree(QUESTION, [(429, error('Rate limit reached')), CHAT])
    assert [item['key'] for item in asked] == ['Bearer sk-2', 'Bearer sk-3'] and asked[0]['extra'] == 'yes'


def test_a_form_that_a_model_refuses(both):
    pair = both(name='custom', model='some-local-model')
    asked, _ = pair.agree({**QUESTION, 'response_format': {'type': 'json_object'}}, [
        (400, error("'json_object' is not supported by this model")), CHAT])
    assert 'response_format' not in asked[1]['body']


def test_without_the_backend_a_plain_call_still_runs(both, provider):
    pair = both(name='custom', model='some-local-model')
    provider.reader_broken = True
    _, got = pair.new({**QUESTION, 'tools': [TOOL]}, [(200, sse(*ANSWERS['calls in pieces']))])
    assert [item[1:] for item in got['calls']] == [('read', {'path': '1'}), ('read', {'path': '2'})]
