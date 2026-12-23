"""A quiz or a report survives the ways in which models miss its reply form.

A scripted model answers through the real loop, parser and report writer.
"""
import asyncio
import base64
import functools
import inspect
import json
import re
import sys
from types import SimpleNamespace as NS

import pytest

from deeptutor.agents.question import capability as quiz_capability
from deeptutor.agents.question import pipeline as quiz
from deeptutor.agents.question.plan_contract import QuizGenerationError, QuizPlanningError
from deeptutor.agents.research import pipeline as research
from deeptutor.agents.research.data_structures import DynamicTopicQueue
from deeptutor.agents.research.request_config import (
    DeepResearchRequestConfig,
    build_research_execution_policy,
)
from deeptutor.agents.research.utils.citation_manager import CitationManager
from deeptutor.agents.research.utils.citation_markers import tidy_markers
from deeptutor.agents.research.utils.readings import Reading
from deeptutor.core.context import Attachment, UnifiedContext
from deeptutor.core.tool_protocol import ToolResult
from deeptutor.runtime.agentic import LABEL_UNKNOWN, LabeledStepResult
from deeptutor.runtime.agentic.labels import classify_label
from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.services.llm import turn_recovery


def _run_async_tests(names):
    """The release test runner has plain pytest without an asyncio plugin."""

    def runner(test):
        @functools.wraps(test)
        def run(*args, **kwargs):
            return asyncio.run(test(*args, **kwargs))

        return run

    for name, test in list(names.items()):
        if name.startswith("test_") and inspect.iscoroutinefunction(test):
            names[name] = runner(test)

LLM = NS(binding='openai', model='gpt-x', api_key='k', base_url='u', api_version=None, extra_headers={},
         reasoning_effort=None, max_output_tokens=None)


class ProviderError(Exception):
    def __init__(self, status):
        super().__init__(f'Error code: {status} - refused')
        self.status_code = status


class Model:
    """Answers each call with the next reply; an exception is raised, a callable is asked."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []
        self.chat = NS(completions=NS(create=self.create))

    async def create(self, **request):
        self.requests.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if callable(reply):
            reply = reply(request)
        if isinstance(reply, Exception):
            raise reply
        text, finish = reply if isinstance(reply, tuple) else (reply, 'stop')

        async def chunks():
            for start in range(0, len(text), 30):
                yield NS(choices=[NS(delta=NS(content=text[start:start + 30], tool_calls=None), finish_reason=None)], usage=None)
            yield NS(choices=[NS(delta=NS(content=None, tool_calls=None), finish_reason=finish)], usage=None)
        return chunks()


class Registry:
    def __init__(self, **results):
        self.results = results

    def get(self, name):
        return self.results.get(name)

    def get_enabled(self, names):
        return [name for name in names if name in self.results]

    def names(self):
        return list(self.results)

    def build_openai_schemas(self, names):
        return [{'type': 'function', 'function': {'name': name, 'parameters': {}}} for name in names]

    def build_prompt_text(self, names, **_kwargs):
        return '\n'.join(names)

    async def execute(self, name, **_kwargs):
        return self.results[name]


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(turn_recovery.asyncio, 'sleep', sleep)
    for module in (quiz, research):
        monkeypatch.setattr(module, 'get_llm_config', lambda: LLM)
        monkeypatch.setattr(module, 'get_tool_registry', Registry)
    return waits


def quiz_pipeline():
    return quiz.QuestionPipeline(language='zh')


def template(kind='choice', number=1):
    return quiz.QuizTemplate(question_id=f'q_{number}', topic='酶', question_type=kind, difficulty='easy')


def question(**changes):
    return {'question_type': 'choice', 'question': '酶的本质是？', 'options': {'A': '蛋白质', 'B': '糖', 'C': '脂', 'D': '盐'},
            'correct_answer': 'A', 'explanation': '多数酶是蛋白质。', **changes}


def text_of(stream):
    return ''.join(event.content for event in stream._history if event.type.value == 'content')


async def generate(*replies, kind='choice'):
    model, stream = Model(*replies), StreamBus()
    pair = await quiz_pipeline()._quiz_one(
        template=template(kind), question_number=1, total_questions=1, exploration_trace='', plan=quiz.QuizPlan(analysis='', templates=[template(kind)]),
        user_message='酶', previous_pairs=[], image_attachments=[], context=UnifiedContext(session_id='s', user_message='酶'), stream=stream, client=model)
    return pair, model


BODY = json.dumps(question(), ensure_ascii=False)


@pytest.mark.parametrize('reply', ['``FINISH``\n' + BODY, BODY, '```json\n' + BODY + '\n```', '**FINISH**\n' + BODY, '题目如下：' + BODY])
async def test_a_finished_question_is_taken_the_first_time(reply):
    pair, model = await generate(reply)
    assert (pair.question, pair.correct_answer, len(model.requests)) == ('酶的本质是？', 'A', 1)


@pytest.mark.parametrize('answer', ['A', 'a', '(A)', 'A. 蛋白质', '选项 A', '答案：A', '蛋白质'])
async def test_the_letter_of_a_choice_answer_is_found(answer):
    pair, _ = await generate('``FINISH``\n' + json.dumps(question(correct_answer=answer), ensure_ascii=False))
    assert pair.correct_answer == 'A'


@pytest.mark.parametrize('options', [['A. 蛋白质', 'B. 糖', 'C. 脂', 'D. 盐'], [{'key': 'A', 'text': '蛋白质'}, {'key': 'B', 'text': '糖'}, {'key': 'C', 'text': '脂'}, {'key': 'D', 'text': '盐'}]])
async def test_options_may_come_as_a_list(options):
    pair, model = await generate('``FINISH``\n' + json.dumps(question(options=options), ensure_ascii=False))
    assert pair.options == {'A': '蛋白质', 'B': '糖', 'C': '脂', 'D': '盐'} and len(model.requests) == 1


@pytest.mark.parametrize('written, shown', [
    ('酶的本质是？\n\nA. 蛋白质\nB. 糖\nC. 脂\nD. 盐', '酶的本质是？'),
    ('酶的本质是？ A、蛋白质； B、糖； C、脂； D、盐。', '酶的本质是？'),
    # Other statements belong to the question: the choices speak about them.
    ('下列说法：A. 酶都是蛋白质 B. 酶能重复使用。正确的是？', '下列说法：A. 酶都是蛋白质 B. 酶能重复使用。正确的是？')])
async def test_choices_written_below_the_question_too_are_shown_once(written, shown):
    pair, _ = await generate('``FINISH``\n' + json.dumps(question(question=written), ensure_ascii=False))
    assert pair.question == shown and pair.options == {'A': '蛋白质', 'B': '糖', 'C': '脂', 'D': '盐'}


@pytest.mark.parametrize('blank', ['____', '__', '\\_\\_\\_', '（　　）', '(    )', '$\\underline{\\hspace{2cm}}$'])
async def test_a_blank_is_recognised_however_it_is_drawn(blank):
    body = question(question_type='fill_in_blank', question=f'酶的本质是{blank}。', options=None, correct_answer='蛋白质')
    pair, _ = await generate('``FINISH``\n' + json.dumps(body, ensure_ascii=False), kind='fill_in_blank')
    assert pair.question == '酶的本质是____。'


async def run_quiz(monkeypatch, *pairs):
    pipeline, stream, pairs = quiz_pipeline(), StreamBus(), iter(pairs)

    async def one(**_kwargs):
        return next(pairs)
    monkeypatch.setattr(pipeline, '_quiz_one', one)
    result = await pipeline.run(context=UnifiedContext(session_id='s', user_message='酶'), stream=stream, user_message='酶', num_questions=2,
                                templates_override=[template(number=1), template(number=2)])
    return result, stream


def pair(body, issues=()):
    return quiz.QuizPair(question_id='q', question=body['question'], question_type='choice', correct_answer=body['correct_answer'],
                         explanation='', options=body['options'], topic='酶', difficulty='easy', metadata={'issues': list(issues)})


@pytest.mark.parametrize('broken', [question(question=''), question(correct_answer=''), question(correct_answer='Z'), question(options={'A': '一'})])
async def test_a_question_nobody_can_answer_is_left_out(monkeypatch, broken):
    issues = ['missing_question'] * (not broken['question']) + ['missing_correct_answer'] * (not broken['correct_answer'])
    result, _ = await run_quiz(monkeypatch, pair(broken, issues), pair(question()))
    assert [item['qa_pair']['question'] for item in result['summary']['results']] == ['酶的本质是？']
    assert (result['summary']['success'], result['summary']['failed']) == (False, 1)
    assert '1' in result['response'] and 'N/A' not in result['response'] and 'Generation failed' not in result['response']


async def test_a_quiz_without_one_usable_question_says_so(monkeypatch):
    broken = pair(question(question=''), ['missing_question'])
    with pytest.raises(QuizGenerationError) as failure:
        await run_quiz(monkeypatch, broken, broken)
    assert re.search('[一-鿿]', str(failure.value))


@pytest.mark.parametrize('pipeline,own', [(quiz_pipeline, QuizPlanningError('题目没有写成。')),
                                          (lambda: report_pipeline(), research.IncompleteReportError('报告没有写完。'))])
async def test_only_text_written_for_the_learner_reaches_the_answer(pipeline, own):
    stream = StreamBus()
    await pipeline()._emit_visible_failure(stream, ProviderError(500))
    assert not stream._history  # the orchestrator reports it, and may still retry
    await pipeline()._emit_visible_failure(stream, own)
    assert str(own) in text_of(stream)
    assert text_of(stream).startswith('\n\n')  # never glued to what stood there before


def attached(**files):
    """What the turn knows of the files of a message: name=text, or name=None when nobody could read it."""
    rows = [{'id': f'at-{name}', 'name': f'{name}.pdf', 'age': 0, 'note': '' if text else 'could not be read: EOF marker'}
            for name, text in files.items()]
    return {'source_entries': rows, 'source_index': {f'at-{name}': text for name, text in files.items() if text}}


async def ask_for_a_quiz(monkeypatch, tmp_path, config, message, metadata, made={'response': '题目'}, **more):
    monkeypatch.setattr('deeptutor.services.llm.config.get_llm_config', lambda: LLM)
    monkeypatch.setattr('deeptutor.services.config.load_config_with_main', lambda _name: {})
    asked = []

    async def run(self, **kwargs):
        asked.append(kwargs)
        return made
    monkeypatch.setattr(quiz.QuestionPipeline, 'run', run)
    stream = StreamBus()
    context = UnifiedContext(session_id='s', user_message=message, language='zh', config_overrides=config, metadata=metadata,
                             runtime=NS(workspace=NS(output_dir=str(tmp_path), temp_dir=str(tmp_path))), **more)
    await quiz_capability.DeepQuestionCapability().run(context, stream)
    return stream, asked


@pytest.mark.parametrize('config,message,files,said', [
    ({'mode': 'mimic'}, '', {}, '请附上试卷'),
    ({'mode': 'mimic'}, '照这份试卷出题', {'试卷': None}, '没能读出来'),
    ({'mode': 'custom', 'topic': ''}, '', {}, '想练习的内容'),
    # Whatever a quiz without the handout asks, the learner has not learnt it from there.
    ({'mode': 'custom'}, '根据这份讲义出 5 道题', {'讲义': None}, '《讲义.pdf》没能读出来'),
    ({'mode': 'custom'}, '', {'讲义': None}, '所以没有出题')])
async def test_a_request_to_change_first_is_answered_in_the_conversation(monkeypatch, tmp_path, config, message, files, said):
    stream, asked = await ask_for_a_quiz(monkeypatch, tmp_path, config, message, attached(**files))
    assert said in text_of(stream) and not asked


@pytest.mark.parametrize('content', [b'%PDF-1.4 cut off', b'no paper'])
async def test_a_paper_that_the_parser_refuses_too_is_named(monkeypatch, tmp_path, content):
    paper = Attachment(type='pdf', filename='试卷.pdf', mime_type='application/pdf', base64=base64.b64encode(content).decode())
    stream, asked = await ask_for_a_quiz(monkeypatch, tmp_path, {'mode': 'mimic'}, '照这份试卷出题', attached(试卷=None), attachments=[paper])
    assert '没能读出来' in text_of(stream) and not asked


async def test_a_paper_that_was_partly_read_is_still_used(monkeypatch, tmp_path):
    files = attached(封面=None, 试卷='第 1 题：酶的本质是什么？')
    stream, [asked] = await ask_for_a_quiz(monkeypatch, tmp_path, {'mode': 'mimic', 'max_questions': 4}, '照这份试卷出题', files)
    assert asked['imitate'] and asked['num_questions'] == 4 and not text_of(stream)
    assert [source.name for source in asked['sources'].main] == ['试卷.pdf']


async def test_photos_of_a_paper_are_a_paper(monkeypatch, tmp_path):
    photo = Attachment(type='image', filename='试卷.png', base64='AA==')
    _, [asked] = await ask_for_a_quiz(monkeypatch, tmp_path, {'mode': 'mimic'}, '', attached(), attachments=[photo])
    assert asked['imitate'] and asked['attachments'] == [photo] and asked['user_message'] == '仿照这份试卷出题。'


@pytest.mark.parametrize('message', ['再仿一套，只要选择题', '换成关于糖酵解的，仿照它出 3 道'])
async def test_one_more_set_follows_the_paper_of_an_earlier_message(monkeypatch, tmp_path, message):
    files = attached(试卷='第 1 题：酶的本质是什么？')
    files['source_entries'][0]['age'] = 2
    files['mastery_topic_source_index'] = {'课本.pdf': '酶是蛋白质。'}
    stream, [asked] = await ask_for_a_quiz(monkeypatch, tmp_path, {'mode': 'mimic'}, message, files)
    assert asked['imitate'] and [source.name for source in asked['sources'].main] == ['试卷.pdf'] and not text_of(stream)


@pytest.mark.parametrize('age', [None, 1])
async def test_questions_can_be_pasted_instead_of_a_paper(monkeypatch, tmp_path, age):
    """"Paste the questions into the message" is what the learner hears when a paper cannot be read."""
    files = attached(**({} if age is None else {'试卷': None}))
    for row in files['source_entries']:
        row['age'] = age
    pasted = '仿照这道题出题：酶的本质是什么？'
    stream, [asked] = await ask_for_a_quiz(monkeypatch, tmp_path, {'mode': 'mimic'}, pasted, {**files, 'conversation_context_text': '之前聊过的'})
    assert asked['imitate'] and asked['user_message'] == pasted and asked['sources'] is None and not text_of(stream)
    assert asked['conversation_context'] == '之前聊过的'
    # The model found no question to follow, neither there nor in the conversation.
    stream, _ = await ask_for_a_quiz(monkeypatch, tmp_path, {'mode': 'mimic'}, '仿照试卷出题', files, made={})
    assert '把题目直接粘贴到消息里' in text_of(stream)


@pytest.mark.parametrize('message,files,more', [
    ('关于竞争性抑制出 3 道题', {'讲义': None}, {}),  # The subject is known without the file.
    ('出 3 道题', {'讲义': None}, {'knowledge_bases': ['生化']}),
    ('', {'讲义': '酶是蛋白质。'}, {})])
async def test_a_quiz_is_made_when_there_is_something_to_go_by(monkeypatch, tmp_path, message, files, more):
    _, [asked] = await ask_for_a_quiz(monkeypatch, tmp_path, {'mode': 'custom', 'num_questions': 3}, message, attached(**files), **more)
    assert asked['num_questions'] == 3 and [source.name for source in asked['sources'].all] == ['讲义.pdf']
    # Files that were sent without a word are the request.
    assert asked['user_message'] == (message or '根据我提供的资料出题。')


# --- one refused call -------------------------------------------------------


@pytest.mark.parametrize('status,least', [(500, 1), (429, 8)])
async def test_one_refused_call_does_not_end_the_work(status, least, no_waiting):
    pair, model = await generate(ProviderError(status), ProviderError(status), '``FINISH``\n' + BODY)
    assert pair.correct_answer == 'A' and len(model.requests) == 3
    assert len(no_waiting) == 2 and no_waiting[0] >= least


async def test_a_failure_that_lasts_is_not_waited_for_twice(no_waiting):
    with pytest.raises(ProviderError) as failure:
        await quiz_pipeline()._run_labeled_step(client=Model(ProviderError(500)), messages=[], tool_schemas=None, protocol=quiz._PROTOCOL_PLAN,
                                                stream=StreamBus(), stage='planning', iter_meta={})
    assert failure.value.retries_spent and len(no_waiting) == 3


async def test_text_that_was_shown_is_never_written_twice(no_waiting):
    class Cut(Model):
        async def create(self, **request):
            self.requests.append(request)

            async def chunks():
                yield NS(choices=[NS(delta=NS(content='``FINISH``\n已经写出的回答', tool_calls=None), finish_reason=None)], usage=None)
                raise ConnectionError('cut')
            return chunks()
    model, stream = Cut(), StreamBus()
    with pytest.raises(ConnectionError):
        await quiz_pipeline()._run_labeled_step(client=model, messages=[], tool_schemas=None, protocol=quiz._PROTOCOL_EXPLORE, stream=stream,
                                                stage='exploring', iter_meta={}, final_meta={'call_id': 'x'})
    assert len(model.requests) == 1 and text_of(stream).count('已经写出') == 1


@pytest.mark.parametrize('written', ['**FINISH**\n正文', '## FINISH\n正文', '【FINISH】正文', '[FINISH]\n正文'])
async def test_a_decorated_label_is_a_label(written):
    expected = None if written.startswith('【') else ('FINISH', '正文')  # no separator: it may be the start of a sentence
    assert classify_label(written, allowed_labels=('FINISH',)) == expected
    assert classify_label('**FINISHED**\n正文', allowed_labels=('FINISH',)) is None


# --- research ---------------------------------------------------------------


def report_pipeline(**config):
    return research.ResearchPipeline(language='zh', runtime_config=config)


@pytest.mark.parametrize('mode', ['notes', 'report', 'comparison', 'learning_path'])
@pytest.mark.parametrize('depth', ['quick', 'standard', 'deep', 'manual'])
async def test_an_outline_as_long_as_planned_fits(mode, depth):
    manual = {'manual_subtopics': 7, 'manual_max_iterations': 2} if depth == 'manual' else {}
    policy = build_research_execution_policy(request_config=DeepResearchRequestConfig(mode=mode, depth=depth, **manual))
    pipeline = report_pipeline(**policy)
    assert pipeline.initial_subtopics <= pipeline.queue_max_length
    if depth == 'manual':
        assert pipeline.initial_subtopics == 7


async def test_sub_topics_that_the_learner_added_are_researched(monkeypatch):
    pipeline, seen = report_pipeline(queue={'max_length': 2}), []

    async def drive(*, queue, **_kwargs):
        seen.extend(block.sub_topic for block in queue.blocks)
        return []

    async def write(**_kwargs):
        return '报告'
    monkeypatch.setattr(pipeline, '_drive_queue', drive)
    monkeypatch.setattr(pipeline, '_write_report', write)
    outline = [research.SubTopicItem(title=f'主题{n}', overview='') for n in range(6)]
    await pipeline._run_inner(context=UnifiedContext(session_id='s', user_message='酶', runtime=NS(workspace=None)), topic='酶',
                              image_attachments=[], confirmed_outline=outline, stream=StreamBus(), client=None)
    assert len(seen) == 6


PROSE = '酶依靠活性中心结合底物，再经过过渡态转化为产物，因此降低反应的活化能，速率显著提高，并受温度和酸碱度的影响。' * 2


async def write_part(*replies, title='引言', share=None):
    model, stream = Model(*replies), StreamBus()
    body = await report_pipeline()._stream_report_step(
        system_prompt='s', user_prompt='u', protocol=research._PROTOCOL_REPORT_INTRO, stream=stream, client=model, label='x',
        call_id_root='x', max_tokens=1000, expected_section_number=1, expected_title=title, share=share)
    assert text_of(stream) == body
    return body, model


@pytest.mark.parametrize('heading', ['## 1. 引言\n\n', '## 引言\n\n', '# 1. 引言\n\n', '### 引言\n', '**1. 引言**\n\n', '1. 引言\n\n', '1、引言\n\n', '## 3. 引言\n\n', ''])
async def test_the_program_puts_the_heading_of_a_part_right(heading):
    body, model = await write_part('``INTRO``\n' + heading + PROSE)
    assert body == '## 1. 引言\n\n' + PROSE and len(model.requests) == 1


@pytest.mark.parametrize('reply,calls', [('## 引言\n\n' + PROSE, 1), ('```markdown\n## 1. 引言\n\n' + PROSE + '\n```', 1), (PROSE, 2)])
async def test_a_part_without_its_label_is_recognised(reply, calls):
    body, model = await write_part(reply)
    assert body == '## 1. 引言\n\n' + PROSE and len(model.requests) == calls


async def test_the_heading_of_another_part_is_no_answer():
    with pytest.raises(research.ReportPartError):
        await write_part('## 4. 别的章节\n\n' + PROSE)


async def test_a_part_cut_at_the_limit_gets_more_room_and_is_kept():
    cut = ('``INTRO``\n## 1. 引言\n\n' + PROSE + '\n\n' + PROSE[:30], 'length')
    model = Model(cut)
    with pytest.raises(research.ReportPartError) as failure:
        await report_pipeline()._stream_report_step(
            system_prompt='s', user_prompt='u', protocol=research._PROTOCOL_REPORT_INTRO, stream=StreamBus(), client=model, label='x',
            call_id_root='x', max_tokens=1000, expected_section_number=1, expected_title='引言')
    assert failure.value.body == '## 1. 引言\n\n' + PROSE  # whole paragraphs only
    limits = [next(request[key] for key in ('max_tokens', 'max_completion_tokens') if key in request) for request in model.requests]
    assert limits == [1000, 2000, 4000]


async def test_a_part_goes_on_after_a_pause_of_the_model(monkeypatch):
    pause = 40

    async def wait_for(chunk, timeout):
        chunk = await chunk
        if chunk is paused and timeout < pause:
            raise TimeoutError
        return chunk

    def said(text, finish=None):
        return NS(choices=[NS(delta=NS(content=text, tool_calls=None), finish_reason=finish)], usage=None)

    async def create(**_request):
        async def chunks():
            yield said('``INTRO``\n## 1. 引言\n\n' + PROSE)
            yield paused
            yield said(None, 'stop')
        return chunks()

    paused = said('\n\n停顿之后写的一段。')
    monkeypatch.setattr(asyncio, 'wait_for', wait_for)
    part = await report_pipeline()._stream_report_step(
        system_prompt='s', user_prompt='u', protocol=research._PROTOCOL_REPORT_INTRO, stream=StreamBus(),
        client=NS(chat=NS(completions=NS(create=create))), label='x', call_id_root='x', max_tokens=1000,
        expected_section_number=1, expected_title='引言')
    assert part.endswith('停顿之后写的一段。')


async def test_a_short_chinese_part_is_a_whole_part():
    said = '内共生学说有结构、遗传和生化三方面的证据支持，它们指向同一个结论。'
    body, model = await write_part('``INTRO``\n## 1. 引言\n\n' + said)
    assert body.endswith(said) and len(model.requests) == 1


async def test_a_part_that_stays_very_short_is_kept_in_the_end():
    body, model = await write_part('``INTRO``\n## 1. 引言\n\n证据不足。')
    assert body == '## 1. 引言\n\n证据不足。' and len(model.requests) == research.DEFAULT_REPORT_STEP_MAX_ATTEMPTS
    with pytest.raises(research.ReportPartError):
        await write_part('``INTRO``\n## 1. 引言\n')


LONG, SHORT = '## 1. 引言\n\n' + PROSE, '## 1. 引言\n\n竞争性抑制使 Km 增大，Vmax 不变 [CIT-1-01]；非竞争性抑制使 Vmax 减小。'


@pytest.mark.parametrize('second,kept', [
    (SHORT, SHORT), ('## 1. 引言\n\n' + PROSE * 2, LONG), (('## 1. 引言\n\n竞争性抑制使', 'length'), LONG), ('', LONG), (ProviderError(400), LONG)])
async def test_a_part_far_above_its_share_is_shortened_once(second, kept):
    def reply(said):
        return f'``INTRO``\n{said}' if isinstance(said, str) else said
    body, model = await write_part(reply(LONG), reply(second), share=60)
    assert body == kept
    assert len(model.requests) == 2
    before, asked = model.requests[1]['messages'][2:]
    assert before['content'].endswith(LONG) and re.findall('约 ([0-9]+) 字', asked['content']) == ['98', '60']


async def test_only_a_part_that_is_far_too_long_is_written_again():
    for share in (None, 80, 100, 500):
        assert (await write_part('``INTRO``\n' + LONG, share=share))[0] == LONG
        assert len((await write_part('``INTRO``\n' + LONG, share=share))[1].requests) == 1


@pytest.mark.parametrize('text,length', [
    ('竞争性抑制使 Km 增大 [CIT-1-01, p3]。', 9), ('Km rises 3.5 fold (https://example.org/a-b).', 5), ('- **酶** | `x`', 2), ('', 0)])
def test_a_length_is_counted_as_the_learner_counts_it(text, length):
    assert research._word_count(text) == length


async def test_the_conclusion_is_written_from_what_the_sections_say():
    pipeline, asked = report_pipeline(), {}

    async def step(*, user_prompt, **_kwargs):
        asked['prompt'] = user_prompt
        return '## 4. 结论'
    pipeline._stream_report_step = step
    sections = tuple(research.ReportSectionPlan(f'S{n}', f'第{n}节', '', ()) for n in (1, 2))
    bodies = [f'## {n}. 第{n}节\n\n### {n}.1 证据\n\n第{n}节的发现。\n\n第{n}节的第二段。' for n in (2, 3)]
    await pipeline._write_conclusion(topic='酶', outline=research.ReportOutline(title='酶', sections=sections),
                                     section_bodies=bodies, section_number=4, stream=StreamBus(), client=None)
    for said in ('第2节的发现。', '第2节的第二段。', '第3节的发现。'):
        assert said in asked['prompt']
    assert '2.1 证据' not in asked['prompt']
    assert len(research._opening_text('句。' * 3000, 500)) == 500


async def write_report(tmp_path, *failing, error=None, cited=False):
    pipeline, stream = report_pipeline(), StreamBus()
    sections = tuple(research.ReportSectionPlan(f'S{n}', f'第{n}节', '', ()) for n in (1, 2))

    async def outline(**_kwargs):
        return research.ReportOutline(title='酶', sections=sections)

    async def step(*, expected_section_number, expected_title, stream, **_kwargs):
        if expected_section_number in failing:
            raise error or research.ReportPartError('unusable')
        body = f'## {expected_section_number}. {expected_title}\n\n{PROSE}'
        await stream.content(body, source='x', stage='reporting')
        return body
    pipeline._gen_report_outline, pipeline._stream_report_step = outline, step
    citations = CitationManager('r', cache_dir=tmp_path)
    if cited:
        citations.add_citation('CIT-1-01', 'web_search', NS(query='酶', summary='s', timestamp=''), '', {'citations': [{'title': '酶', 'url': 'https://example.org'}]})
    text = await pipeline._write_report(topic='酶', blocks=[], citations=citations, stream=stream, client=None)
    return text, text_of(stream), pipeline


@pytest.mark.parametrize('part', [1, 2, 3, 4])
async def test_one_part_that_fails_does_not_end_the_report(tmp_path, part):
    text, shown, pipeline = await write_report(tmp_path, part)
    assert re.findall(r'(?m)^## (\d)', text) == ['1', '2', '3', '4'] == re.findall(r'(?m)^## (\d)', shown)
    assert text.count(PROSE) == 3 and '没能写出来' in text and len(pipeline._unwritten_parts) == 1


async def test_a_model_that_writes_nothing_and_a_dead_provider_end_the_report(tmp_path):
    for failing, error in (((1, 2, 3, 4), None), ((3,), ProviderError(500))):
        with pytest.raises(research.IncompleteReportError):
            await write_report(tmp_path, *failing, error=error)


async def test_a_report_without_sources_says_so(tmp_path):
    text, shown, _ = await write_report(tmp_path)
    assert '未经查证' in text and shown.index('未经查证') < shown.index('## 1.')
    assert '未经查证' not in (await write_report(tmp_path, cited=True))[0]


SOURCE = [{'type': 'web', 'title': '酶', 'url': 'https://example.org'}]


@pytest.mark.parametrize('name,result,cited', [
    ('web_search', ToolResult(content='酶是蛋白质。', sources=SOURCE), True),
    ('web_search', ToolResult(content='没有配置搜索服务。', success=False), False),
    ('web_search', ToolResult(content='没有结果。'), False),
    ('rag', ToolResult(content='No matching content was found.'), False),
    ('exec', ToolResult(content='42'), True),
    ('preprint', ToolResult(content='原文全文', sources=[{'type': 'paper', 'title': 'Enzymes', 'url': 'https://arxiv.org/abs/1'}]), True)])
async def test_only_a_search_that_found_something_becomes_a_source(tmp_path, name, result, cited):
    pipeline, stream = report_pipeline(), StreamBus()
    queue = DynamicTopicQueue('t', max_length=5)
    block = queue.add_block('酶', '')
    citations = CitationManager('r', cache_dir=tmp_path)
    context = UnifiedContext(session_id='s', user_message='酶')

    async def summary(**_kwargs):
        return '摘要'
    pipeline._summarise_tool_result = summary
    host = research._BlockLoopHost(pipeline=pipeline, block=block, queue=queue, citations=citations, topic='酶', stream=stream, context=context, client=None)
    calls = [{'id': 'c1', 'name': name, 'arguments': '{"query": "酶", "paper": "2401.1"}'}]
    outcome = await dispatch_tool_calls(tool_calls=calls, context=context, stream=stream, source='x', stage='researching', iteration_index=0,
                                        registry=Registry(**{name: result}), kwarg_augmenter=lambda _name, args, _context=None: args)
    await host._summarise_and_record(calls, outcome)
    assert bool(citations.get_all_citations()) is cited
    if name == 'preprint':  # the original text stays readable, and its page is linked
        assert '原文全文' in outcome.tool_messages[0]['content']
        assert 'https://arxiv.org/abs/1' in citations.format_citation_for_report('CIT-1-01')


PAGES = [{'kind': 'page', 'locator': {'page': n}, 'text': text} for n, text in ((3, '双倒数作图。'), (4, '竞争性抑制：Km 增大，Vmax 不变。'))]


async def read_in_two_parts(tmp_path, *results, path='第一讲.pdf'):
    """Two parts of one research read the same file."""
    pipeline, queue = report_pipeline(), DynamicTopicQueue('t', max_length=5)
    citations, context = CitationManager('r', cache_dir=tmp_path), UnifiedContext(session_id='s', user_message='酶')
    blocks = []
    for name, result in zip(('workspace_read', 'workspace_document_read'), results, strict=True):
        block = queue.add_block(f'抑制 {name}', '')
        host = research._BlockLoopHost(pipeline=pipeline, block=block, queue=queue, citations=citations, topic='酶', stream=StreamBus(), context=context, client=None)
        calls = [{'id': 'c1', 'name': name, 'arguments': json.dumps({'path': path})}]
        outcome = await dispatch_tool_calls(tool_calls=calls, context=context, stream=StreamBus(), source='x', stage='researching', iteration_index=0,
                                            registry=Registry(**{name: result}), kwarg_augmenter=lambda _name, args, _context=None: args)
        await host._summarise_and_record(calls, outcome)
        blocks.append(research.ResearchedBlock(block=block, knowledge=''))
    return pipeline, citations, blocks, outcome


async def test_a_lecture_that_was_read_is_a_source_down_to_the_page(tmp_path):
    read = ToolResult(content='{"ok": true}', metadata={'workspace_document': {'ok': True, 'units': PAGES}}, sources=[{'path': '第一讲.pdf'}])
    pipeline, citations, blocks, outcome = await read_in_two_parts(tmp_path, read, read)
    assert list(citations.get_all_citations()) == ['CIT-0-01', 'CIT-0-02']  # one number for a page, whoever reads it
    assert outcome.tool_messages[0]['content'].startswith('[CIT-0-01] 《第一讲.pdf》第 3 页\n[CIT-0-02] 《第一讲.pdf》第 4 页\n')
    section = research.ReportSectionPlan('S1', '抑制', '', tuple(rb.block.block_id for rb in blocks))
    evidence = pipeline._render_section_evidence(section=section, blocks=blocks, citations=citations)
    assert evidence.count('[CIT-0-02] 《第一讲.pdf》第 4 页\n竞争性抑制：Km 增大') == 1

    async def outline(**_kwargs):
        return research.ReportOutline(title='酶', sections=(section,))

    async def step(*, expected_section_number, expected_title, **_kwargs):
        return f'## {expected_section_number}. {expected_title}\n\n竞争性抑制使 Km 增大 [CIT-0-02 p4]。{PROSE}[CIT-1]'
    pipeline._gen_report_outline, pipeline._stream_report_step = outline, step
    text = await pipeline._write_report(topic='酶', blocks=blocks, citations=citations, stream=StreamBus(), client=None)
    assert 'Km 增大 [1](#ref-cit-0-02 "citation")。' in text
    assert '未经查证' not in text and '[CIT-' not in text
    assert re.findall(r'<li id="ref-cit-0-02".*?>《第一讲\.pdf》第 4 页<', text)
    # A report that goes on after an interruption keeps the numbers.
    page = Reading('第一讲.pdf', '第一讲.pdf', ('page', '4'), '')
    assert await CitationManager('r', cache_dir=tmp_path).cite_place_async(page) == 'CIT-0-02'


async def test_a_note_is_cited_and_a_file_that_is_still_being_read_is_not(tmp_path):
    pending = ToolResult(content='{"status": "pending"}', metadata={'workspace_document': {'ok': True, 'status': 'running', 'job_id': 'j'}})
    _, citations, _, outcome = await read_in_two_parts(tmp_path, pending, pending)
    assert not citations.get_all_citations() and 'CIT-' not in outcome.tool_messages[0]['content']
    note = ToolResult(content='Km 增大。', metadata={'workspace_read': {'path': 'chat/attachments/s_1/d4c4521650fa_笔记.md'}})
    _, citations, blocks, _ = await read_in_two_parts(tmp_path, note, pending)
    assert citations.format_citation_for_report('CIT-0-01', 'zh') == '《笔记.md》'
    assert blocks[0].block.tool_traces[0].summary == 'Km 增大。'


@pytest.mark.parametrize('written,shown', [
    ('增大 [CIT-1-01]。', '增大 [CIT-1-01]。'), ('增大 `[CIT-1-01]`。', '增大 [CIT-1-01]。'), ('增大 [CIT-1-01](#ref-cit-1-01)。', '增大 [CIT-1-01]。'),
    ('增大 [CIT-1-01](第 4 页，表 1)。', '增大 [CIT-1-01]（第 4 页、表 1）。'), ('增大 [CIT-1-01，p3–p4]。', '增大 [CIT-1-01]（第 3–4 页）。'),
    ('增大 [CIT-1-01（第 4 页）]。', '增大 [CIT-1-01]（第 4 页）。'), ('增大 [CIT-1-01；CIT-2-01 第4页]。', '增大 [CIT-1-01][CIT-2-01]（第 4 页）。'),
    ('增大 [CIT-1-01; CIT-2]。', '增大 [CIT-1-01]。'), ('增大 [CIT-9-01 p4]。', '增大。'), ('增大 [CIT-1]。', '增大。'), ('数组 [1, 2]', '数组 [1, 2]')])
def test_a_marker_is_read_however_a_model_writes_it(written, shown):
    assert tidy_markers(written, {'CIT-1-01', 'CIT-2-01'}.__contains__, chinese=True) == shown
    assert tidy_markers('rises [CIT-1-01, pp. 3-4].', {'CIT-1-01'}.__contains__, chinese=False) == 'rises [CIT-1-01] (pp. 3–4).'


@pytest.mark.parametrize('written,shown', [
    ('还受激素调节。[CIT-...]', '还受激素调节。'), ('增大 `[CIT-…]`，不变', '增大，不变'), ('增大 [CIT-x-xx](#ref)。', '增大。'), ('增大 [CIT-?]。', '增大。'),
    ('[PLAN-...] 增大 [CIT-1-01][CIT-]。', ' 增大 [CIT-1-01]。'), ('检索词 [CITE] 与 [CIT 2024]', '检索词 [CITE] 与 [CIT 2024]')])
def test_a_marker_copied_from_the_instructions_is_not_shown(written, shown):
    assert tidy_markers(written, {'CIT-1-01'}.__contains__, chinese=True) == shown


@pytest.mark.parametrize('written,shown', [
    ('增大 [CIT-0-02 p4]。', '增大 [CIT-0-02]。'), ('增大 [CIT-0-02] （第 4 页）。', '增大 [CIT-0-02] （第 4 页）。'), ('增大 [CIT-0-02 《第一讲.pdf》第 4 页]。', '增大 [CIT-0-02]。'),
    ('增大 [CIT-0-02 第 4 页，表 1]。', '增大 [CIT-0-02]（表 1）。'), ('增大 [CIT-0-02 第 7 页]。', '增大 [CIT-0-02]（第 7 页）。')])
def test_the_page_that_a_number_stands_for_is_not_said_twice(written, shown):
    places = {'CIT-0-02': '第 4 页'}
    assert tidy_markers(written, places.__contains__, chinese=True, place_of=places.get) == shown
    assert tidy_markers('[CIT-0-02, p. 4]', places.__contains__, chinese=False, place_of=lambda _id: 'page 4') == '[CIT-0-02]'


async def test_a_long_lecture_can_be_read_past_its_first_pages():
    pipeline, readers = report_pipeline(), {'workspace_read': 'text', 'workspace_document_read': 'pages'}
    pipeline.registry = Registry(**readers)
    assert set(pipeline._block_tool_names()) == set(readers)


async def parts_of_a_short_report(pipeline):
    """What the model is told for the introduction, a section and the conclusion of a report of 800 words."""
    told = []

    async def step(*, system_prompt, user_prompt, share, **_kwargs):
        told.append((system_prompt, user_prompt, share))
        return ''
    pipeline._stream_report_step = step
    sections = [{'title': '抑制', 'block_ids': []}, {'title': '判断', 'block_ids': []}]
    outline = pipeline._parse_report_outline('写一份约 800 字的小结', {'title': '酶', 'length': 800, 'sections': sections}, [])
    given = {'topic': '酶', 'outline': outline, 'stream': None, 'client': None}
    await pipeline._write_intro(**given)
    await pipeline._write_section(section=outline.sections[0], section_index=1, section_count=2, section_number=2, blocks=[], citations=None, **given)
    await pipeline._write_conclusion(section_bodies=['x'], section_number=4, **given)
    return told


@pytest.mark.parametrize('language,rule,wrong', [('zh', '教科书', '出处照常注明'), ('en', 'textbook', 'cite as usual')])
async def test_no_part_of_a_report_is_asked_for_a_source_that_it_was_not_given(language, rule, wrong):
    # Asked for its sources, the introduction, which gets none, named a textbook from memory.
    for system, user, _share in await parts_of_a_short_report(research.ResearchPipeline(language=language, runtime_config={})):
        assert rule in system and rule in user.splitlines()[-1] and wrong not in user


async def test_a_length_that_was_asked_for_is_shared_out():
    told = await parts_of_a_short_report(report_pipeline())
    seen = [user.splitlines()[-1] for _system, user, _share in told]
    assert all(f'部分约 {share} 字' in line for line, (_system, _user, share) in zip(seen, told, strict=True))
    assert ['约 800 字' in line and re.findall('部分约 ([0-9]+) 字', line) for line in seen] == [['130'], ['270'], ['130']]


@pytest.mark.parametrize('topic,said,length', [
    ('写一份约 800 字的小结', 800, 800), ('写八百字左右', '800', 800), ('about 1,500 words', 1500, 1500), ('写成两页', 1200, 1200),
    ('比较两种抑制', 800, None), ('写一份约 800 字的小结', None, None), ('只写 5 个字', 5, None), ('写 3 段', True, None)])
def test_only_a_length_that_was_asked_for_counts(topic, said, length):
    assert research._asked_length(topic, {'length': said, 'sections': []}) == length
    assert research._asked_length(topic, [{'title': 'x'}]) is None


def test_a_length_stays_when_the_topic_was_put_in_other_words():
    pipeline, plan = report_pipeline(), {'title': '酶', 'length': 800, 'sections': [{'title': '抑制'}]}
    topic = '接下来我会重点研究酶的活性中心和两类抑制剂。'
    assert pipeline._parse_report_outline(topic, plan, []).length is None
    pipeline._wishes = '- 写一份约 800 字的报告：酶如何工作'
    assert pipeline._parse_report_outline(topic, plan, []).length == 800


async def test_a_search_that_is_switched_off_is_no_lookup(monkeypatch):
    import deeptutor.tools.web_search  # noqa: F401 - the package exports a function of the same name
    from deeptutor.tools.builtin import WebSearchTool
    monkeypatch.setattr(sys.modules['deeptutor.tools.web_search'], 'web_search', lambda **_kwargs: {'answer': '没有配置', 'citations': [], 'error_code': 'search_provider_not_configured'})
    assert (await WebSearchTool().execute(query='酶')).success is False


async def test_a_model_that_will_not_search_is_asked_once(monkeypatch):
    pipeline = report_pipeline()
    monkeypatch.setattr(pipeline, '_use_native_block_tools', lambda *_args: True)
    host = research._BlockLoopHost(pipeline=pipeline, block=None, queue=None, citations=None, topic='', stream=None, context=None, client=None)
    assert [await host.validate_terminal('FINISH', '文字') for _ in range(2)] == ['finish_without_tool', None]


async def test_reasoning_only_and_empty_replies_are_not_answers():
    assert research._recover_report_step_reply(LabeledStepResult(label=LABEL_UNKNOWN, text=''), expected_label='INTRO', expected_section_number=1,
                                               expected_title='引言', repeated=True) == (LABEL_UNKNOWN, '')


def activity_of(stream):
    return ''.join(event.content for event in stream._history if event.type.value == 'thinking')


PLAN = {'analysis': '两道选择题，由易到难。', 'templates': [
    {'topic': '酶的本质', 'question_type': 'choice', 'difficulty': 'easy'}, {'topic': '活性部位', 'question_type': 'choice', 'difficulty': 'medium'}]}


@pytest.mark.parametrize('label', ['``PLAN``\n', ''])
async def test_the_plan_is_listed_and_its_json_is_not(label):
    stream = StreamBus()
    plan = await quiz_pipeline()._plan(
        user_message='出两道题', exploration_trace='', num_questions=2, difficulty='', allowed_types=['choice'],
        per_type_counts={'choice': 2}, stream=stream, client=Model(label + json.dumps(PLAN, ensure_ascii=False)))
    assert len(plan.templates) == 2
    assert activity_of(stream) == '两道选择题，由易到难。\n\n1. 酶的本质\n2. 活性部位'


async def test_what_is_thought_about_a_question_is_not_shown():
    stream = StreamBus()
    pair = await quiz_pipeline()._quiz_one(
        template=template(), question_number=1, total_questions=1, exploration_trace='', plan=quiz.QuizPlan(analysis='', templates=[template()]),
        user_message='酶', previous_pairs=[], image_attachments=[], context=UnifiedContext(session_id='s', user_message='酶'),
        stream=stream, client=Model('``THINK``\n正确答案定为 A。', '<think>A 要写得和别的选项一样长。</think>' + BODY))
    # Not the question without its label, and not the thoughts that name its answer.
    assert pair.correct_answer == 'A' and activity_of(stream) == ''


async def test_an_opening_that_is_written_again_is_shown_once():
    from deeptutor.services.session import _turn_runtime_shared as shared

    stream = StreamBus()
    # A model that ends and goes on in one reply is asked again.
    model = Model('``FINISH``\n题目依据第一讲。\n``THINK``\n还想再看一页。', '``FINISH``\n题目依据第一讲，共两道。')
    opening, _trace = await quiz_pipeline()._explore(
        context=UnifiedContext(session_id='s', user_message='出两道题'), user_message='出两道题', num_questions=2, difficulty='',
        allowed_types=[], per_type_counts={}, conversation_context='', attachments=[], image_attachments=[], quiz_history=[],
        stream=stream, client=model)
    said = [(event.metadata.get('call_id'), event.content) for event in stream._history if shared._should_capture_assistant_content(event)]
    taken_back = {shared._retracted_round_call_id(event) for event in stream._history} - {None}
    assert len(model.requests) == 2 and len(taken_back) == 1 and '还想再看' in ''.join(text for _call, text in said)
    assert shared._assemble_persisted_answer(said, taken_back).strip() == opening == '题目依据第一讲，共两道。'


async def test_the_opening_of_a_quiz_must_not_give_answers_away():
    for language in ('zh', 'en'):
        rules = quiz.QuestionPipeline(language=language)._t('explore.system', kb_note='', tool_list='', num_questions=4)
        assert {'zh': '还没有作答', 'en': 'not answered yet'}[language] in rules and '{num_questions}' not in rules


async def test_an_outline_without_its_label_stays_out_of_the_activity_list():
    stream = StreamBus()
    items = await report_pipeline()._decompose(
        topic='酶', context=UnifiedContext(session_id='s', user_message='酶'), stream=stream,
        client=Model(json.dumps([{'title': '酶的结构', 'overview': '从一级结构讲起'}], ensure_ascii=False)))
    assert [item.title for item in items] == ['酶的结构'] and activity_of(stream) == ''


_run_async_tests(globals())
