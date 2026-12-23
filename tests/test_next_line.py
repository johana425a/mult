"""The suggested next line belongs to the finished answer on screen (ADR 0070).

One wrong guess is worse than none: it must not come from another branch, a
lesson, an unfinished answer or the model's own voice.
"""
import asyncio
from types import SimpleNamespace as NS

import pytest

from deeptutor.services import chat_hints, llm

DONE = [{'type': 'done', 'metadata': {'status': 'completed'}}]


def row(number, role, parent, content, **more):
    return {'id': number, 'role': role, 'parent_message_id': parent, 'content': content,
            'events': DONE if role == 'assistant' else [], **more}


def conversation(**preferences):
    """One question, edited once: two branches, each with its own answer."""
    return {'preferences': preferences, 'messages': [
        row(1, 'user', None, '膜由什么组成'), row(2, 'assistant', 1, '主要是磷脂和蛋白质。'),
        row(3, 'user', None, '酶为什么怕热'), row(4, 'assistant', 3, '高温会破坏它的空间结构。')]}


@pytest.fixture
def ask(monkeypatch):
    asked = []
    state = NS(session=conversation(selected_branches={'null': 1}), line='那温度降回来还能恢复吗')

    async def read(_session_id):
        return state.session

    async def complete(**request):
        asked.append(request)
        if isinstance(state.line, Exception):
            raise state.line
        return state.line
    monkeypatch.setattr('deeptutor.services.session.get_session_store', lambda: NS(get_session_with_messages=read))
    monkeypatch.setattr('deeptutor.services.session.scope.store_scope', lambda _store: NS(cache_key='local'))
    monkeypatch.setattr(chat_hints, '_response_language', lambda: 'zh')
    monkeypatch.setattr(llm, 'complete', complete)
    chat_hints._cache.clear()

    def run(leaf=None):
        return asyncio.run(chat_hints.get_ask_hint('s1', visible_leaf=leaf))['hint']
    run.state, run.asked = state, asked
    yield run
    chat_hints._cache.clear()


def test_the_line_continues_the_branch_on_screen(ask):
    assert ask('2') == ask.state.line
    assert '磷脂' in ask.asked[0]['prompt'] and '高温' not in ask.asked[0]['prompt']
    # The same answer is not asked about twice, and it is a short call.
    assert ask('2') == ask.state.line and len(ask.asked) == 1
    assert ask.asked[0]['reasoning_effort'] == 'none'


def test_no_line_when_the_page_and_the_saved_choice_differ(ask):
    assert ask('4') == '' and ask('99') == '' and not ask.asked


def test_an_edited_question_counts_before_a_choice_is_saved(ask):
    ask.state.session = conversation()
    assert ask() == ''  # Nobody said which branch.
    assert ask('4') == ask.state.line and '高温' in ask.asked[0]['prompt']


@pytest.mark.parametrize('change', [
    {'events': [{'type': 'done', 'metadata': {'status': 'cancelled'}}]},
    {'events': [{'type': 'error'}]},
    {'events': [], 'trace': {'turn_id': 't1'}},
    {'capability': 'mastery_path'},
    {'content': ''},
])
def test_an_unfinished_answer_or_a_lesson_gets_no_line(ask, change):
    ask.state.session['messages'][1].update(change)
    assert ask('2') == '' and not ask.asked


def test_a_lesson_before_the_chat_is_not_quoted(ask):
    lesson = {'request_snapshot': {'workspaceMode': 'mastery_path', 'masteryPathId': 'p1'}}
    ask.state.session = {'preferences': {}, 'messages': [
        row(1, 'user', None, '出一道题', metadata=lesson), row(2, 'assistant', 1, '题目在卡片上。'),
        row(3, 'user', 2, '周末做什么好'), row(4, 'assistant', 3, '可以去爬山。')]}
    assert ask('4') == ask.state.line
    assert '爬山' in ask.asked[0]['prompt'] and '卡片' not in ask.asked[0]['prompt']


@pytest.mark.parametrize('line', [
    '', '膜由什么组成', '主要是磷脂和蛋白质。', '你可以问问胆固醇的作用', '当然可以，下面是说明',
    '第一句\n第二句', '打开 notes7.pdf 第三页', 'これはどういう意味ですか', '好' * 60, RuntimeError('model down'),
])
def test_a_line_the_learner_would_not_type_is_dropped(ask, line):
    ask.state.line = line
    assert ask('2') == ''


def test_a_code_from_the_conversation_is_never_offered(ask):
    ask.state.session['messages'][0]['content'] = '验证码是多少'
    ask.state.session['messages'][1]['content'] = '你的验证码是 849201。'
    ask.state.line = '849201 怎么用'
    assert ask('2') == '' and '849201' not in ask.asked[0]['prompt']


def test_no_line_when_the_conversation_moved_on_meanwhile(ask):
    async def complete(**_request):
        ask.state.session['messages'] += [row(5, 'user', 2, '那胆固醇呢')]
        return '胆固醇起什么作用'
    llm_complete, llm.complete = llm.complete, complete
    try:
        assert ask('2') == ''
    finally:
        llm.complete = llm_complete


def test_the_page_names_the_answer_on_screen(ask):
    from starlette.requests import Request

    from deeptutor.api.routers.sessions import get_session_ask_hint

    def page(*headers):
        request = Request({'type': 'http', 'method': 'GET', 'path': '/', 'query_string': b'', 'headers': list(headers)})
        return asyncio.run(get_session_ask_hint('s1', request))['hint']
    assert page((b'x-deepsteam-hint-leaf', b'2')) == ask.state.line
    assert page((b'x-deepsteam-hint-leaf', b'4')) == ''
    assert page() == ask.state.line
