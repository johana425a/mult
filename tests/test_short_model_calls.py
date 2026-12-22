"""Small calls beside the conversation: starting points, hints and names.

They must not depend on how much a model likes to think, and when they give
nothing the learner is told what would help.
"""
import asyncio
import importlib
import json
from contextlib import nullcontext
from types import SimpleNamespace as NS

import pytest

from deeptutor.services import llm, suggestions
from deeptutor.services.llm.exceptions import LLMAPIError, LLMConfigError
from deeptutor.services.llm.reasoning_params import SHORT_REPLY

LINES = [{'label': f'为什么酶有最适温度 {n}', 'prompt': f'请解释酶的最适温度从哪里来 {n}？'} for n in range(1, 4)]


def reply(value, **options):
    return json.dumps(value, ensure_ascii=False, **options)


@pytest.fixture
def ask(monkeypatch, tmp_path):
    """Generate starting points with a scripted model; returns the set and the request."""
    monkeypatch.setattr(suggestions, '_cache_path', lambda: tmp_path / 'starters.json')
    monkeypatch.setattr(suggestions, '_output_language', lambda: 'zh')
    monkeypatch.setattr(suggestions, '_failures', {})
    monkeypatch.setattr(suggestions, '_inflight', {})
    material = suggestions._Material(profile='', topics=[suggestions._Topic('chat', '酶动力学', 1)])
    monkeypatch.setattr(suggestions, '_collect_material', lambda _count: material)
    requests = []

    def run(answer):
        async def complete(**request):
            requests.append(request)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(llm, 'complete', complete)

        async def both():
            value = await suggestions.refresh_suggestions()
            monkeypatch.setattr(suggestions, '_schedule_probe', lambda **_kwargs: None)
            await asyncio.sleep(0)
            return value, await suggestions.get_suggestions()
        return asyncio.run(both())
    run.requests = requests
    return run


@pytest.mark.parametrize('answer', [reply(LINES), '```json\n' + reply(LINES) + '\n```', reply({'suggestions': LINES}), '好的：\n' + reply(LINES) + '\n希望有帮助'])
def test_the_usual_forms_of_a_reply_are_read(ask, answer):
    value, shown = ask(answer)
    assert [item.label for item in value.suggestions] == [line['label'] for line in LINES]
    assert shown['status'] == 'ready' and not shown['reason']
    assert ask.requests[0]['reasoning_effort'] == 'none'


def test_two_good_lines_are_shown_without_the_third(ask):
    value, shown = ask(reply([*LINES[:2], {'label': '长' * 60, 'prompt': '太长'}]))
    assert value.status == 'ready' and len(shown['suggestions']) == 2


def test_a_line_cut_in_half_is_not_offered(ask):
    text = reply(LINES)
    value, _ = ask(text[:text.rindex('最适温度从')])
    assert [item.label for item in value.suggestions] == [line['label'] for line in LINES[:2]]


@pytest.mark.parametrize('answer, reason', [
    (LLMConfigError('No active LLM model is configured.'), 'no-model'),
    (LLMAPIError('refused'), 'no-reply'),
    (asyncio.TimeoutError(), 'no-reply'),
    ('我可以帮你复习。', 'unusable-reply'),
    ('', 'unusable-reply'),
])
def test_the_reason_reaches_the_page_on_the_click_and_on_the_next_visit(ask, answer, reason):
    value, shown = ask(answer)
    assert (value.status, value.to_dict()['reason']) == ('error', reason)
    assert (shown['status'], shown['reason']) == ('error', reason)


def test_after_a_language_change_a_failing_model_is_asked_once(ask, monkeypatch):
    # The page asks again every few seconds while it waits.
    monkeypatch.setattr(suggestions, '_last_probe', {})
    cached = suggestions.SuggestionSet((suggestions.Suggestion('Why enzymes', 'Explain it'),), 'en', 0.0, '')
    monkeypatch.setattr(suggestions, '_load', lambda: cached)
    calls = []

    async def complete(**request):
        calls.append(request)
        return '我可以帮你复习。'
    monkeypatch.setattr(llm, 'complete', complete)

    async def page():
        shown = []
        for _ in range(5):
            shown.append(await suggestions.get_suggestions())
            while suggestions._inflight:
                await asyncio.sleep(0.01)
        return shown
    shown = asyncio.run(page())
    assert len(calls) == 1
    assert (shown[0]['status'], shown[-1]['status'], shown[-1]['reason']) == ('working', 'error', 'unusable-reply')


def test_nothing_learnt_yet_is_not_a_failure(ask, monkeypatch):
    monkeypatch.setattr(suggestions, '_collect_material', lambda _count: suggestions._Material(profile='', topics=[]))
    value, shown = ask(reply(LINES))
    assert (value.status, value.reason, shown['status'], ask.requests) == ('no-material', '', 'no-material', [])


@pytest.mark.parametrize('module, call', [
    ('deeptutor.services.chat_hints', lambda m: m._call_llm(m._Material(transcript=[('user', '酶')], transcript_length=1), 'zh')),
    ('deeptutor.learning.topic_naming', lambda m: m.suggest_topic_name('学会酶动力学', language='zh')),
])
def test_a_one_line_call_does_not_spend_its_budget_on_thinking(monkeypatch, module, call):
    requests = []

    async def complete(**request):
        requests.append(request)
        return '酶动力学入门'
    monkeypatch.setattr(llm, 'complete', complete)
    from deeptutor.services.model_selection import tasks
    monkeypatch.setattr(tasks, 'task_llm_scope', lambda _kind: nullcontext())
    assert asyncio.run(call(importlib.import_module(module)))
    assert SHORT_REPLY.items() <= requests[0].items()
