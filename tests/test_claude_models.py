"""What each Claude model accepts, and how a request to one is written and read (ADR 0082).

Anthropic's documentation of 2026-12-22 is the source of the expected values.
The server here is scripted: no real Claude model took part in these tests.
"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest

from deeptutor.services.llm.anthropic_models import claude_efforts, claude_output, claude_rules
from deeptutor.services.llm.context_window import known_context_window
from deeptutor.services.llm.provider_core import AnthropicProvider, OpenAICompatProvider
from deeptutor.services.model_selection.reasoning import supported_reasoning_efforts
from deeptutor.services.provider_registry import find_by_name, model_overrides_for
from integration.model_failures import failure_details

ALL = ('low', 'medium', 'high', 'xhigh', 'max')
#: model: offered levels, takes a temperature, context window, output limit
MODELS = {
    'claude-opus-5-6': (ALL, False, 1_000_000, 128_000),
    'claude-opus-5-5': (ALL, False, 1_000_000, 128_000),
    'claude-sonnet-5-6': (ALL, False, 1_000_000, 128_000),
    'claude-fable-5-2': (ALL, False, 1_000_000, 128_000),
    'claude-sonnet-5-5': (('none', *ALL), False, 1_000_000, 128_000),
    'claude-opus-5': (('none', *ALL), False, 1_000_000, 128_000),
    'claude-haiku-5-5': (('none', *ALL), False, 1_000_000, 128_000),
    'anthropic/claude-opus-4.8': (('none', *ALL), False, 1_000_000, 128_000),
    'claude-sonnet-4-6': (('none', 'low', 'medium', 'high', 'max'), True, 1_000_000, 128_000),
    'claude-haiku-4-5-20251001': (('none', 'low', 'medium', 'high'), True, 200_000, 64_000),
    'claude-sonnet-4-20250514': (('none', 'low', 'medium', 'high'), True, None, 64_000),
    'claude-opus-4-1-20250805': (('none', 'low', 'medium', 'high'), True, None, 32_000),
    'claude-3-5-sonnet-20241022': ((), True, None, 8_192),
    # Not known yet: it gets the newest rules, not the oldest.
    'claude-opus-6': (ALL, False, 1_000_000, 128_000),
}
SHOWN = {'type': 'adaptive', 'display': 'summarized'}


@pytest.mark.parametrize('model', MODELS)
def test_each_model_is_offered_what_it_accepts(model):
    levels, temperature, window, limit = MODELS[model]
    assert claude_efforts(model) == levels
    assert tuple(supported_reasoning_efforts('anthropic', model)) == levels
    assert claude_rules(model).output_limit == limit
    assert claude_output(model, 'high', 1_000_000)['max_tokens'] == limit
    if window:
        assert known_context_window(model) == window
    # The same holds when a gateway with OpenAI's format serves the model.
    for route in ('anthropic', 'openrouter', 'custom'):
        assert model_overrides_for(model, find_by_name(route)) == ({} if temperature else {'temperature': None})


@pytest.mark.parametrize('model, effort, thinking, level', [
    ('claude-opus-5-6', None, SHOWN, None),
    ('claude-opus-5-6', 'max', SHOWN, 'max'),
    ('claude-opus-5-6', 'none', None, 'low'),  # it cannot stop thinking
    ('claude-opus-5-6', 'adaptive', SHOWN, None),  # chosen in an older version
    ('claude-sonnet-5-5', 'none', {'type': 'between_tools'}, None),
    ('claude-haiku-5-5', 'none', {'type': 'disabled'}, None),
    ('claude-opus-4-8', None, None, None),
    ('claude-opus-4-8', 'xhigh', SHOWN, 'xhigh'),
    ('claude-opus-4-8', 'none', None, None),
    ('claude-sonnet-4-6', 'xhigh', SHOWN, 'high'),
    ('claude-haiku-4-5', 'low', {'type': 'enabled', 'budget_tokens': 1024}, None),
    ('claude-haiku-4-5', 'max', {'type': 'enabled', 'budget_tokens': 32_000}, None),
    ('claude-haiku-4-5', 'none', None, None),
    ('claude-3-5-sonnet-20241022', 'high', None, None),
    ('kimi-k2.5', 'low', {'type': 'enabled', 'budget_tokens': 1024}, None),
    ('kimi-k2.5', 'none', {'type': 'disabled'}, None),  # it thinks unless told not to
    ('kimi-k2.5', None, None, None),
])
def test_the_strength_becomes_the_field_of_that_model(model, effort, thinking, level):
    fields = claude_output(model, effort, 32_000)
    assert fields.get('thinking') == thinking
    assert fields.get('output_config') == ({'effort': level} if level else None)
    if thinking and 'budget_tokens' in thinking:
        assert 1_024 <= thinking['budget_tokens'] < fields['max_tokens']


def test_thinking_does_not_use_up_the_room_of_the_answer():
    assert claude_output('claude-opus-5-6', 'none', 400)['max_tokens'] >= 8_000
    assert claude_output('claude-opus-5-6', 'max', 32_000)['max_tokens'] == 128_000
    assert claude_output('claude-haiku-5-5', 'none', 400)['max_tokens'] == 400


def events(*blocks, stop='end_turn', **message):
    """The events of one answer; a block is (type, start fields, deltas)."""
    head = {'id': 'msg_1', 'type': 'message', 'role': 'assistant', 'model': 'claude-opus-5-6', 'content': [],
            'stop_reason': None, 'stop_sequence': None, 'usage': {'input_tokens': 7, 'output_tokens': 1}}
    yield {'type': 'message_start', 'message': {**head, **message}}
    for index, (kind, fields, deltas) in enumerate(blocks):
        yield {'type': 'content_block_start', 'index': index, 'content_block': {'type': kind, **fields}}
        for delta in deltas:
            yield {'type': 'content_block_delta', 'index': index, 'delta': delta}
        yield {'type': 'content_block_stop', 'index': index}
    yield {'type': 'message_delta', 'delta': {'stop_reason': stop, 'stop_sequence': None}, 'usage': {'output_tokens': 9}}
    yield {'type': 'message_stop'}


def text(value):
    return 'text', {'text': ''}, [{'type': 'text_delta', 'text': value}]


def thought(*pieces):
    return ('thinking', {'thinking': '', 'signature': ''},
            [*({'type': 'thinking_delta', 'thinking': piece} for piece in pieces),
             {'type': 'signature_delta', 'signature': 'sig'}])


def call(arguments):
    return ('tool_use', {'id': 'toolu_1', 'name': 'look_up', 'input': {}},
            [{'type': 'input_json_delta', 'partial_json': arguments}])


class Claude:
    """A scripted Messages API: each request takes the next answer, and the last one stays."""

    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def __enter__(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['content-length'])))
                outer.requests.append({'path': self.path, 'headers': dict(self.headers), **body})
                answer = outer.answers.pop(0) if len(outer.answers) > 1 else outer.answers[0]
                failed = isinstance(answer, tuple)
                data = (json.dumps({'type': 'error', 'error': answer[1]}) if failed else ''.join(
                    f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in answer)).encode()
                self.send_response(answer[0] if failed else 200)
                self.send_header('content-type', 'application/json' if failed else 'text/event-stream')
                self.send_header('content-length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def ask(self, model='claude-opus-5-6', messages=None, **settings):
        heard = {'text': '', 'thoughts': ''}

        async def on_text(value):
            heard['text'] += value

        async def on_thought(value):
            heard['thoughts'] += value

        async def run():
            provider = AnthropicProvider(api_key='test', api_base=f'http://127.0.0.1:{self.server.server_port}/v1')
            return await provider.chat_stream(
                messages or [{'role': 'user', 'content': 'Hi'}], model=model,
                on_content_delta=on_text, on_reasoning_delta=on_thought, **settings)

        return asyncio.run(run()), heard


TOOL = {'type': 'function', 'function': {'name': 'look_up', 'description': 'Look up.',
                                         'parameters': {'type': 'object', 'properties': {}}}}


def test_a_request_has_nothing_that_the_model_refuses():
    with Claude(events(thought('First.', ''), thought('Then.'), text('Hello'))) as claude:
        answer, heard = claude.ask(
            max_tokens=131_072, temperature=0.7, reasoning_effort='high', tools=[TOOL], tool_choice='required',
            stop=['END', ' '], parallel_tool_calls=False, response_format={'type': 'json_object'}, seed=3, top_p=0.5)
    sent = claude.requests[0]
    assert (answer.content, answer.finish_reason, heard) == ('Hello', 'stop', {'text': 'Hello', 'thoughts': 'First.\n\nThen.'})
    assert sent['path'] == '/v1/messages' and sent['max_tokens'] == 128_000
    assert sent['thinking'] == SHOWN and sent['output_config'] == {'effort': 'high'}
    # Forcing a tool is refused, and so is every sampling value.
    assert sent['tool_choice'] == {'type': 'auto', 'disable_parallel_tool_use': True}
    assert sent['stop_sequences'] == ['END']
    assert not {'temperature', 'top_p', 'seed', 'response_format', 'fallbacks'} & set(sent)
    assert [block['signature'] for block in answer.thinking_blocks] == ['sig', 'sig']


def test_an_older_model_keeps_its_temperature_and_a_forced_tool():
    with Claude(events(call('{"q": 1}'), stop='tool_use'), events(text('Ok'))) as claude:
        answer, _ = claude.ask('claude-haiku-4-5', temperature=1.4, tools=[TOOL],
                               tool_choice={'type': 'function', 'function': {'name': 'look_up'}})
        claude.ask('claude-haiku-4-5', tools=[TOOL], tool_choice='none')
    assert answer.finish_reason == 'tool_calls' and answer.tool_calls[0].arguments == {'q': 1}
    assert claude.requests[0]['tool_choice'] == {'type': 'tool', 'name': 'look_up'}
    assert claude.requests[0]['temperature'] == 1.0  # Claude's scale ends there
    assert claude.requests[1]['tool_choice'] == {'type': 'none'}


def test_the_conversation_is_written_the_way_claude_takes_it():
    picture = {'type': 'image_url', 'image_url': {'url': 'data:image/jpg;base64,AAAA'}}
    drawing = {'type': 'image_url', 'image_url': {'url': 'data:image/svg+xml;base64,AAAA'}}
    asked = [{'id': 'functions.look_up:0', 'type': 'function', 'function': {'name': 'look_up', 'arguments': '{}'}}]
    with Claude(events(text('Ok'))) as claude:
        claude.ask(messages=[
            {'role': 'system', 'content': 'Rules.'},
            {'role': 'system', 'content': 'The learner.'},
            {'role': 'assistant', 'content': 'Earlier.'},
            {'role': 'user', 'content': 'Look.'},
            {'role': 'assistant', 'content': '\n\n', 'tool_calls': asked},
            {'role': 'tool', 'tool_call_id': 'functions.look_up:0', 'content': [{'type': 'text', 'text': 'Page'}, picture, drawing]},
            {'role': 'system', 'content': 'Time is short.'},
            {'role': 'assistant', 'content': 'I was sayi'},
        ])
    sent = claude.requests[0]
    assert [block['text'] for block in sent['system']] == ['Rules.', 'The learner.']
    assert [message['role'] for message in sent['messages']] == ['user', 'assistant', 'user', 'assistant', 'user', 'assistant', 'user']
    # A text of blanks before a tool call is refused.
    assert [block['type'] for block in sent['messages'][3]['content']] == ['tool_use']
    result, note = sent['messages'][4]['content']
    # A dot or a colon in the name of a call is refused as well.
    assert sent['messages'][3]['content'][0]['id'] == result['tool_use_id'] == 'functions_look_up_0'
    assert result['content'][1] == {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': 'AAAA'}}
    assert result['content'][2]['type'] == 'text' and 'svg' in result['content'][2]['text']
    assert note['text'] == '<system_note>\nTime is short.\n</system_note>'


def test_a_token_budget_is_left_out_while_a_tool_answers():
    # Such a model wants the thinking that asked for the tool, and the Harness hands none back.
    history = [{'role': 'user', 'content': 'Look.'},
               {'role': 'assistant', 'content': None, 'tool_calls': [
                   {'id': 'c1', 'type': 'function', 'function': {'name': 'look_up', 'arguments': '{}'}}]},
               {'role': 'tool', 'tool_call_id': 'c1', 'content': 'Page'}]
    with Claude(events(text('Ok')), events(text('Ok')), events(text('Ok'))) as claude:
        claude.ask('claude-haiku-4-5', history, reasoning_effort='high', tools=[TOOL])
        claude.ask('claude-haiku-4-5', history[:1], reasoning_effort='high', tools=[TOOL])
        claude.ask('claude-opus-5-6', history, reasoning_effort='high', tools=[TOOL])
    assert [(sent.get('thinking') or {}).get('type') for sent in claude.requests] == [None, 'enabled', 'adaptive']


def test_thinking_from_a_changed_conversation_does_not_end_the_turn():
    refused = (400, {'type': 'invalid_request_error', 'message': 'messages.1.content.0: Invalid `signature` in `thinking` '
                     'block. The block is bound to a different conversation.'})
    history = [{'role': 'user', 'content': 'Hi'},
               {'role': 'assistant', 'content': 'Hello', 'thinking_blocks': [
                   {'type': 'thinking', 'thinking': 'A greeting.', 'signature': 'old'}]},
               {'role': 'user', 'content': 'Go on'}]
    with Claude(refused, events(text('Fine'))) as claude:
        answer, _ = claude.ask(messages=history)
    first, second = (sent['messages'][1]['content'] for sent in claude.requests)
    assert answer.content == 'Fine'
    assert [block['type'] for block in first] == ['thinking', 'text'] and [block['type'] for block in second] == ['text']


MISSING = 'The `content[].thinking` in the thinking mode must be passed back to the API.'
UNSIGNED = 'messages.1.content.0.thinking.signature: Field required'


@pytest.mark.parametrize('model, refusal, first, then', [
    # DeepSeek, Kimi and others behind such an address want every thought back, and sign none.
    ('deepseek-v4-pro', MISSING, ['I look.', None], ['I look.', ' ']),
    # A relay can have Claude behind a name of its own.
    ('house-model', UNSIGNED, ['I look.', None], [None, None]),
])
def test_another_model_behind_such_an_address_gets_its_thoughts_back(model, refusal, first, then):
    def look(name):
        return [{'id': name, 'type': 'function', 'function': {'name': 'look_up', 'arguments': '{}'}}]

    history = [{'role': 'user', 'content': 'Look.'},
               {'role': 'assistant', 'content': None, 'reasoning_content': 'I look.', 'tool_calls': look('c1')},
               {'role': 'tool', 'tool_call_id': 'c1', 'content': 'Page'},
               {'role': 'assistant', 'content': None, 'tool_calls': look('c2')},
               {'role': 'tool', 'tool_call_id': 'c2', 'content': 'Page'}]
    refused = (400, {'type': 'invalid_request_error', 'message': refusal})
    with Claude(refused, list(events(text('Fine')))) as claude:
        answer, _ = claude.ask(model, history, tools=[TOOL])
        again, _ = claude.ask(model, history, tools=[TOOL])
        claude.ask('claude-opus-5-6', history, tools=[TOOL])
    sent = [[next((block['thinking'] for block in message['content'] if block['type'] == 'thinking'), None)
             for message in request['messages'] if message['role'] == 'assistant'] for request in claude.requests]
    assert (answer.content, again.content) == ('Fine', 'Fine')
    # What the service wants is learned once. Claude itself never gets a thought without its signature.
    assert sent == [first, then, then, [None, None]]


def test_a_question_that_is_refused_is_sent_once():
    refused = (400, {'type': 'invalid_request_error', 'message': 'prompt is too long: 1200000 tokens > 1000000 maximum'})
    with Claude(refused) as claude:
        answer, _ = claude.ask(reasoning_effort='high')
    assert len(claude.requests) == 1
    assert failure_details(RuntimeError(answer.content))['code'] == 'model_context_exceeded'


def test_a_tool_call_that_was_cut_off_does_not_run():
    with Claude(events(text('I look.'), call('{"path": "notes"'), stop='max_tokens')) as claude:
        answer, _ = claude.ask(tools=[TOOL])
    assert (answer.finish_reason, answer.tool_calls, answer.content) == ('length', [], 'I look.')


def test_a_declined_question_can_be_reworded():
    with Claude(events(stop='refusal')) as claude:
        answer, _ = claude.ask()
    assert answer.finish_reason == 'error'
    assert failure_details(RuntimeError(answer.content))['code'] == 'model_declined'


def test_only_anthropic_itself_is_asked_for_a_stand_in():
    going_on = events(('fallback', {'from': {'model': 'claude-opus-5-6'}, 'to': {'model': 'claude-opus-5'}}, []),
                      text('Toxins open pores.'), model='claude-opus-5')
    with Claude(going_on, events(text('Ok')), events(text('Ok'))) as claude:
        with patch('deeptutor.services.llm.provider_core.anthropic_provider._API_HOST', '127.0.0.1'):
            answer, heard = claude.ask(reasoning_effort='low')
            claude.ask('claude-haiku-5-5')
        claude.ask()
    first, haiku, elsewhere = claude.requests
    assert first['fallbacks'] == 'default' and first['headers']['anthropic-beta'] == 'server-side-fallback-2026-07-01'
    assert 'fallbacks' not in haiku and 'fallbacks' not in elsewhere
    assert answer.content == 'Toxins open pores.' and 'claude-opus-5 went on' in heard['thoughts']


@pytest.mark.parametrize('status, kind, message, code, again', [
    (401, 'authentication_error', 'invalid x-api-key', 'model_authentication_required', False),
    (404, 'not_found_error', 'model: claude-opus-9', 'model_not_found', False),
    (400, 'invalid_request_error', 'Your credit balance is too low to access the Anthropic API.', 'model_rate_or_quota_limit', False),
    (429, 'rate_limit_error', "This request would exceed your organization's rate limit", 'model_rate_or_quota_limit', True),
    (500, 'api_error', 'Internal server error', None, True),
])
def test_the_status_of_a_refusal_reaches_the_learner(status, kind, message, code, again):
    """Both providers dropped it: a wrong key read like a question to reword."""
    with Claude((status, {'type': kind, 'message': message})) as server:
        answer, _ = server.ask()

        async def ask_openai():
            provider = OpenAICompatProvider(api_key='test', api_base=f'http://127.0.0.1:{server.server.server_port}/v1',
                                            default_model='gpt-6-luna', spec=find_by_name('custom'))
            return await provider.chat_stream([{'role': 'user', 'content': 'Hi'}])

        other = asyncio.run(ask_openai())
    for response in (answer, other):
        details = failure_details(RuntimeError(response.content))
        assert f'HTTP {status}' in response.content
        assert details['retryable'] is again and code in {None, details['code']}
