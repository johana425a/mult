"""A feature that asks for JSON works on OpenAI's own service and on Azure.

Books, the quiz beside a text, translations and drawings ask for JSON with the
Chat Completions setting `response_format`. The Responses protocol calls it
`text.format`, and OpenAI's library refuses the old name before it sends
anything. The fake client checks every request against the real signature.
"""
import asyncio
import inspect
from types import SimpleNamespace

from openai.resources.responses import AsyncResponses
import pytest

from deeptutor.services.llm import capabilities
from deeptutor.services.llm.openai_models import openai_output_limit
from deeptutor.services.llm.provider_core.azure_openai_provider import AzureOpenAIProvider
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.provider_registry import find_by_name

SIGNATURE = inspect.signature(AsyncResponses.create)
ASK = [{'role': 'system', 'content': 'Return JSON with the key title.'}, {'role': 'user', 'content': 'A book on glycolysis'}]
SCHEMA = {'type': 'object', 'properties': {'title': {'type': 'string'}}}


class Refused(Exception):
    status_code = 400


class Responses:
    """Takes what OpenAI's library takes; `refuse` names formats the service rejects."""

    def __init__(self, refuse=()):
        self.sent, self.refuse = [], refuse

    async def create(self, **body):
        SIGNATURE.bind(None, **body)
        self.sent.append(body)
        kind = ((body.get('text') or {}).get('format') or {}).get('type')
        if kind in self.refuse:
            raise Refused(f"'{kind}' is not supported by this model")
        answer = '{"title": "Glycolysis"}'
        if body['stream']:
            async def events():
                yield SimpleNamespace(type='response.output_text.delta', delta=answer)
                yield SimpleNamespace(type='response.completed', response=SimpleNamespace(status='completed', output=[], usage=None))
            return events()
        text = SimpleNamespace(type='output_text', text=answer, annotations=[])
        return SimpleNamespace(status='completed', usage=None, output=[SimpleNamespace(type='message', content=[text])])


def provider(name, responses):
    if name == 'azure':
        made = AzureOpenAIProvider(api_key='fixture', api_base='https://fixture.openai.azure.com', default_model='gpt-6-luna')
    else:
        made = OpenAICompatProvider(api_key='fixture', api_base='https://api.openai.com/v1', default_model='gpt-6-luna',
            spec=find_by_name('openai'))
    made._client = SimpleNamespace(responses=responses)
    return made


def ask(made, stream=True, **settings):
    call = made.chat_stream if stream else made.chat
    return asyncio.run(call(ASK, model='gpt-6-luna', reasoning_effort='low', **settings))


@pytest.mark.parametrize('stream', [True, False])
@pytest.mark.parametrize('name', ['openai', 'azure'])
def test_a_json_answer_is_asked_for_in_the_words_of_the_protocol(name, stream):
    responses = Responses()
    reply = ask(provider(name, responses), stream, response_format={'type': 'json_object'})
    assert reply.content == '{"title": "Glycolysis"}'
    [request] = responses.sent
    assert request['text']['format'] == {'type': 'json_object'}
    # The service looks for the word JSON in the input, not in the instructions.
    assert request['instructions'] == ASK[0]['content']
    assert 'JSON' in request['input'][0]['content'][0]['text']
    assert request['input'][-1]['role'] == 'user'


def test_a_schema_goes_along():
    responses = Responses()
    ask(provider('openai', responses), response_format={'type': 'json_schema', 'json_schema': {'name': 'book', 'schema': SCHEMA, 'strict': True}})
    [request] = responses.sent
    assert request['text']['format'] == {'type': 'json_schema', 'name': 'book', 'schema': SCHEMA, 'strict': True}
    assert len(request['input']) == 1


def test_a_setting_the_protocol_does_not_have_is_left_out():
    responses = Responses()
    reply = ask(provider('openai', responses), stop=['\n\n'], parallel_tool_calls=False, max_completion_tokens=900)
    assert reply.content == '{"title": "Glycolysis"}'
    [request] = responses.sent
    assert 'stop' not in request and request['parallel_tool_calls'] is False
    # OpenAI counts the thinking as output: the 900 are for the answer itself.
    assert request['max_output_tokens'] == openai_output_limit('gpt-6-luna', 'low', 900) > 900


def test_an_ordinary_answer_has_no_format():
    responses = Responses()
    ask(provider('openai', responses))
    assert 'format' not in (responses.sent[0].get('text') or {})
    assert len(responses.sent[0]['input']) == 1


def test_a_service_without_the_format_still_answers(monkeypatch):
    monkeypatch.setattr(capabilities, '_RUNTIME_DISABLED_RESPONSE_FORMAT', set())
    responses = Responses(refuse=('json_object',))
    reply = ask(provider('openai', responses), response_format={'type': 'json_object'})
    assert reply.content == '{"title": "Glycolysis"}'
    assert ['text' in body for body in responses.sent] == [True, False]
