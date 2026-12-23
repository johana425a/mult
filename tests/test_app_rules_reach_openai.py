"""The rules of the app reach an OpenAI model, whatever they are called on the way.

The Host sends its rules as a `developer` message as soon as a model has a
strength to choose. The converter to OpenAI's own protocol knew `system` only
and kept the last one, so the rules were missing without any error.
"""
import pytest

from deeptutor.services.llm.provider_core.azure_openai_provider import AzureOpenAIProvider
from deeptutor.services.llm.provider_core.openai_compat_provider import OpenAICompatProvider
from deeptutor.services.llm.provider_core.openai_responses import convert_messages
from deeptutor.services.provider_registry import find_by_name

QUESTION = {'role': 'user', 'content': 'What does page 6 ask?'}


@pytest.mark.parametrize('role', ['system', 'developer'])
@pytest.mark.parametrize('content', ['Cite the page.', [{'type': 'text', 'text': 'Cite the page.'}]])
def test_rules_in_front_become_the_instructions(role, content):
    instructions, items = convert_messages([{'role': role, 'content': content}, QUESTION])
    assert instructions == 'Cite the page.'
    assert [item['role'] for item in items] == ['user']


def test_a_summary_of_earlier_turns_does_not_replace_the_rules():
    instructions, items = convert_messages([
        {'role': 'system', 'content': 'You are the tutor.'},
        {'role': 'system', 'content': '[Conversation summary]\nThe learner studies enzymes.'}, QUESTION])
    assert instructions == 'You are the tutor.\n\n[Conversation summary]\nThe learner studies enzymes.'
    assert len(items) == 1


def test_a_later_note_keeps_its_place():
    instructions, items = convert_messages([
        {'role': 'system', 'content': 'You are the tutor.'}, QUESTION,
        {'role': 'system', 'content': '[Context checkpoint]\nPage 6 was read.'},
        {'role': 'assistant', 'content': 'It asks for a plot.'}])
    assert instructions == 'You are the tutor.'
    assert [item['role'] for item in items] == ['user', 'developer', 'assistant']
    assert items[1]['content'] == [{'type': 'input_text', 'text': '[Context checkpoint]\nPage 6 was read.'}]


def test_an_empty_rule_adds_nothing():
    assert convert_messages([{'role': 'system', 'content': ''}, QUESTION])[0] == ''
    assert len(convert_messages([QUESTION, {'role': 'developer', 'content': None}])[1]) == 1


def openai_request(model, messages):
    provider = OpenAICompatProvider(api_key='fixture', api_base='https://api.openai.com/v1', default_model=model,
        spec=find_by_name('openai'))
    return provider._build_responses_body(messages, None, model, 1000, 0.7, 'low', None)


def azure_request(model, messages):
    provider = AzureOpenAIProvider(api_key='fixture', api_base='https://example.openai.azure.com', default_model=model)
    return provider._build_body(messages, None, model, 1000, 0.7, 'low', None)


@pytest.mark.parametrize('request_to', [openai_request, azure_request])
def test_the_request_to_openai_carries_the_rules(request_to):
    request = request_to('gpt-6-luna', [{'role': 'developer', 'content': 'Cite the page.'}, QUESTION])
    assert request['instructions'] == 'Cite the page.'
    assert [item['role'] for item in request['input']] == ['user']


@pytest.mark.parametrize('request_to', [openai_request, azure_request])
@pytest.mark.parametrize('model', ['gpt-6.2-sol', 'gpt-6.2-luna', 'gpt-7'])
def test_newer_models_find_the_rules_in_front_of_the_conversation(request_to, model):
    """They read `instructions` last and charge the full price for them in every step (ADR 0107)."""
    request = request_to(model, [{'role': 'system', 'content': 'You are the tutor.'}, {'role': 'system', 'content': 'Cite the page.'},
        QUESTION, {'role': 'system', 'content': '[Context checkpoint]'}])
    assert request['instructions'] is None
    assert [item['role'] for item in request['input']] == ['developer', 'user', 'developer']
    assert request['input'][0]['content'] == [{'type': 'input_text', 'text': 'You are the tutor.\n\nCite the page.'}]


def test_without_rules_nothing_is_put_in_front():
    request = openai_request('gpt-6.2-sol', [QUESTION])
    assert request['instructions'] is None
    assert [item['role'] for item in request['input']] == ['user']
