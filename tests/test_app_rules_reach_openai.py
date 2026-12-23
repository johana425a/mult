"""The rules of the app reach an OpenAI model, whatever they are called on the way.

The Host sends its rules as a `developer` message as soon as a model has a
strength to choose. The converter to OpenAI's own protocol knew `system` only
and kept the last one, so the rules were missing without any error.
"""
import pytest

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


def test_the_request_to_openai_carries_the_rules():
    provider = OpenAICompatProvider(api_key='fixture', api_base='https://api.openai.com/v1', default_model='gpt-6-luna',
        spec=find_by_name('openai'))
    request = provider._build_responses_body([{'role': 'developer', 'content': 'Cite the page.'}, QUESTION],
        None, 'gpt-6-luna', 1000, 0.7, 'low', None)
    assert request['instructions'] == 'Cite the page.'
