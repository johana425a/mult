"""A model gets its own thoughts back together with the result of its tool (ADR 0093).

Every answer here is scripted. What the loss did to answers of a real model is
written down in the ADR.
"""
import asyncio
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace as NS

import httpx
import pytest

from deeptutor.services.llm.provider_core import AnthropicProvider, OpenAICompatProvider
from deeptutor.services.llm.provider_core import openai_codex_provider as codex
from deeptutor.services.llm.provider_core.azure_openai_provider import AzureOpenAIProvider
from deeptutor.services.llm.provider_core.base import LLMResponse, ToolCallRequest
from deeptutor.services.provider_registry import find_by_name
from integration import kept_thoughts
from integration.kept_thoughts import REFUSALS, KeptThoughts

TOOLS = [{'type': 'function', 'function': {'name': 'calculate', 'description': 'fixture', 'parameters': {'type': 'object'}}}]
QUESTION = {'role': 'user', 'content': 'fixture question'}
THOUGHT = {'type': 'reasoning', 'id': 'rs_1', 'summary': [], 'encrypted_content': 'sealed thought'}
CALL = {'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1', 'name': 'calculate', 'arguments': '{"a": 1}', 'status': 'completed'}


def after(response):
    """The next request in the form of the Host: the call in its own words, then the result."""
    calls = [call.to_openai_tool_call() for call in response.tool_calls]
    return [QUESTION, {'role': 'assistant', 'content': response.content, 'tool_calls': calls},
            *({'role': 'tool', 'tool_call_id': call['id'], 'content': 'a = 1'} for call in calls)]


def reply(call='call_1|fc_1', items=(THOUGHT, CALL), signature=None, **fields):
    return LLMResponse(None, [ToolCallRequest(call, 'calculate', {'a': 1}, extra_content=signature)], 'tool_calls',
        provider_specific_fields={'native_output_items': list(items)}, **fields)


class Model:
    """Answers with the given responses and remembers what it was sent."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    async def __call__(self, messages):
        self.sent.append(messages)
        return self.answers.pop(0)


def ask(thoughts, model, messages, name='model a'):
    return asyncio.run(thoughts.ask(name, messages, model))


def returned(messages):
    """The thoughts in a request."""
    return [item['_provider_response_state'] for item in messages if '_provider_response_state' in item]


class Service:
    """OpenAI's answer to every request: a thought and a call."""

    def __init__(self):
        self.sent = []
        # The library of OpenAI writes a field the service left out as None.
        self.events = [('response.output_item.done', 'item', {**THOUGHT, 'status': None}),
                       ('response.output_item.done', 'item', CALL),
                       ('response.completed', 'response', {'status': 'completed', 'usage': None})]

    async def create(self, **body):
        self.sent.append(body)
        async def stream():
            for kind, name, value in self.events:
                yield NS(type=kind, **{name: NS(**value)})
        return stream()

    def over_http(self, request):
        self.sent.append(json.loads(request.content))
        return httpx.Response(200, text=''.join(
            f"data: {json.dumps({'type': kind, name: value})}\n\n" for kind, name, value in self.events))


class Login:
    @asynccontextmanager
    async def inference_guard(self):
        yield

    async def get_token(self):
        return NS(account_id='fixture', access_token='fixture', generation=1)

    def validate_runtime_profile(self, *_):
        pass


def openai(service, _):
    made = OpenAICompatProvider(api_key='fixture', api_base='https://api.openai.com/v1', default_model='gpt-6-luna', spec=find_by_name('openai'))
    made._client = NS(responses=service)
    return made


def azure(service, _):
    made = AzureOpenAIProvider(api_key='fixture', api_base='https://fixture.openai.azure.com', default_model='gpt-6-luna')
    made._client = NS(responses=service)
    return made


def chatgpt_account(service, monkeypatch):
    client = httpx.AsyncClient
    monkeypatch.setattr(codex.httpx, 'AsyncClient', lambda **_: client(transport=httpx.MockTransport(service.over_http)))
    monkeypatch.setattr(codex, 'get_codex_oauth_service', Login)
    return codex.OpenAICodexProvider('gpt-6-luna')


@pytest.mark.parametrize('route', [openai, azure, chatgpt_account])
def test_openai_gets_its_thought_back_on_every_route(route, monkeypatch):
    service, thoughts = Service(), KeptThoughts()
    provider = route(service, monkeypatch)

    async def send(messages):
        return await provider.chat_stream(messages, TOOLS, 'gpt-6-luna', reasoning_effort='low')

    async def turn():
        first = await thoughts.ask('model a', [QUESTION], send)
        await thoughts.ask('model a', after(first), send)

    asyncio.run(turn())
    assert all('reasoning.encrypted_content' in body['include'] for body in service.sent)
    assert service.sent[1]['input'][1:] == [
        THOUGHT, CALL, {'type': 'function_call_output', 'call_id': 'call_1', 'output': 'a = 1'}]


def test_claude_gets_its_signed_thought_back():
    signed = {'type': 'thinking', 'thinking': 'fixture', 'signature': 'signed'}
    thoughts, claude = KeptThoughts(), Model(reply('toolu_1', (), thinking_blocks=[signed]), LLMResponse('a = 1'))
    ask(thoughts, claude, after(ask(thoughts, claude, [QUESTION])))
    blocks = AnthropicProvider._assistant_blocks(claude.sent[1][1])
    assert blocks[0] == signed and blocks[1]['type'] == 'tool_use'


def test_gemini_gets_the_signature_of_its_call_back():
    signature = {'google': {'thought_signature': 'signed'}}
    chunk = NS(usage=None, choices=[NS(finish_reason='tool_calls', delta=NS(content=None, tool_calls=[
        NS(index=0, id='call_1', extra_content=signature, function=NS(name='calculate', arguments='{"a": 1}'))]))])
    thoughts, gemini = KeptThoughts(), Model(OpenAICompatProvider._parse_chunks([chunk]), LLMResponse('a = 1'))
    ask(thoughts, gemini, after(ask(thoughts, gemini, [QUESTION])))
    [call] = OpenAICompatProvider.project_messages(gemini.sent[1], provider_name='gemini')[1]['tool_calls']
    assert call['extra_content'] == signature


def test_a_thought_belongs_to_one_model_and_one_answer():
    thoughts, model = KeptThoughts(), Model(reply(), *[LLMResponse('fixture')] * 4)
    step = after(ask(thoughts, model, [QUESTION]))
    before = json.dumps(step)
    ask(thoughts, model, step)
    assert returned(model.sent[1]) == [{'responses_output_items': [THOUGHT, CALL]}]
    assert json.dumps(step) == before
    # The Host asks once more after a break in the connection.
    ask(thoughts, model, step)
    assert len(returned(model.sent[2])) == 1
    ask(thoughts, model, step, 'model b')
    ask(thoughts, model, [*step, {'role': 'assistant', 'content': 'fixture'}, QUESTION])
    assert returned(model.sent[3]) == returned(model.sent[4]) == []


@pytest.mark.parametrize('items', [
    (CALL,),
    ({**THOUGHT, 'encrypted_content': None}, CALL),
    (THOUGHT, CALL, {**CALL, 'call_id': 'call_2'}),
], ids=['no thought', 'thought without its content', 'call nobody answers'])
def test_what_openai_would_refuse_is_not_kept(items):
    thoughts, model = KeptThoughts(), Model(reply(items=items), LLMResponse('fixture'))
    ask(thoughts, model, after(ask(thoughts, model, [QUESTION])))
    assert returned(model.sent[1]) == []


def test_a_refused_thought_does_not_end_the_answer():
    refusal = LLMResponse('Error: HTTP 400 invalid_request_error', finish_reason='error')
    thoughts = KeptThoughts()
    for _ in range(REFUSALS):
        model = Model(reply(), refusal, LLMResponse('a = 1'))
        assert ask(thoughts, model, after(ask(thoughts, model, [QUESTION]))).content == 'a = 1'
        assert [len(returned(messages)) for messages in model.sent] == [0, 1, 0]
    # By now it is clear that this connection never takes them.
    model = Model(reply(), LLMResponse('a = 1'))
    ask(thoughts, model, after(ask(thoughts, model, [QUESTION])))
    assert returned(model.sent[1]) == []


@pytest.mark.parametrize('words', ['HTTP 429 rate limit', 'HTTP 503 overloaded'])
def test_another_failure_is_not_asked_again(words):
    failure = LLMResponse(f'Error: {words}', finish_reason='error')
    thoughts, model = KeptThoughts(), Model(reply(), failure)
    assert ask(thoughts, model, after(ask(thoughts, model, [QUESTION]))) is failure


def test_the_oldest_thoughts_make_room(monkeypatch):
    monkeypatch.setattr(kept_thoughts, 'LIMIT', 1_000)
    thoughts, first = KeptThoughts(), reply()
    ask(thoughts, Model(first), [QUESTION])
    for number in range(2, 9):
        call = {**CALL, 'call_id': f'call_{number}'}
        ask(thoughts, Model(reply(f'call_{number}|fc_1', (THOUGHT, call))), [QUESTION])
    model = Model(LLMResponse('fixture'), LLMResponse('fixture'))
    ask(thoughts, model, after(first))
    ask(thoughts, model, after(reply('call_8|fc_1')))
    assert [len(returned(messages)) for messages in model.sent] == [0, 1]
