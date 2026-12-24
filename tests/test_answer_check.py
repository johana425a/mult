"""A finished answer is read once more, and what it got wrong is put right below it (ADR 0098).

The replies are scripted. What real models find is written down in the ADR.
"""
import asyncio
import functools
import inspect
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from deeptutor.services.llm import factory
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.session import pocketbase_store
from deeptutor.services.session.sqlite_store import SQLiteSessionStore
from integration import answer_check
from integration.answer_check import below, correction, second_reading, shown_below, worth_reading, written_from


def _run_async_tests(names):
    """The release test runner has plain pytest without an asyncio plugin."""

    def runner(test):
        @functools.wraps(test)
        def run(*args, **kwargs):
            return asyncio.run(test(*args, **kwargs))

        return run

    for name, test in list(names.items()):
        if name.startswith('test_') and inspect.iscoroutinefunction(test):
            names[name] = runner(test)


QUESTION = '在 pH 7.0、37 °C 时，ATP 水解的标准自由能变是多少？'
ANSWER = 'ATP 水解成 ADP 和磷酸时放出能量，标准自由能变约为 +30.5 kJ/mol，所以反应能够自发进行，细胞用它推动其他反应。'
FINE = '【结论】回答正确。\n【疑点】无'
DOUBT = '【结论】应为 −30.5 kJ/mol。\n【疑点】\n1. “标准自由能变约为 +30.5 kJ/mol”应为 −30.5 kJ/mol：放能反应的自由能变是负值。'
WRONG = '【核算】−30.5 kJ/mol\n【答错】1\n【不严】无\n【更正】上面的符号写反了，应为 $\\Delta G^{\\circ\\prime} \\approx -30.5\\ \\mathrm{kJ/mol}$，放能反应的自由能变是负值。'
LOOSE = '【核算】−30.5 kJ/mol\n【答错】无\n【不严】1\n【更正】无'


async def read(*replies, question=QUESTION, answer=ANSWER, language='zh', **given):
    replies, seen = list(replies), []

    async def ask(instructions, about):
        seen.append((instructions, about))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
    text = await correction(question, answer, ask=ask, language=language, **given)
    assert not replies, 'fewer calls than expected'
    return text, seen


async def test_a_mistake_is_found_judged_and_corrected():
    text, seen = await read(DOUBT, WRONG)
    # Formulas keep their backslashes: the replies are no JSON.
    assert text == '上面的符号写反了，应为 $\\Delta G^{\\circ\\prime} \\approx -30.5\\ \\mathrm{kJ/mol}$，放能反应的自由能变是负值。'
    (_, first), (_, second) = seen
    assert QUESTION in first and ANSWER in first and '# 疑点' not in first
    assert ANSWER in second and '放能反应的自由能变是负值' in second.split('# 疑点')[1]


@pytest.mark.parametrize('replies', [(FINE,), ('【疑点】 无。',), (DOUBT, LOOSE)])
async def test_nothing_is_said_about_a_right_answer(replies):
    assert (await read(*replies))[0] == ''


@pytest.mark.parametrize('replies', [
    ('看起来没有问题。',), (RuntimeError('offline'),), (DOUBT, '【更正】上面写错了。'), (DOUBT, RuntimeError('offline')),
])
async def test_the_answer_stays_as_it_is_when_a_reading_fails(replies):
    assert (await read(*replies))[0] is None


async def test_two_readings_with_different_results_say_nothing():
    first = '【疑点】1. “标准自由能变约为 +30.5 kJ/mol”应为 −52.6 kJ/mol。'
    second = '【核算】−61.9\n【答错】1\n【不严】无\n【更正】应为 −61.9 kJ/mol。'
    assert (await read(first, second))[0] == ''
    assert (await read(first, second.replace('61.9', '52.7')))[0] == '应为 −52.7 kJ/mol。'


async def test_the_reader_sees_what_the_answer_rests_on_and_no_code():
    _, seen = await read(
        FINE, question='这一页讲什么？' + '页' * 20_000, answer='见下图。\n```html\n<svg>秘密</svg>\n```\n' + ANSWER,
        earlier=[('user', '第一问'), ('assistant', '第一答'), ('user', ' ')],
        material=['讲义第 3 页：−30.5 kJ/mol', '长' * 60_000, ''])
    about = seen[0][1]
    assert '学习者：第一问\n\n回答：第一答\n\n#' in about and '讲义第 3 页：−30.5 kJ/mol' in about
    assert '秘密' not in about and '（这里是一段代码或一张图，没有给出）' in about
    assert about.count('这里没有给出') >= 2 and len(about) < 45_000


@pytest.mark.parametrize('language, first, second, mark, rule', [
    ('zh', DOUBT, WRONG, '（更早的对话还有 1003 个字，这里没有给出）', '看不到不等于没有说过'),
    ('en', '[Doubts] 1. "+30.5" should be -30.5.', '[Wrong] 1\n[Correction] It is -30.5 kJ/mol.',
     '(1008 more characters of the conversation came before this, not given here)', 'may well have been said'),
])
async def test_the_reader_knows_that_it_sees_only_the_end_of_a_long_conversation(language, first, second, mark, rule):
    """It once told a learner that they had never named the date of their exam."""
    _, seen = await read(first, second, language=language, earlier=[('assistant', '讲' * 7_000)])
    assert [about.splitlines()[2] for _, about in seen] == [mark] * 2
    assert all(rule in instructions and '讲' * 6_000 in about and '讲' * 6_001 not in about for instructions, about in seen)
    # One that is given whole carries no such word.
    _, seen = await read(first, second, language=language, earlier=[('assistant', '讲' * 5_000)])
    assert all('讲' * 5_000 in about.splitlines()[2] for _, about in seen)


async def test_english_answers_are_read_in_english():
    text, seen = await read(
        '[Conclusion] It is negative.\n[Doubts]\n1. "+30.5" should be -30.5.',
        '**[Own result]** -30.5\n**[Wrong]** 1\n**[Loose]** none\n**[Correction]** The sign above is wrong: it is −30.5 kJ/mol.',
        language='en')
    assert text == 'The sign above is wrong: it is −30.5 kJ/mol.' and '# The answer to check' in seen[0][1]
    assert (await read('[Conclusion] Right.\n[Doubts] None.', language='en'))[0] == ''


def test_only_an_explanation_is_worth_reading():
    assert worth_reading(ANSWER)
    assert not any(map(worth_reading, (None, '', '好的，我们继续。', '```python\n' + 'x = 1\n' * 40 + '```', '长' * 30_000)))


def test_the_next_turn_hears_of_the_correction_once():
    note = below('上面的符号写反了。\n\n$$\\Delta G < 0$$', 'zh')
    assert note == '> **更正**：上面的符号写反了。\n>\n> $$\\Delta G < 0$$'
    answer = {'role': 'assistant', 'content': f'{ANSWER}\n\n{note}\n'}
    assert note in shown_below([{'role': 'user', 'content': QUESTION}, answer])
    assert below('It is negative.', 'en') in shown_below([{'role': 'assistant', 'content': 'A.\n\n' + below('It is negative.', 'en')}])
    for history in ([], [answer, {'role': 'user', 'content': '为什么？'}], [{'role': 'assistant', 'content': ANSWER}],
                    [{'role': 'assistant', 'content': f'{note}\n\n模型自己引用了上面的更正。'}]):
        assert shown_below(history) == ''


def test_only_sources_count_as_material():
    shown = [tool for tool in ('read', 'web_search', 'rag', 'question_bank', 'calculate', 'exec', 'glob', 'write', 'unknown_tool')
             if written_from(tool, 'text')]
    assert shown == ['read', 'web_search', 'rag', 'question_bank']
    assert written_from('read', None) == []


CONFIG = LLMConfig(model='deepseek-flash', api_key='k', binding='deepseek', provider_name='deepseek', reasoning_effort='high')


@pytest.mark.parametrize('model, strength', [
    (dict(), 'low'),  # DeepSeek's own default is high
    (dict(model='gpt-6-luna', binding='openai', provider_name='openai', reasoning_effort=None), 'low'),
    (dict(model='gpt-4o', binding='openai', provider_name='openai', reasoning_effort=None), None),
])
async def test_the_model_of_the_turn_reads_at_low_strength(monkeypatch, model, strength):
    calls = []

    async def complete(config, prompt, **kwargs):
        calls.append((config, prompt, kwargs))
        return (DOUBT, WRONG)[len(calls) - 1]
    monkeypatch.setattr(factory, 'complete_with_config', complete)
    config = CONFIG.model_copy(model)
    note = await second_reading(QUESTION, ANSWER, config=config, language='zh')()
    assert note.startswith('> **更正**：上面的符号写反了')
    assert [(call.model, call.api_key, call.reasoning_effort) for call, _, _ in calls] == [(config.model, 'k', strength)] * 2
    assert all(kwargs['max_tokens'] >= 16_000 and '审稿老师' in kwargs['system_prompt'] for _, _, kwargs in calls)
    assert config.reasoning_effort == model.get('reasoning_effort', 'high')


async def test_a_right_answer_and_a_slow_reading_add_nothing(monkeypatch):
    async def fine(*_, **__):
        return FINE
    monkeypatch.setattr(factory, 'complete_with_config', fine)
    assert await second_reading(QUESTION, ANSWER, config=CONFIG, language='zh')() is None

    async def slow(*_, **__):
        await asyncio.sleep(30)
    monkeypatch.setattr(factory, 'complete_with_config', slow)
    monkeypatch.setattr(answer_check, '_SECONDS', 0.05)
    assert await second_reading(QUESTION, ANSWER, config=CONFIG, language='zh')() is None


async def test_short_answers_and_models_on_this_computer_are_left_alone(monkeypatch):
    assert second_reading(QUESTION, '好的。', config=CONFIG, language='zh') is None
    asked = AsyncMock(return_value=DOUBT)
    monkeypatch.setattr(factory, 'complete_with_config', asked)
    local = CONFIG.model_copy(dict(model='qwen3:8b', binding='ollama', provider_name='ollama'))
    assert await second_reading(QUESTION, ANSWER, config=local, language='zh')() is None
    asked.assert_not_awaited()


def test_a_fault_in_the_reading_cannot_cost_the_answer():
    assert second_reading(QUESTION, ANSWER, config=object(), language=None) is not None


async def test_only_an_answer_of_the_conversation_is_extended(tmp_path):
    store = SQLiteSessionStore(tmp_path / 'chat.db')
    for session in ('s', 'other'):
        await store.create_session(session_id=session)
    asked = await store.add_message('s', 'user', QUESTION)
    answered = await store.add_message('s', 'assistant', ANSWER)
    assert await store.append_to_answer('s', answered, '\n\n> 更正')
    assert not await store.append_to_answer('s', asked, 'x')
    assert not await store.append_to_answer('other', answered, 'x')
    assert not await store.append_to_answer('s', answered + 1, 'x')
    assert [row['content'] for row in await store.get_messages('s')] == [QUESTION, ANSWER + '\n\n> 更正']


async def test_the_shared_store_extends_an_answer_of_the_same_person_only(monkeypatch):
    rows = {'a' * 15: NS(id='a' * 15, role='assistant', session_id='mine', content=ANSWER),
            'b' * 15: NS(id='b' * 15, role='assistant', session_id='theirs', content=ANSWER),
            'c' * 15: NS(id='c' * 15, role='user', session_id='mine', content=QUESTION)}
    messages = NS(get_one=rows.__getitem__, update=lambda row, fields: vars(rows[row]).update(fields))
    monkeypatch.setattr(pocketbase_store, '_pb', lambda: NS(collection=lambda _name: messages))
    monkeypatch.setattr(pocketbase_store, '_current_user_id', lambda: 'me')
    monkeypatch.setattr(pocketbase_store, '_find_session_record',
                        lambda _pb, session, _user, **_: object() if session == 'mine' else None)
    store = pocketbase_store.PocketBaseSessionStore()
    results = [await store.append_to_answer(session, row * 15, '+')
               for session, row in (('mine', 'a'), ('theirs', 'b'), ('mine', 'b'), ('mine', 'c'), ('mine', 'd'))]
    assert results == [True, False, False, False, False]
    assert [row.content for row in rows.values()] == [ANSWER + '+', ANSWER, QUESTION]


_run_async_tests(globals())
