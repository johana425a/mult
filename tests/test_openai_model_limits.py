"""OpenAI's newer models refuse settings that the older ones took (ADR 0057).

The expected levels and refusals are OpenAI's own answers of 2026-12-22.
"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest
from openai import BadRequestError

from deeptutor.runtime.agentic.client import LLMClientConfig, _build_openai_client, _ProviderOpenAIAdapter
from deeptutor.services.llm import request_limits
from deeptutor.services.llm.context_window import known_context_window
from deeptutor.services.llm.openai_models import (
    accepted_openai_effort, effort_with_tools, is_openai_reasoning_model, openai_output_limit, openai_reasoning_body,
    openai_reasoning_efforts)
from deeptutor.services.llm.provider_core import OpenAICompatProvider
from deeptutor.services.llm.provider_core.anthropic_provider import AnthropicProvider
from deeptutor.services.llm.provider_core.azure_openai_provider import AzureOpenAIProvider
from deeptutor.services.llm.provider_core.openai_responses import add_chat_settings
from deeptutor.services.llm.reasoning_params import build_openai_compatible_reasoning_kwargs
from deeptutor.services.model_selection.reasoning import supported_reasoning_efforts
from deeptutor.services.provider_registry import find_by_name, model_overrides_for

NONE_TO_MAX = ('none', 'low', 'medium', 'high', 'xhigh', 'max')
LEVELS = {
    'gpt-5.1': NONE_TO_MAX[:4], 'gpt-5.2': NONE_TO_MAX[:5], 'gpt-5.4': NONE_TO_MAX[:5],
    'gpt-5.4-mini': NONE_TO_MAX[:5], 'gpt-5.4-nano-2026-03-17': NONE_TO_MAX[:5], 'gpt-5.5': NONE_TO_MAX[:5],
    'gpt-5.3-codex': NONE_TO_MAX[:5], 'gpt-5.6-luna': NONE_TO_MAX, 'gpt-5.6-terra': NONE_TO_MAX,
    'gpt-5.6-sol': NONE_TO_MAX, 'gpt-6-luna': NONE_TO_MAX, 'openai/gpt-6-sol': NONE_TO_MAX,
    'gpt-6.1-terra': NONE_TO_MAX, 'gpt-6.1-sol': NONE_TO_MAX[1:], 'gpt-6.2-sol': NONE_TO_MAX[1:],
    'gpt-5.2-pro': ('medium', 'high', 'xhigh'), 'gpt-5.5-pro': ('medium', 'high', 'xhigh'), 'chat-latest': ('medium',),
}
OLD = ('gpt-4o', 'gpt-4.1', 'gpt-4o-mini', 'gpt-3.5-turbo', 'deepseek-chat', 'qwen3-max', 'glm-5.3')


def refusal(message, status=400):
    request = httpx.Request('POST', 'https://relay.example/v1/chat/completions')
    return BadRequestError(message, response=httpx.Response(status, request=request), body={'message': message})


TEMPERATURE = "Unsupported value: 'temperature' does not support 0.7 with this model. Only the default (1) value is supported."
TOOLS = ("On this model, function tools conflict with the default 'reasoning_effort' in Chat Completions. "
         "To disable reasoning in Chat, set 'reasoning_effort' to 'none'.")
TOKENS = "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."


@pytest.mark.parametrize('model', LEVELS)
def test_each_model_is_offered_the_levels_it_accepts(model):
    assert openai_reasoning_efforts(model) == LEVELS[model]
    assert tuple(supported_reasoning_efforts('openai', model)) == LEVELS[model]
    assert is_openai_reasoning_model(model)
    # The registry drops the temperature by name; it must know the same models.
    assert model_overrides_for(model, find_by_name('openai')) == {'temperature': None}
    assert model_overrides_for(model, find_by_name('custom')) == {'temperature': None}


@pytest.mark.parametrize('model', OLD)
def test_other_models_keep_their_temperature(model):
    assert not is_openai_reasoning_model(model) and openai_reasoning_efforts(model) == ()
    assert 'temperature' not in model_overrides_for(model, find_by_name('custom'))


@pytest.mark.parametrize('model,wanted,sent', [
    ('gpt-6-luna', 'none', 'none'), ('gpt-6-luna', 'minimal', 'none'), ('gpt-6.2-sol', 'none', 'low'),
    ('gpt-6.2-sol', 'max', 'max'), ('gpt-5.4', 'max', 'xhigh'), ('gpt-5', 'none', 'minimal'),
    ('chat-latest', 'high', 'medium'), ('gpt-4o', 'high', 'high'), ('gpt-6-luna', 'vendor-level', 'vendor-level')])
def test_a_level_the_model_does_not_know_becomes_the_nearest_one(model, wanted, sent):
    assert accepted_openai_effort(model, wanted) == sent
    assert build_openai_compatible_reasoning_kwargs(spec=find_by_name('openai'), binding='openai', model=model,
                                                    reasoning_effort=wanted) == {'reasoning_effort': sent}


def provider(model='gpt-6-luna', base='https://api.openai.com/v1', name='openai'):
    return OpenAICompatProvider(api_key='sk-test', api_base=base, default_model=model, spec=find_by_name(name),
                                provider_name=name)


def test_gpt_6_goes_to_the_responses_api_without_a_temperature():
    served = provider()
    tools = [{'type': 'function', 'function': {'name': 'now', 'parameters': {'type': 'object', 'properties': {}}}}]
    assert served._should_use_responses_api('gpt-6-luna', None, tools)
    body = served._build_responses_body([{'role': 'user', 'content': 'x'}], tools, None, 400, 0.7, 'none', None)
    assert 'temperature' not in body and body['reasoning'] == {'effort': 'none'} and 'include' not in body
    assert not provider('gpt-4o')._should_use_responses_api('gpt-4o', None, tools)


def test_the_study_agents_reach_the_same_api():
    client = _build_openai_client(LLMClientConfig(binding='openai', model='gpt-6-luna', api_key='sk-test',
        base_url='https://api.openai.com/v1', api_version=None, extra_headers=None), disable_ssl_verify=False)
    assert isinstance(client, _ProviderOpenAIAdapter)


def test_azure_deployments_follow_the_same_rule():
    body = AzureOpenAIProvider(api_key='k', api_base='https://x.openai.azure.com', default_model='gpt-6-luna')._build_body(
        [{'role': 'user', 'content': 'x'}], None, None, 400, 0.7, 'none', None)
    assert 'temperature' not in body and body['reasoning'] == {'effort': 'none'}


CLOCK = [{'type': 'function', 'function': {'name': 'now', 'parameters': {'type': 'object', 'properties': {}}}}]
ASKED = [{'role': 'system', 'content': 'Rules.'}, {'role': 'user', 'content': 'Which inhibitor lowers Km?'}]
LOOKED = [*ASKED, {'role': 'assistant', 'content': None, 'tool_calls': [
    {'id': 'c1', 'type': 'function', 'function': {'name': 'now', 'arguments': '{}'}}]},
    {'role': 'tool', 'tool_call_id': 'c1', 'content': 'noon'}]
CHANGED = [*LOOKED, {'role': 'user', 'content': 'Current runtime context.'}]


@pytest.mark.parametrize('model,effort,messages,tools,choice,sent', [
    # GPT-6 does not think at "low" once it has tools, so the question itself is read at "medium" (ADR 0093).
    ('gpt-6-luna', 'low', ASKED, CLOCK, None, 'medium'), ('gpt-6.2-sol', 'low', ASKED, CLOCK, 'auto', 'medium'),
    ('gpt-6-luna', 'low', [*LOOKED, {'role': 'assistant', 'content': 'At noon.'}, ASKED[1]], CLOCK, None, 'medium'),
    # Behind a tool the learner's level stays, also when the Host reports a changed context there.
    ('gpt-6-luna', 'low', LOOKED, CLOCK, None, 'low'), ('gpt-6-luna', 'low', CHANGED, CLOCK, None, 'low'),
    # Nothing else is touched: no tools, another level, one named tool, another model.
    ('gpt-6-luna', 'low', ASKED, None, None, 'low'), ('gpt-6-luna', 'none', ASKED, CLOCK, None, 'none'),
    ('gpt-6-luna', 'high', ASKED, CLOCK, None, 'high'), ('gpt-6-luna', None, ASKED, CLOCK, None, None),
    ('gpt-6-luna', 'low', ASKED, CLOCK, {'type': 'function', 'function': {'name': 'now'}}, 'low'),
    ('gpt-5.4', 'low', ASKED, CLOCK, None, 'low'), ('deepseek-flash', 'low', ASKED, CLOCK, None, 'low')])
def test_a_question_is_not_answered_without_a_thought(model, effort, messages, tools, choice, sent):
    assert effort_with_tools(model, effort, messages, tools, choice) == sent


def test_both_openai_routes_send_the_raised_level_and_leave_room_for_it():
    azure = AzureOpenAIProvider(api_key='k', api_base='https://x.openai.azure.com', default_model='gpt-6-luna')
    for build in (provider()._build_responses_body, azure._build_body):
        first = build(ASKED, CLOCK, None, 4000, 0.7, 'low', None)
        later = build(LOOKED, CLOCK, None, 4000, 0.7, 'low', None)
        assert (first['reasoning'], later['reasoning']) == ({'effort': 'medium'}, {'effort': 'low'})
        assert first['max_output_tokens'] == openai_output_limit('gpt-6-luna', 'medium', 4000) > later['max_output_tokens']


def test_the_chat_name_of_a_limit_leaves_the_same_room():
    """Books, quizzes and reports name their limit like this. The whole of it was theirs and their thinking's."""
    body = provider()._build_responses_body(ASKED, None, 'gpt-6-luna', 12_000, 0.7, 'high', None)
    built = body['max_output_tokens']
    add_chat_settings(body, {'max_completion_tokens': 12_000})
    assert body['max_output_tokens'] == built == openai_output_limit('gpt-6-luna', 'high', 12_000) > 40_000
    add_chat_settings(body, {'max_output_tokens': 5_000})  # The name of this protocol means the whole reply.
    assert body['max_output_tokens'] == 5_000


def test_a_level_is_left_out_when_the_model_is_unknown():
    assert openai_reasoning_body('gpt-4o', 'none') == {} == openai_reasoning_body('gpt-6-luna', None)


def test_context_sizes_from_openais_model_pages():
    assert {known_context_window(name) for name in ('gpt-6-luna', 'gpt-6-sol', 'gpt-6.1-sol', 'gpt-6.1-terra', 'gpt-6.2-sol')} == {1050000}


@pytest.fixture(autouse=True)
def forget(monkeypatch):
    monkeypatch.setattr(request_limits, '_REFUSED', {})


def relay(*answers):
    sent = []

    async def create(**request):
        sent.append(request)
        answer = answers[len(sent) - 1] if len(sent) <= len(answers) else 'ok'
        if isinstance(answer, Exception):
            raise answer
        return answer
    return create, sent


def send(create, **request):
    return asyncio.run(request_limits.create_within_limits(create, {'model': 'My-Model', 'messages': [], **request},
                                                           route='https://relay.example/v1'))


def test_a_refused_setting_is_left_out_and_remembered():
    create, sent = relay(refusal(TOKENS), refusal(TEMPERATURE), refusal(TOOLS))
    request = {'max_tokens': 400, 'temperature': 0.7, 'tools': [{'type': 'function'}]}
    assert send(create, **request) == 'ok'
    final = {'model': 'My-Model', 'messages': [], 'max_completion_tokens': 400, 'tools': request['tools'], 'reasoning_effort': 'none'}
    assert len(sent) == 4 and sent[-1] == final
    assert send(create, **request) == 'ok' and len(sent) == 5 and sent[-1] == final
    # Without tools the learner's own reasoning level stays.
    send(create, reasoning_effort='high')
    assert sent[-1]['reasoning_effort'] == 'high'


@pytest.mark.parametrize('error', [refusal('Incorrect API key provided', 401), refusal(TEMPERATURE, 500),
                                   refusal('The temperature of the lake'), refusal('Unsupported file type')])
def test_other_refusals_reach_the_learner_at_once(error):
    create, sent = relay(error)
    with pytest.raises(BadRequestError):
        send(create, temperature=0.7)
    assert len(sent) == 1


def test_a_refusal_that_returns_is_not_repeated_for_ever():
    create, sent = relay(*[refusal(TEMPERATURE)] * 9)
    with pytest.raises(BadRequestError):
        send(create, temperature=0.7)
    assert len(sent) == 2


def test_the_provider_and_the_agents_use_it():
    served = provider('house-model', 'https://relay.example/v1', 'custom')
    create, sent = relay(refusal(TEMPERATURE))
    served._client = NS(chat=NS(completions=NS(create=create)), responses=NS(create=create))
    asyncio.run(served._create_with_key_rotation(create, {'model': 'house-model', 'temperature': 0.7}))
    assert [row.get('temperature') for row in sent] == [0.7, None]


def test_thinking_does_not_use_up_the_room_of_the_answer():
    """OpenAI counts it as output, and callers mean their limit for the answer."""
    assert openai_output_limit('gpt-6-luna', 'max', 32_000) == 128_000
    assert openai_output_limit('gpt-6-luna', 'low', 32_000) == 40_000
    assert openai_output_limit('gpt-6-luna', 'none', 400) == 400
    # This one cannot answer without thinking first.
    assert openai_output_limit('gpt-6.1-sol', 'none', 400) > 4_000
    assert openai_output_limit('gpt-4o', 'high', 400) == 400
    assert openai_output_limit('gpt-6-luna', 'low', 131_072) == 131_072  # never less than was asked for


@pytest.mark.parametrize('text,longest', [
    # The services' own words: OpenAI, Alibaba Cloud, DeepSeek, Groq, Anthropic, a Chinese relay.
    ('max_tokens is too large: 131072. This model supports at most 4096 completion tokens, whereas you provided 131072.', 4096),
    ('<400> InternalError.Algo.InvalidParameter: Range of max_tokens should be [1, 8192]', 8192),
    ('Invalid max_tokens value, the valid range of max_tokens is [1, 8192]', 8192),
    ('`max_tokens` must be less than or equal to `32,768`, the maximum value for `max_tokens` is less than the `context_window` for this model', 32768),
    ('max_tokens: 131072 > 64000, which is the maximum allowed number of output tokens for claude-sonnet-4-20250514', 64000),
    ('max_tokens 不能超过 4095', 4095)])
def test_a_model_with_shorter_answers_is_asked_for_shorter_ones(text, longest):
    create, sent = relay(refusal(text))
    assert send(create, max_tokens=131072) == send(create, max_tokens=131072) == 'ok'
    assert [row['max_tokens'] for row in sent] == [131072, longest, longest]
    assert send(create, max_tokens=300) == 'ok' and sent[-1]['max_tokens'] == 300


def test_both_the_name_and_the_size_of_the_answer_length_can_be_refused():
    create, sent = relay(refusal(TOKENS), refusal('max_completion_tokens is too large: 131072. This model supports at most 16384 completion tokens.'))
    assert send(create, max_tokens=131072) == 'ok'
    assert sent[-1] == {'model': 'My-Model', 'messages': [], 'max_completion_tokens': 16384}


VLLM = ("'max_tokens' or 'max_completion_tokens' is too large: 131072. This model's maximum context length is 32768 tokens and "
        'your request has %s input tokens (131072 > 32768 - %s).')


def test_an_answer_gets_the_room_that_a_text_leaves():
    create, sent = relay(refusal(VLLM % (500, 500)), 'ok', 'ok', refusal(VLLM % (20000, 20000)))
    assert send(create, max_tokens=131072) == 'ok' == send(create, max_tokens=300) == send(create, max_tokens=131072)
    assert [row['max_tokens'] for row in sent] == [131072, 32268, 300, 131072, 12768]
    create, sent = relay(refusal('input length and `max_tokens` exceed context limit: 190000 + 21333 > 200000, decrease input length or `max_tokens` and try again'))
    assert send(create, max_tokens=21333) == 'ok' and sent[-1]['max_tokens'] == 10000


@pytest.mark.parametrize('text', [VLLM % (31000, 31000), "This model's maximum context length is 8192 tokens. Please reduce the length of the messages."])
def test_a_text_without_room_for_an_answer_is_for_the_host_to_shorten(text):
    create, sent = relay(refusal(text))
    with pytest.raises(BadRequestError):
        send(create, max_tokens=131072)
    assert len(sent) == 1


LENGTHS = json.loads((Path(__file__).parent / 'fixtures/answer_lengths.json').read_text(encoding='utf-8'))['cases']


@pytest.mark.parametrize('case', LENGTHS, ids=lambda case: case['from'])
def test_a_refused_length_becomes_a_shorter_one_and_nothing_else(case):
    then = request_limits.refused_setting(refusal(case['text'], case['status']), {'messages': [], 'stream': True, 'max_tokens': case['asked']})
    assert then == (tuple(case['then']) if case['then'] else None)


def test_a_length_that_was_only_our_guess_can_become_shorter_once_more():
    create, sent = relay(refusal('Invalid value for max_tokens.'), refusal('max_tokens must be less than or equal to 4096'))
    assert send(create, max_tokens=32768) == 'ok' == send(create, max_tokens=32768)
    assert [row['max_tokens'] for row in sent] == [32768, 8192, 4096, 4096]


@pytest.mark.parametrize('text', ['invalid temperature: only 1 is allowed for this model', '`temperature` is deprecated for this model.'])
def test_other_words_for_a_refused_temperature(text):
    create, sent = relay(refusal(text), 'ok', refusal(text))
    assert send(create, temperature=0.7) == 'ok' and 'temperature' not in sent[-1]
    request_limits._REFUSED.clear()
    assert send(create, extra_body={'temperature': 0.7}) == 'ok' and sent[-1]['extra_body'] == {}


def test_a_refused_reasoning_level_becomes_one_the_service_names():
    create, sent = relay(refusal("Unsupported value: 'max' is not supported with this model. Supported values are: 'low', 'medium', and 'high'. (reasoning_effort)"))
    assert send(create, reasoning_effort='max') == 'ok' and sent[-1]['reasoning_effort'] == 'high'
    request_limits._REFUSED.clear()
    create, sent = relay(refusal("Unsupported parameter: 'reasoning_effort' is not supported with this model."))
    assert send(create, reasoning_effort='high') == 'ok' and 'reasoning_effort' not in sent[-1]


def test_a_refused_vendor_field_is_left_out_and_a_word_like_it_is_not():
    fields = {'enable_thinking': False, 'thinking': {'type': 'disabled'}}
    create, sent = relay(refusal('The parameter enable_thinking is not supported by this model'))
    assert send(create, extra_body=fields) == 'ok' and sent[-1]['extra_body'] == {'thinking': {'type': 'disabled'}}
    create, sent = relay(refusal('Thinking mode does not support this tool_choice'))
    with pytest.raises(BadRequestError):
        send(create, extra_body=fields)
    assert len(sent) == 1


def test_a_service_asks_for_the_thought_of_every_answer_or_knows_no_such_field():
    history = [{'role': 'user', 'content': '1'}, {'role': 'assistant', 'content': '2', 'reasoning_content': 'a thought'}, {'role': 'assistant', 'content': '3'}]
    for words, thoughts in (('The `reasoning_content` in the thinking mode must be passed back to the API.', ['a thought', ' ']),
                            ("property 'reasoning_content' is unsupported", [None, None])):
        request_limits._REFUSED.clear()
        create, sent = relay(refusal(words))
        assert send(create, messages=history) == 'ok' and send(create, messages=history) == 'ok'
        assert len(sent) == 3 and all([item.get('reasoning_content') for item in request['messages'][1:]] == thoughts for request in sent[1:])
    # The conversation itself is left as it is.
    assert 'reasoning_content' not in history[2]


def test_anthropics_api_keeps_its_thinking_inside_the_answer():
    served = AnthropicProvider(api_key='k', api_base='https://relay.example/anthropic', default_model='glm-5')
    sent, closed = [], []

    class Stream:
        def __init__(self, **request):
            self.request = request

        async def __aenter__(self):
            sent.append(self.request)
            if self.request['max_tokens'] > 64000:
                raise refusal(f"max_tokens: {self.request['max_tokens']} > 64000, which is the maximum allowed number of output tokens for glm-5")
            return self

        async def __aexit__(self, *error):
            closed.append(error[0])

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

        async def get_final_message(self):
            return NS(content=[NS(type='text', text='好')], stop_reason='end_turn', usage=None)

    served._client = NS(messages=NS(stream=Stream))
    answer = asyncio.run(served.chat_stream([{'role': 'user', 'content': 'x'}], max_tokens=131072, reasoning_effort='high'))
    assert answer.content == '好' and closed == [None]
    assert (sent[-1]['max_tokens'], sent[-1]['thinking']['budget_tokens']) == (64000, 32000)
