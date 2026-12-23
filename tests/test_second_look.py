"""A finished question is read once more before a learner is judged by its answer (ADR 0095).

The replies are scripted. What real models find is written down in the ADR.
"""
import asyncio
import functools
import inspect
import json
from types import SimpleNamespace as NS

import pytest

from deeptutor.agents._shared.turn_sources import TurnSource, TurnSources
from deeptutor.agents.question import pipeline as quiz
from deeptutor.agents.question.in_order import InOrder
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.utils.second_look import look_again
from tests.test_quiz_lookups import FOUND, LLM, PLAN, question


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


CHOICE = {
    'question_type': 'choice', 'question': '纵轴截距不变、横轴截距的绝对值变小，是哪一种抑制？',
    'options': {'A': '竞争性抑制，表观 Km 减小', 'B': '反竞争性抑制，表观 Km 增大', 'C': '非竞争性抑制', 'D': '不可逆抑制'},
    'correct_answer': 'A', 'explanation': '横轴截距等于 −Km，纵轴截距等于 1/Vmax。',
}
WRITTEN = {
    'question_type': 'written', 'question': '请以别构酶（例如血红蛋白）为例说明协同效应。', 'options': None,
    'correct_answer': 'DNA 连接酶在大肠杆菌里消耗 ATP。', 'explanation': '大肠杆菌的连接酶消耗 ATP，真核的也消耗 ATP。',
}
CLAIM = {
    'question_type': 'concept', 'question': '加入更多的酶，平衡常数就会增大。', 'options': None, 'correct_answer': 'false',
    'explanation': '酶改变反应的自由能变，不改变平衡常数。',
}


def verdict(own='A', *mistakes):
    return json.dumps({'own_answer': own, 'mistakes': [
        {'words': words, 'should_be': should_be, 'why': '教科书是这样写的。'} for words, should_be in mistakes]}, ensure_ascii=False)


async def look(asked, reply, language='zh', material=''):
    seen = []

    async def ask(system, user):
        seen.append((system, user))
        if isinstance(reply, Exception):
            raise reply
        return reply
    result = await look_again(asked, ask=ask, language=language, material=material)
    assert len(seen) == 1
    return result, seen[0]


async def test_a_mistake_is_corrected_where_it_stands():
    result, _ = await look(CHOICE, verdict('A', ('横轴截距等于 −Km', '横轴截距等于 −1/Km'), ('表观 Km 减小', '表观 Km 增大')))
    assert result.read and result.corrected == 2 and not result.open_points and not result.disputed
    assert result.question['explanation'] == '横轴截距等于 −1/Km，纵轴截距等于 1/Vmax。'
    assert result.question['options'] == {**CHOICE['options'], 'A': '竞争性抑制，表观 Km 增大'}
    assert (CHOICE['options']['A'], result.question['question']) == ('竞争性抑制，表观 Km 减小', CHOICE['question'])

    result, _ = await look(WRITTEN, verdict('……', ('别构酶（例如血红蛋白）', '别构蛋白（例如血红蛋白）'), ('在大肠杆菌里消耗 ATP', '在大肠杆菌里消耗 NAD⁺')))
    assert result.question['question'] == '请以别构蛋白（例如血红蛋白）为例说明协同效应。'
    assert result.question['correct_answer'] == 'DNA 连接酶在大肠杆菌里消耗 NAD⁺。' and result.corrected == 2


async def test_what_is_wrong_on_purpose_stays_wrong():
    result, _ = await look(CHOICE, verdict('A', ('反竞争性抑制，表观 Km 增大', '反竞争性抑制，表观 Km 减小')))
    assert (result.question, result.corrected, result.open_points) == (CHOICE, 0, ())
    result, _ = await look(CLAIM, verdict('false', ('平衡常数就会增大', '平衡常数不变'), ('改变反应的自由能变', '不改变反应的自由能变')))
    assert result.question['question'] == CLAIM['question'] and result.corrected == 1
    assert result.question['explanation'] == '酶不改变反应的自由能变，不改变平衡常数。'


@pytest.mark.parametrize(('asked', 'own', 'said'), [
    (CHOICE, 'B', 'B，参考答案却是 A'), (CHOICE, 'AC', 'AC，参考答案却是 A'), (CHOICE, 'A、C', 'AC，参考答案却是 A'),
    (CHOICE, 'NONE', '没有一个选项正确，参考答案却是 A'), (CLAIM, 'true', 'true，参考答案却是 false'), (CLAIM, True, 'true，参考答案却是 false')])
async def test_another_answer_puts_the_question_in_dispute(asked, own, said):
    result, _ = await look(asked, verdict(own))
    assert result.disputed and len(result.open_points) == 1 and said in result.open_points[0]
    assert result.question == asked, 'who is right is not for the reader to decide'


@pytest.mark.parametrize(('asked', 'own'), [
    (CHOICE, 'A'), (CHOICE, 'A. 竞争性抑制'), (CHOICE, 'UNKNOWN'), (CHOICE, '缺少资料'), (CHOICE, None), (CLAIM, 'False'), (CLAIM, False), (CLAIM, 'UNKNOWN'),
    (WRITTEN, '协同效应是……')])
async def test_the_same_answer_or_none_is_no_dispute(asked, own):
    result, _ = await look(asked, verdict(own))
    assert result.read and not result.disputed and not result.open_points and result.question == asked


async def test_the_key_itself_is_only_changed_by_a_dispute():
    result, _ = await look(CLAIM, verdict('false', ('参考答案：false', '参考答案：true'), ('false', 'true')))
    assert (result.question, result.corrected, result.open_points) == (CLAIM, 0, ())


async def test_what_cannot_be_corrected_in_place_is_named():
    result, _ = await look(WRITTEN, verdict('……', ('消耗 ATP', '消耗 NAD⁺'), ('原文里没有的话', '别的话'), ('别构酶', '')))
    assert result.question == WRITTEN and result.corrected == 0
    assert [point.split('”')[0] for point in result.open_points] == ['“消耗 ATP', '“原文里没有的话', '“别构酶']


async def test_one_place_is_corrected_once():
    result, _ = await look(CHOICE, verdict('A', ('横轴截距等于 −Km，', '横轴截距等于 −1/Km，'), ('等于 −Km', '等于 −1/Km')))
    assert result.corrected == 1 and not result.open_points
    assert result.question['explanation'] == '横轴截距等于 −1/Km，纵轴截距等于 1/Vmax。'


@pytest.mark.parametrize('reply', ['这道题没有问题。', '', '[]', '{"own_answer": "B"}', '{"own_answer": "B", "mistakes": "无"}', TimeoutError(), RuntimeError('refused')])
async def test_without_a_usable_reply_the_question_stays_as_it_was(reply):
    result, _ = await look(CHOICE, reply)
    assert (result.question, result.read, result.disputed, result.open_points) == (CHOICE, False, False, ())


async def test_formulas_survive_the_way_back():
    asked = {**CLAIM, 'explanation': r'斜率 $K_{\max}^{app}/V_{\max}$ 增大，$\text{速率}$ 不变。'}
    broken = r'{"own_answer": "false", "mistakes": [{"words": "斜率 $K_{\max}^{app}/V_{\max}$ 增大", "should_be": "斜率 $K_m^{app}/V_{\max}$ 增大", "why": "$\text{表观}$"}]}'
    result, _ = await look(asked, broken)
    assert result.question['explanation'] == r'斜率 $K_m^{app}/V_{\max}$ 增大，$\text{速率}$ 不变。'


async def test_the_reader_sees_the_question_and_its_material_and_nothing_else():
    result, (system, user) = await look(CHOICE, verdict(), material='讲义第 3 页：……')
    assert user.startswith('# 出题时用的资料\n\n讲义第 3 页') and '题型：单项选择题' in user and 'B. 反竞争性抑制，表观 Km 增大' in user and '参考答案：A' in user
    assert '以资料为准' in system and '错误的选项' in system
    _, (system, user) = await look(CLAIM, verdict('false'), language='en')
    assert system.startswith('You check questions.') and 'Type: true or false' in user and 'material the question' not in user


# -- in the quiz ------------------------------------------------------------------

class Model:
    """Writes with the scripted replies; ``reader`` answers a second look, ``rewrites`` a request to write anew."""

    def __init__(self, replies, reader, rewrites):
        self.replies, self.reader, self.rewrites, self.looks, self.log = list(replies), reader, list(rewrites), [], []
        self.chat = NS(completions=NS(create=self.create))

    async def create(self, **request):
        system, user = (message['content'] for message in request['messages'][:2])
        if system.startswith('你是审题老师'):
            self.looks.append(user)
            number = len(self.looks)
            self.log.append(f'look {number}')
            reply = await self.reader(number, user)
            self.log.append(f'looked {number}')
        elif system.startswith('你来修复'):
            self.log.append('rewrite')
            assert '另一位老师' in user and '参考答案却是 A' in user
            reply = self.rewrites.pop(0)
        else:
            self.log.append('write')
            reply = self.replies.pop(0)

        async def chunks():
            yield NS(choices=[NS(delta=NS(content=reply, tool_calls=None), finish_reason='stop')], usage=None)
        return chunks()


async def run(monkeypatch, reader, *rewrites, sources=None):
    model, stream = Model((FOUND, PLAN, question(1), question(2)), reader, rewrites), StreamBus()

    async def client(_config):
        return model
    monkeypatch.setattr(quiz, 'get_llm_config', lambda: LLM)
    monkeypatch.setattr(quiz, 'build_openai_client_async', client)
    pipeline = quiz.QuestionPipeline(language='zh')
    result = await pipeline.run(context=UnifiedContext(session_id='s', user_message='酶', language='zh'), user_message='酶',
                                num_questions=2, stream=stream, sources=sources)
    return model, stream, result


def shown(stream):
    return [event.metadata['qa_pair'] for event in stream._history if event.metadata.get('qa_pair')]


def rows(stream):
    """What the activity list says about each second look; the page names the row by its role and number."""
    looks = [event for event in stream._history if event.type.value == 'thinking' and event.metadata.get('trace_role') == 'quiz_check']
    assert all(look.metadata['label'] == f'核对第 {look.metadata["question_index"] + 1} 题' for look in looks)
    return [look.content for look in looks]


async def test_questions_are_read_beside_the_writing_and_shown_in_order(monkeypatch):
    second_is_done = asyncio.Event()

    async def reader(number, user):
        if number == 1:
            await asyncio.wait_for(second_is_done.wait(), 5)
        else:
            asyncio.get_running_loop().call_later(0.05, second_is_done.set)
        return verdict('A', ('多数酶是蛋白质', f'绝大多数酶是蛋白质（{number}）'))
    model, stream, result = await run(monkeypatch, reader)
    assert model.log[:4] == ['write'] * 4 and model.log[-2:] == ['looked 2', 'looked 1'], 'no question waits for the look at another'
    assert [pair['explanation'] for pair in shown(stream)] == ['绝大多数酶是蛋白质（1）。', '绝大多数酶是蛋白质（2）。']
    assert [row['qa_pair']['explanation'] for row in result['summary']['results']] == ['绝大多数酶是蛋白质（1）。', '绝大多数酶是蛋白质（2）。']
    assert rows(stream) == ['改正了 1 处。'] * 2, 'and nothing of the answer before the learner has given one'


async def test_a_disputed_question_is_written_anew_and_read_again(monkeypatch):
    async def reader(number, user):
        return verdict('B' if '第 1 题：酶的本质是' in user else 'A')
    model, stream, _ = await run(monkeypatch, reader, question(1).replace('酶的本质是', '多数酶的本质是'))
    assert model.log.count('rewrite') == 1 and len(model.looks) == 3
    assert [pair['question'] for pair in shown(stream)] == ['第 1 题：多数酶的本质是？', '第 2 题：酶的本质是？']
    assert sorted(rows(stream)) == ['没有发现错误。', '答案有疑问，已经改写了这道题。']


@pytest.mark.parametrize('rewritten', [question(1), '改不了。'])
async def test_a_question_that_stays_in_dispute_is_left_out(monkeypatch, rewritten):
    async def reader(number, user):
        return verdict('B' if '第 1 题' in user else 'A')
    _, stream, result = await run(monkeypatch, reader, rewritten)
    assert [pair['question'] for pair in shown(stream)] == ['第 2 题：酶的本质是？'] and result['summary']['completed'] == 1
    assert '有 1 道题没能正确生成' in ''.join(event.content for event in stream._history if event.type.value == 'content')


async def test_a_look_that_fails_costs_no_question(monkeypatch):
    async def reader(number, user):
        raise ValueError('the provider refuses')
    _, stream, _ = await run(monkeypatch, reader)
    assert [pair['explanation'] for pair in shown(stream)] == ['多数酶是蛋白质。'] * 2
    assert rows(stream) == ['这次没能核对，题目按原样给出。'] * 2


async def test_a_look_that_hangs_ends(monkeypatch):
    async def reader(number, user):
        await asyncio.sleep(30)
    monkeypatch.setattr(quiz, '_SECOND_LOOK_S', 0.05)
    _, stream, _ = await run(monkeypatch, reader)
    assert len(shown(stream)) == 2


async def test_the_material_of_the_question_goes_with_it(monkeypatch):
    async def reader(number, user):
        return verdict()
    model, _, _ = await run(monkeypatch, reader, sources=TurnSources([TurnSource('a', '讲义.pdf', '--- Page 1 ---\n酶是蛋白质。讲义里只有这一句。')], request='酶', language='zh'))
    assert all('讲义里只有这一句' in user and user.index('讲义里只有这一句') < user.index('# 要核对的题') for user in model.looks)


# -- one after another ------------------------------------------------------------

async def test_a_stop_ends_the_work_under_way():
    began, ended, handed = asyncio.Event(), [], []

    async def work():
        began.set()
        try:
            await asyncio.sleep(30)
        finally:
            ended.append(True)

    async def turn():
        async with InOrder() as line:
            line.add(work, lambda result: handed.append(result))
            line.add(work, lambda result: handed.append(result))
            await asyncio.sleep(30)
    task = asyncio.create_task(turn())
    await began.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ended and not handed


async def test_what_was_finished_is_handed_over_before_a_failure():
    handed = []

    async def hand_over(result):
        handed.append(result)

    async def work(value, seconds):
        await asyncio.sleep(seconds)
        return value
    with pytest.raises(ValueError):
        async with InOrder() as line:
            line.add(functools.partial(work, 1, 0.05), hand_over)
            line.add(functools.partial(work, 2, 0), hand_over)
            raise ValueError('the next question could not be written')
    assert handed == [1, 2]


_run_async_tests(globals())
