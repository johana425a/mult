"""A quiz takes along what it can use: it reads and computes, and changes nothing.

A scripted model answers through the real pipeline; the requests that it gets are looked at.
"""
import asyncio
import functools
import inspect
import json
import re
from types import SimpleNamespace as NS

import pytest

from deeptutor.agents._shared.turn_sources import TurnSource, TurnSources
from deeptutor.agents.question import pipeline as quiz
from deeptutor.agents.question.quiz_tools import question_tools
from deeptutor.agents.question.reading_grounding import READING_QUIZ_TOOLS, ReadingQuizGrounding
from deeptutor.core.context import Attachment, TurnRuntimeContext, UnifiedContext, WorkspaceRuntimeContext
from deeptutor.core.tool_protocol import ToolResult
from deeptutor.runtime.stream_bus import StreamBus
from tests.library_shelf import shelf

LLM = NS(binding='openai', model='gpt-x', api_key='k', base_url='u', api_version=None, extra_headers={},
         reasoning_effort=None, max_output_tokens=None)
TOGGLES = ['web_search', 'reason', 'paper_search']
#: Sixty pages, too many for every request: each about another enzyme.
HANDOUT = '\n\n'.join(f'--- Page {page} ---\n第 {page} 种酶叫作酶{page}号。' + f'它在第 {page} 步起作用，最适温度是 {page + 20} 度。' * 20 for page in range(1, 61))
#: What saves, sends, reminds or waits for the learner.
ACTS = {'ask_user', 'cron', 'github', 'write_memory', 'write_note', 'learning_update', 'workspace_present',
        'workspace_document_prepare', 'load_workspace_dependencies'}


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


class Model:
    """Answers each call with the next reply: a text, or a list of tool calls.

    The second look at a finished question (tests/test_second_look.py) finds nothing here.
    """

    def __init__(self, *replies):
        self.replies, self.requests, self.looks = list(replies), [], []
        self.chat = NS(completions=NS(create=self.create))

    async def create(self, **request):
        second_look = request['messages'][0]['content'].startswith('你是审题老师')
        (self.looks if second_look else self.requests).append(request)
        reply = '{"own_answer": "A", "mistakes": []}' if second_look else self.replies.pop(0)
        if callable(reply):
            reply = reply(request)
        if isinstance(reply, Exception):
            raise reply
        thought, reply = reply if isinstance(reply, tuple) else ('', reply)

        async def chunks():
            if thought:
                yield NS(choices=[NS(delta=NS(content=None, reasoning_content=thought, tool_calls=None), finish_reason=None)], usage=None)
            if isinstance(reply, list):
                yield NS(choices=[NS(delta=NS(content='``TOOL``\n', tool_calls=None), finish_reason=None)], usage=None)
                yield NS(choices=[NS(delta=NS(content=None, tool_calls=[
                    NS(index=index, id=f'call_{index}', function=NS(name=name, arguments=json.dumps(arguments)))
                    for index, (name, arguments) in enumerate(reply)]), finish_reason='tool_calls')], usage=None)
            else:
                yield NS(choices=[NS(delta=NS(content=reply, tool_calls=None), finish_reason='stop')], usage=None)
        return chunks()

    def tools(self, number):
        return [tool['function']['name'] for tool in self.requests[number].get('tools') or []]

    def system(self, number):
        return self.requests[number]['messages'][0]['content']

    def user(self, number):
        return self.requests[number]['messages'][1]['content']


FOUND = '``FINISH``\n我查了资料，现在出题。'
PLAN = '``PLAN``\n' + json.dumps({'analysis': '', 'templates': [
    {'question_id': f'q_{number}', 'topic': f'酶的第 {number} 个特点', 'question_type': 'choice', 'difficulty': 'easy'} for number in (1, 2)]})


def question(number):
    return '``FINISH``\n' + json.dumps({
        'question_type': 'choice', 'question': f'第 {number} 题：酶的本质是？', 'options': {'A': '蛋白质', 'B': '糖', 'C': '脂', 'D': '盐'},
        'correct_answer': 'A', 'explanation': '多数酶是蛋白质。'}, ensure_ascii=False)


@pytest.fixture(autouse=True)
def a_model_that_calls_tools(monkeypatch):
    monkeypatch.setattr(quiz, 'get_llm_config', lambda: LLM)
    for name in ('user_has_memory', 'user_has_notebooks', 'user_has_question_bank'):
        monkeypatch.setattr(quiz, name, lambda: True)
    monkeypatch.setattr(quiz, 'exec_capability_available', lambda: True)
    with shelf(生化='llamaindex', 细胞='llamaindex'):
        yield


async def make(monkeypatch, tmp_path, *replies, reading=False, workspace=True, kbs=(), allowed=None, sources=None, results=None, count=2, imitate=False,
               pictures=(), window=0, before=(), request='酶', **more):
    model, stream = Model(*replies), StreamBus()

    async def client(_config):
        return model

    async def grounding(_context):
        return ReadingQuizGrounding('m' * 16, 1, 'h', '只根据打开的资料出题。', '原文：酶是蛋白质。') if reading else None
    monkeypatch.setattr(quiz, 'build_openai_client_async', client)
    monkeypatch.setattr('deeptutor.agents.question.reading_grounding.prepare_reading_grounding', grounding)
    monkeypatch.setattr(ReadingQuizGrounding, 'check', lambda self, context: None)

    async def get_messages(_session_id):
        return list(before)
    monkeypatch.setattr('deeptutor.services.session.get_session_store', lambda: NS(get_messages=get_messages))
    pipeline = quiz.QuestionPipeline(language='zh', knowledge_bases=kbs, enabled_tools=TOGGLES)
    if results is not None:
        async def execute(name, /, **kwargs):
            result = results(name, **kwargs) if callable(results) else results[name]
            return result if isinstance(result, ToolResult) else ToolResult(content=result)
        monkeypatch.setattr(pipeline.registry, 'execute', execute)
    runtime = TurnRuntimeContext(workspace=WorkspaceRuntimeContext(root=str(tmp_path), output_dir=str(tmp_path / 'out')) if workspace else None)
    context = UnifiedContext(session_id='s', user_message='酶', language='zh', runtime=runtime, allowed_builtin_tools=allowed)
    sources = TurnSources([TurnSource(name, '讲义.pdf', text, note='' if text else 'could not be read: password') for name, text in (sources or {}).items()],
                          request='酶', language='zh', window=window)
    result = await pipeline.run(context=context, stream=stream, user_message=request, num_questions=count, sources=sources, imitate=imitate,
                                attachments=list(pictures), **more)
    return model, stream, result


def told(stream):
    return '\n'.join(str(event.content) for event in stream._history if event.type.value == 'progress')


async def test_a_quiz_about_the_open_page_carries_little(monkeypatch, tmp_path):
    model, _, result = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), reading=True)
    assert result['summary']['completed'] == 2
    assert set(model.tools(0)) == {*READING_QUIZ_TOOLS, *TOGGLES, 'exec'}
    assert model.tools(1) == []
    assert set(model.tools(2)) == {*READING_QUIZ_TOOLS, 'web_search', 'reason', 'exec'}
    sizes = [len(json.dumps(request, ensure_ascii=False)) for request in model.requests]
    # It was about 45,000 characters for each question, 37,000 of them about tools.
    assert max(sizes) < 16_000, sizes


@pytest.mark.parametrize('reading', [True, False])
async def test_a_quiz_neither_changes_anything_nor_waits_for_the_learner(monkeypatch, tmp_path, reading):
    model, _, _ = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), reading=reading, kbs=['生化'], sources={'at-1': HANDOUT})
    for number in range(len(model.requests)):
        assert not ACTS & set(model.tools(number))
        assert not [name for name in ACTS if f'- `{name}` —' in model.system(number)], number


async def test_a_quiz_in_a_conversation_can_look_into_what_the_learner_has(monkeypatch, tmp_path):
    model, _, _ = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), kbs=['生化'], sources={'at-1': HANDOUT})
    assert {'rag', 'read_source', 'read_memory', 'question_bank', 'list_notebook', 'web_fetch', 'workspace_list', 'workspace_search',
            'workspace_read', 'workspace_document_read', 'workspace_document_image'} <= set(model.tools(0))
    # A question looks at the sources of this turn; the rest was for finding a topic.
    assert set(model.tools(2)) == {'rag', 'read_source', 'exec', 'web_search', 'reason'}
    # Without a workspace nothing in it can be read, and the prompt says nothing about it.
    model, _, _ = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), workspace=False)
    assert not [name for name in model.tools(0) if name.startswith('workspace_')]
    assert 'workspace_list' not in model.system(0)


async def test_a_question_can_go_back_to_where_its_material_was_found(monkeypatch, tmp_path):
    model, _, _ = await make(monkeypatch, tmp_path, [('question_bank', {'action': 'overview'})], FOUND, PLAN, question(1), question(2),
                             results={'question_bank': '错题：酶的本质（选了糖）。'})
    assert 'question_bank' in model.tools(-1) and 'workspace_list' not in model.tools(-1)
    assert '错题：酶的本质（选了糖）。' in model.user(-1)
    assert question_tools(['web_fetch', 'rag', 'list_notebook'], ['web_fetch']) == ['web_fetch', 'rag']


async def test_what_the_owner_withholds_stays_away_from_a_quiz_too(monkeypatch, tmp_path):
    model, _, _ = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), kbs=['生化'], allowed=['rag'])
    assert 'rag' in model.tools(0) and not {'read_memory', 'question_bank', 'exec', 'web_fetch'} & set(model.tools(0))


@pytest.mark.parametrize('reading', [True, False])
async def test_all_questions_of_a_quiz_begin_alike(monkeypatch, tmp_path, reading):
    model, _, _ = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), reading=reading)
    first, second = model.requests[-2], model.requests[-1]
    assert first['tools'] == second['tools'] and model.system(-2) == model.system(-1)
    # Exploration and plan lie before the first difference; the question itself comes last.
    alike = next(at for at, (one, other) in enumerate(zip(model.user(-2), model.user(-1))) if one != other)
    assert model.user(-1).index('我查了资料，现在出题。') < alike and model.user(-1).index('酶的第 2 个特点') < alike
    assert '（第 2/2 道）' in model.user(-1)[alike:] and '- question_id: q_2' in model.user(-1)[alike:]
    assert '第 1 题：酶的本质是？' in model.user(-1)


async def test_what_was_found_stays_whole_while_there_is_room(monkeypatch, tmp_path):
    looks = [('question_bank', {'action': 'overview'}), ('read_memory', {})]
    found = {'question_bank': '酶是蛋白质。' * 6_000, 'read_memory': '学过辅酶。' * 6_000}
    model, _, _ = await make(monkeypatch, tmp_path, looks, '概括：学过辅酶。', FOUND, PLAN, question(1), question(2), results=found)
    # The first one fits and reaches plan and questions word for word; the second is shortened, without thinking.
    assert len(model.requests) == 6 and found['read_memory'] in model.user(1) and model.requests[1]['reasoning_effort'] == 'none'
    assert [message['content'] for message in model.requests[2]['messages'][-2:]] == [found['question_bank'], '概括：学过辅酶。']
    assert all(found['question_bank'] in model.user(number) for number in (3, 4, 5))
    # A model with a small window has room for less; a short result is never worth the call.
    model, _, _ = await make(monkeypatch, tmp_path, looks[:1], '概括：酶是蛋白质。', FOUND, PLAN, question(1), question(2), results=found, window=16_000)
    assert model.requests[2]['messages'][-1]['content'] == '概括：酶是蛋白质。'
    model, _, _ = await make(monkeypatch, tmp_path, looks[:1], FOUND, PLAN, question(1), question(2), results={'question_bank': '酶是蛋白质。' * 300}, window=4_000)
    assert len(model.requests) == 5


async def test_a_page_that_was_opened_as_a_picture_is_seen(monkeypatch, tmp_path):
    monkeypatch.setattr('deeptutor.learning.workspace_visuals.assert_visual_model', lambda **_: None)
    page = {'path': '讲义.pdf', 'asset_id': 'page-3', 'document_sha256': '0' * 64}
    picture = {'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,QUJD'}}]}
    model, _, _ = await make(monkeypatch, tmp_path, [('workspace_document_image', page)], FOUND, PLAN, question(1), question(2),
                             results={'workspace_document_image': ToolResult(content='第 3 页。', model_message=picture)})
    assert 'QUJD' in json.dumps(model.requests[1]['messages'])


async def test_a_summary_that_fails_is_told_without_the_error(monkeypatch, tmp_path):
    long = '酶是蛋白质。' * 12_000
    model, stream, _ = await make(monkeypatch, tmp_path, [('question_bank', {'action': 'overview'})], RuntimeError('Error code: 400 - secret detail'),
                                  FOUND, PLAN, question(1), question(2), results={'question_bank': long})
    assert long in model.requests[2]['messages'][-1]['content']
    assert '没能概括' in told(stream) and 'secret detail' not in told(stream)


def shown(stream):
    """What the page shows and saves: streamed text outside a model's own steps."""
    return '\n'.join(str(event.content) for event in stream._history if event.type.value == 'content'
                     and (event.metadata or {}).get('call_kind') == 'llm_final_response')


async def test_a_library_that_was_deleted_does_not_end_the_quiz(monkeypatch, tmp_path):
    model, stream, result = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), kbs=['旧资料', '生化'])
    assert result['summary']['completed'] == 2 and 'rag' in model.tools(0)
    assert shown(stream).count('「旧资料」已经不在了') == 1 == result['response'].count('「旧资料」已经不在了')
    assert '旧资料' not in model.system(0) and '生化' in model.system(0)
    # The only library is gone: the quiz comes all the same, and without a search in it.
    model, stream, result = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), kbs=['旧资料'])
    assert result['summary']['completed'] == 2 and 'rag' not in model.tools(0)
    assert '「旧资料」已经不在了' in shown(stream)


async def test_a_quiz_searches_every_chosen_library(monkeypatch, tmp_path):
    searches = [('rag', {'query': '酶', 'kb_name': '细胞'}), ('rag', {'query': '酶'})]
    asked = []

    def look(_name, **kwargs):
        asked.append(kwargs['kb_name'])
        return ToolResult(content='酶是蛋白质。', sources=[{'type': 'rag', 'title': '讲义'}])
    model, _, _ = await make(monkeypatch, tmp_path, searches, FOUND, PLAN, question(1), question(2), kbs=['生化', '细胞'], results=look)
    rag = next(tool['function'] for tool in model.requests[0]['tools'] if tool['function']['name'] == 'rag')
    assert rag['parameters']['properties']['kb_name']['enum'] == ['生化', '细胞']
    assert '每个都要查' in model.system(0) and sorted(asked) == ['生化', '细胞']


async def test_a_question_that_was_left_out_is_mentioned(monkeypatch, tmp_path):
    model, stream, result = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), *['``FINISH``\n写不出来。'] * 6)
    assert result['summary']['completed'] == 1
    assert '有 1 道题没能正确生成' in shown(stream) and '有 1 道题没能正确生成' in result['response']


BOOK = '本轮练习以《莱宁格生物化学原理》第 6 章为参考。下面是 2 道题。'
REFERENCE = '参考：《莱宁格生物化学原理》第 6 章。'


def with_reference(number):
    return question(number).replace('多数酶是蛋白质。', '多数酶是蛋白质。' + REFERENCE)


def failed(name, **_kwargs):
    return ToolResult(content='42') if name == 'exec' else ToolResult(content='Search failed.', success=False)


SEARCHED = {'type': 'tool_result', 'content': '第 6 章讲酶。', 'metadata': {'tool_name': 'web_search'}}


@pytest.mark.parametrize('case', ['first message', 'later message', 'book in the request'])
async def test_a_quiz_names_no_book_that_nobody_opened(monkeypatch, tmp_path, case):
    looks = [('web_search', {'query': '酶'})]
    model, stream, result = await make(
        monkeypatch, tmp_path, looks, '``FINISH``\n' + BOOK, PLAN, [('exec', {'code': 'print(6 * 7)'})], with_reference(1), with_reference(2), results=failed,
        request='按《莱宁格生物化学原理（第八版）》第 6 章出 2 道题' if case == 'book in the request' else '酶',
        before=[{'events': []}, {'events': [{**SEARCHED, 'metadata': {'tool_name': 'reason'}}]}] if case == 'later message' else ())
    assert '只写你在本轮**真正打开过**的资料' in model.system(0)
    # The learner reads the preface while it is written, so it gets a note.
    assert shown(stream).count('这次没有核对过') == 1 == result['response'].count('这次没有核对过')
    # Neither the plan nor the questions take the preface over.
    assert not any('为参考' in json.dumps(request, ensure_ascii=False) for request in model.requests[2:])
    pairs = [row['qa_pair'] for row in result['summary']['results']]
    assert [pair['explanation'] for pair in pairs] == ['多数酶是蛋白质。'] * 2


@pytest.mark.parametrize('case', ['found', 'given', 'pasted', 'read before', 'honest'])
async def test_a_source_that_was_opened_keeps_its_name(monkeypatch, tmp_path, case):
    looks = [[('web_search', {'query': '酶'})]] if case == 'found' else []
    preface = '``FINISH``\n' + (BOOK if case != 'honest' else '这些题没有查资料，由模型凭自己的知识出，围绕《红楼梦》。')
    _, stream, result = await make(
        monkeypatch, tmp_path, *looks, preface, PLAN, with_reference(1), with_reference(2),
        results=lambda _name, **_kwargs: ToolResult(content='第 6 章讲酶。', sources=[{'type': 'web', 'title': '第 6 章'}]),
        sources={'at-1': '第 6 章 酶是蛋白质。'} if case == 'given' else None,
        request='根据这段出 2 道题：' + '第 6 章 酶是蛋白质，能加快反应。' * 4 if case == 'pasted' else '酶',
        before=[{'events': [SEARCHED]}] if case == 'read before' else ())
    assert '这次没有核对过' not in shown(stream) + result['response']
    kept = REFERENCE in result['summary']['results'][0]['qa_pair']['explanation']
    assert kept == (case != 'honest')


async def test_a_model_without_tool_calls_is_not_told_about_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(quiz, 'can_use_native_tool_calling', lambda **_kwargs: False)
    model, _, _ = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), kbs=['生化'])
    for number in (0, 2):
        assert 'tools' not in model.requests[number]
        assert '`web_search`' not in model.system(number) and '- 无' in model.system(number)


# --- the learner's own files -------------------------------------------------


def plan(*rows):
    return '``PLAN``\n' + json.dumps({'analysis': '', 'templates': [
        {'question_id': f'q_{number}', 'topic': topic, 'question_type': 'choice', 'difficulty': 'easy', **more}
        for number, (topic, more) in enumerate(rows, 1)]}, ensure_ascii=False)


async def test_a_long_handout_is_not_sent_with_every_question(monkeypatch, tmp_path):
    seen = {}

    def planned(request):
        # A plan names passages by the numbers that it was shown.
        text = request['messages'][1]['content']
        seen['number'] = int(re.search(r'\[(\d+)\] 第 41 页', text).group(1))
        return plan(('酶的最适温度', {'passages': [seen['number']]}), ('酶7号在哪一步起作用', {}))
    model, _, result = await make(monkeypatch, tmp_path, FOUND, planned, question(1), question(2), sources={'at-1': HANDOUT})
    assert result['summary']['completed'] == 2 and len(HANDOUT) > 25_000
    # The first step looks around, from the first page to the last. The one that plans has read all of them.
    assert '《讲义.pdf》' in model.user(0) and '第 1 页' in model.user(0) and '第 60 页' in model.user(0)
    assert len(model.user(0)) < 32_000 and '从头到尾读完' in model.user(0)
    assert all(f'第 {page} 种酶叫作酶{page}号' in model.user(1) and f'最适温度是 {page + 20} 度' in model.user(1) for page in range(1, 61))
    # A question gets the passage that the plan had in mind, or the ones that speak of its topic.
    assert '### 《讲义.pdf》第 41 页' in model.user(2) and '最适温度是 61 度' in model.user(2)
    assert '### 《讲义.pdf》第 7 页' in model.user(3) and '最适温度是 27 度' in model.user(3) and '最适温度是 61 度' not in model.user(3)
    assert max(len(model.user(2)), len(model.user(3))) < 12_000
    assert '写明依据出自哪份资料的哪一页' in model.user(2)


async def test_a_model_with_a_small_window_reads_the_handout_in_parts(monkeypatch, tmp_path):
    read = []

    def notes(request):
        read.append(request['messages'][1]['content'])
        number = re.search(r'\[(\d+)\] 第 (\d+) 页', read[-1])
        return f'``FINISH``\n[{number[1]}] 第 {number[2]} 页：第 {len(read)} 份笔记'

    def planned(request):
        text = request['messages'][1]['content']
        number = int(re.search(r'\[(\d+)\] 第 \d+ 页：第 2 份笔记', text).group(1))
        return plan(('最适温度', {'passages': [number]}), ('酶7号在哪一步起作用', {}))
    model, stream, result = await make(monkeypatch, tmp_path, FOUND, notes, notes, planned, question(1), question(2),
                                       sources={'at-1': HANDOUT}, window=32_000)
    assert result['summary']['completed'] == 2 and len(read) == 2
    assert all(any(f'第 {page} 种酶叫作酶{page}号' in part for part in read) for page in range(1, 61))
    assert '第 1 份笔记' in model.user(3) and '第 2 份笔记' in model.user(3) and len(model.user(3)) < 6_000
    second = re.search(r'\[\d+\] 第 (\d+) 页', read[1])[1]
    assert f'### 《讲义.pdf》第 {second} 页' in model.user(4)
    # The page shows what the time goes into, and then that it is over.
    states = [event.metadata['call_state'] for event in stream._history if (event.metadata or {}).get('trace_kind') == 'materials_reading']
    assert states[0] == 'running' and states[-1] == 'complete'


async def test_a_short_handout_is_the_beginning_of_every_question(monkeypatch, tmp_path):
    text = '酶是蛋白质。' * 50
    model, _, _ = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), sources={'at-1': text})
    assert [model.user(number).count(text) for number in range(4)] == [1, 1, 1, 1]
    # Everything is there: nothing to look up, nothing to number.
    assert 'read_source' not in model.tools(0) and '"passages"' not in model.user(1) and '从头到尾读完' not in model.user(0)
    alike = next(at for at, (one, other) in enumerate(zip(model.user(2), model.user(3))) if one != other)
    assert model.user(2).index(text) + len(text) < alike


async def test_a_paper_is_followed_question_by_question(monkeypatch, tmp_path):
    paper = '1. 酶的本质是？ A 蛋白质 B 糖\n2. 酶加快反应的原因是？ A 降低活化能 B 升高温度'
    # Two questions, although up to ten were allowed, and nothing is looked up first.
    model, _, result = await make(monkeypatch, tmp_path, plan(('仿第 1 题：酶的本质', {}), ('仿第 2 题：活化能', {})), question(1), question(2),
                                  sources={'at-1': paper}, count=10, imitate=True)
    assert result['summary']['completed'] == 2 and len(model.requests) == 3
    assert all(paper in model.user(number) for number in range(3))
    assert '最多 10 个' in model.user(0) and '不要**照抄原题' in model.user(1) and '恰好输出' not in model.system(0) + model.user(0)


async def test_the_row_of_the_plan_holds_the_plan(monkeypatch, tmp_path):
    """It began with how the model works out the JSON that the program wants."""
    reply = '第一行要用两个反引号包裹 PLAN。', plan(('仿第 1 题：酶的本质', {}))
    _, stream, _ = await make(monkeypatch, tmp_path, reply, question(1), sources={'at-1': '1. 酶的本质是？'}, count=10, imitate=True)
    said = [event.content for event in stream._history if event.type.value == 'thinking' and event.metadata.get('trace_role') == 'plan']
    assert len(said) == 1 and '1. 仿第 1 题：酶的本质' in said[0]


async def test_a_paper_with_more_questions_than_allowed_is_said_to_have_them(monkeypatch, tmp_path):
    """A paper of twelve questions came back as ten, and nothing on the page said so."""
    paper, one = '\n'.join(f'{number}. 酶的本质是？' for number in range(1, 13)), plan(('仿第 1 题：酶的本质', {}))
    for in_paper, count, said in ((12, 1, True), (12, 10, False), (1, 1, False), ('"十二"', 1, False)):
        reply = one.replace('{"analysis"', f'{{"in_paper": {in_paper}, "analysis"')
        assert reply != one
        _, stream, _ = await make(monkeypatch, tmp_path, reply, question(1), sources={'at-1': paper}, count=count, imitate=True)
        assert ('试卷共有 12 道题，这次仿写了前 1 道' in shown(stream)) is said, (in_paper, count)


async def test_who_asks_for_more_questions_than_one_request_makes_is_told_so(monkeypatch, tmp_path):
    monkeypatch.setattr(quiz, '_MOST_QUESTIONS', 2)
    for request, count, said in (('出 3 道关于酶的单选题', 2, True), ('make 30 multiple-choice questions', 2, True),
                                 ('出 2 道关于酶的题', 2, False), ('第 3 题没懂，再出两道', 2, False)):
        _, stream, _ = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), count=count, request=request)
        assert ('一次最多出 2 道题，所以这次先出 2 道。' in shown(stream)) is said, request


async def test_photos_of_a_paper_are_followed_too(monkeypatch, tmp_path):
    """Nobody has read them before: the plan is the first that sees them."""
    photo = Attachment(type='image', id='1', filename='试卷.png', mime_type='image/png', base64='AA==')
    monkeypatch.setattr('deeptutor.learning.workspace_visuals.assert_visual_model', lambda **_: None)
    model, _, result = await make(monkeypatch, tmp_path, plan(('仿第 1 题：酶的本质', {})), question(1), count=10, imitate=True, pictures=[photo])
    assert result['summary']['completed'] == 1 and len(model.requests) == 2
    for number, rule in enumerate(('仿照用户的试卷', '不要**照抄原题')):
        words, *seen = model.user(number)
        assert rule in words['text'] and [part['type'] for part in seen] == ['image_url']


async def test_questions_of_the_conversation_are_followed_without_a_paper(monkeypatch, tmp_path):
    before = 'User: 1. 酶的本质是？ A 蛋白质 B 糖\nAssistant: 选 A。'
    model, _, result = await make(monkeypatch, tmp_path, plan(('仿第 1 题：酶的本质', {})), question(1), count=10, imitate=True, conversation_context=before)
    assert result['summary']['completed'] == 1
    assert before in model.user(0) and '之前对话里的题目' in model.user(0) and before in model.user(1)
    # With a paper the conversation is not needed to know what to follow.
    model, _, _ = await make(monkeypatch, tmp_path, plan(('仿第 1 题：酶的本质', {})), question(1), count=10, imitate=True, conversation_context=before,
                             sources={'at-1': '1. 酶的本质是？'})
    assert before not in model.user(0)


async def test_with_nothing_to_follow_nothing_is_written(monkeypatch, tmp_path):
    nothing = '``PLAN``\n{"analysis": "没有试卷", "templates": []}'
    model, stream, result = await make(monkeypatch, tmp_path, nothing, count=10, imitate=True)
    assert result == {} and len(model.requests) == 1 and not shown(stream)
    # In every other quiz an empty plan is a mistake that the model corrects.
    model, _, result = await make(monkeypatch, tmp_path, FOUND, nothing, PLAN, question(1), question(2))
    assert result['summary']['completed'] == 2 and len(model.requests) == 5


async def test_questions_that_were_asked_before_are_not_asked_again(monkeypatch, tmp_path):
    before = [quiz.QuizHistoryEntry(text, 'choice', 'A') for text in ('酶的本质是下面哪一种？', '线粒体的\n内膜有什么特点？')]
    model, _, _ = await make(monkeypatch, tmp_path, FOUND, plan(('酶的本质', {}), ('底物浓度', {})), question(1), question(2), quiz_history=before)
    assert '- 酶的本质是下面哪一种？\n- 线粒体的 内膜有什么特点？' in model.user(1)
    assert '- 酶的本质是下面哪一种？' in model.user(2) and '线粒体' not in model.user(2)  # Only what is alike.
    assert '已经出过的相近题目' not in model.user(3)
    # One more set after the same paper: the plan is the same, the questions are new.
    model, _, _ = await make(monkeypatch, tmp_path, plan(('仿第 1 题：酶的本质', {})), question(1), imitate=True, sources={'at-1': '1. 酶的本质是？'},
                             quiz_history=before)
    assert '已经出过的题' not in model.user(0) and '- 酶的本质是下面哪一种？' in model.user(1)


async def test_the_words_of_the_request_are_enough_to_follow_a_paper(monkeypatch, tmp_path):
    """The learner attached it and wrote "仿照这份试卷出两道", without a look at the settings."""
    paper = '1. 酶的本质是？ A 蛋白质 B 糖\n2. 酶加快反应的原因是？ A 降低活化能 B 升高温度'
    model, _, _ = await make(monkeypatch, tmp_path, FOUND, plan(('仿第 2 题：活化能', {}), ('酶的专一性', {})), question(1), question(2),
                             sources={'at-1': paper})
    assert '请求是仿照它出题时' in model.user(1)
    assert ['不要**照抄原题' in model.user(number) for number in (2, 3)] == [True, False]


async def test_what_could_not_be_read_is_said_once(monkeypatch, tmp_path):
    model, stream, result = await make(monkeypatch, tmp_path, FOUND, PLAN, question(1), question(2), sources={'at-1': HANDOUT, 'at-2': ''})
    assert '没有读出文字' in model.user(0) and '没有读出文字' in model.user(1)
    assert shown(stream).count('没能读出来') == 1 and '文件有密码' in shown(stream)
    assert result['summary']['completed'] == 2


@pytest.mark.parametrize('written,numbers', [([3, 4], (3, 4)), ('3, 4', (3, 4)), ('[3]', (3,)), (3, (3,)), (['[3]', 3], (3,)), (None, ()), ('无', ())])
async def test_a_plan_may_write_its_passages_in_many_ways(written, numbers):
    assert quiz._passage_numbers(written) == numbers


_run_async_tests(globals())
