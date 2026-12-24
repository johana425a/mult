"""What a report makes of the files, the conversation and the wishes of the learner (ADR 0089).

A scripted model answers every step, and its requests show what each step was given.
"""
from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / 'upstream' / 'DeepTutor'):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from deeptutor.agents._shared.turn_sources import (  # noqa: E402
    COURSE, EARLIER, TurnSource, TurnSources, last_page_in)
from deeptutor.agents.research import capability as research_capability  # noqa: E402
from deeptutor.agents.research import pipeline as research  # noqa: E402
from deeptutor.agents.research.data_structures import DynamicTopicQueue, TopicStatus  # noqa: E402
from deeptutor.agents.research.utils.citation_manager import CitationManager  # noqa: E402
from deeptutor.agents.research.utils.readings import Reading, of_result  # noqa: E402
from deeptutor.core.context import Attachment, UnifiedContext  # noqa: E402
from deeptutor.learning.lesson_brief import places_label  # noqa: E402
from deeptutor.runtime.stream_bus import StreamBus  # noqa: E402
from deeptutor.tools.source_pages import (  # noqa: E402
    source_page,
    source_passages,
    source_places,
    units_read,
)

LLM = SimpleNamespace(
    binding='openai', model='gpt-x', api_key='k', base_url='u', api_version=None, extra_headers={},
    reasoning_effort=None, max_output_tokens=None, context_window=200_000)
SAID = {
    3: '米氏方程描述反应速度与底物浓度的关系，Km 是反应速度达到最大速度一半时的底物浓度。',
    12: '竞争性抑制剂与底物争夺活性中心，Km 增大而 Vmax 不变。',
    30: '别构酶的动力学曲线呈 S 形，不符合米氏方程。',
}
PROSE = '酶依靠活性中心结合底物，再经过过渡态转化为产物，因此降低反应的活化能，速率显著提高，并受温度和酸碱度的影响。' * 2


def page(number: int, *, picture: bool = False) -> str:
    words = f'这一页讲的是第{number}种辅料的保存办法，编号{number * 37}，与别的页没有关系。' * 25
    mark = f'\n[图片 {number}: image-{number:02d}.jpg]' if picture else ''
    return f'--- Page {number} ---\n{SAID.get(number, "")}\n{words}{mark}'


PAGES = 40


def handout(pages: int = PAGES, *, pictures: int = 0) -> str:
    return '\n\n'.join(page(number, picture=number <= pictures) for number in range(1, pages + 1))


def sources(request: str = '写一份报告', *more: TurnSource, text: str | None = None, **given) -> TurnSources:
    first = TurnSource('at-1', '讲义.pdf', handout() if text is None else text)
    return TurnSources([first, *more], request=request, **{'language': 'zh', **given})


def cited(prompt: str) -> str:
    """The mark of the first page in *prompt* that says something about enzymes."""
    rows = re.split(r'(?=\[CIT-[\d-]+\] )', prompt)
    found = [row for row in rows if any(said in row for said in SAID.values())] or rows[1:]
    return re.match(r'\[CIT-[\d-]+\]|', found[0] if found else '')[0]


class Model:
    """Answers each step of a report in the form that it asks for, and remembers the requests."""

    def __init__(self, outline=('竞争性抑制剂', '米氏方程 Km'), fail=()):
        self.outline, self.fail = outline, set(fail)
        self.steps: dict[str, list[dict]] = {}
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def reply(self, system: str, user: str) -> tuple[str, str]:
        if part := re.search(r'你读第 (\d+) 部分', system):
            return 'part', f'``FINISH``\n第 {part[1]} 部分的要点'
        if '``OUTLINE``' in system and 'sub_topics' in system:
            rows = [{'title': title, 'overview': ''} for title in self.outline]
            return 'decompose', '``OUTLINE``\n' + json.dumps({'sub_topics': rows}, ensure_ascii=False)
        if '``OUTLINE``' in system:
            rows = [{'id': f'S{at}', 'title': f'第{at}部分', 'intent': '说明', 'block_ids': [block]}
                    for at, block in enumerate(re.findall(r'\[(block_\d+)\]', user), 1)]
            return 'outline', '``OUTLINE``\n' + json.dumps({'title': '酶', 'sections': rows}, ensure_ascii=False)
        for label in ('INTRO', 'SECTION', 'CONCLUSION'):
            if f'``{label}``' in system:
                return label.lower(), f'``{label}``\n{PROSE}{cited(user)}'
        if '``APPEND``' in system:
            return 'block', f'``FINISH``\n这一页说明了。{cited(user)}'
        return 'rephrase', '``FINISH``\n写一份关于酶抑制的报告'

    async def create(self, **request):
        messages = request['messages']
        user = messages[1]['content']
        text = user if isinstance(user, str) else ''.join(part.get('text', '') for part in user)
        step, reply = self.reply(messages[0]['content'], text)
        self.steps.setdefault(step, []).append({
            'system': messages[0]['content'], 'text': text,
            'pictures': [part for part in user if part.get('type') == 'image_url'] if isinstance(user, list) else [],
        })
        if step in self.fail:
            raise RuntimeError('refused')

        async def chunks():
            yield SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(content=reply, tool_calls=None), finish_reason='stop')], usage=None)
        return chunks()


class Registry:
    """Only the question to the learner is there, as in a course without web search."""

    def get(self, _name):
        return None

    def get_enabled(self, _names):
        return []

    def names(self):
        return ['ask_user']

    def build_openai_schemas(self, names):
        return [{'type': 'function', 'function': {'name': name, 'parameters': {}}} for name in names]

    def build_prompt_text(self, names, **_kwargs):
        return '\n'.join(names)


class Reports(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.model = Model()
        self.stream = StreamBus()

        async def no_providers(*_args, **_kwargs):
            return None

        for patch in (mock.patch.object(research, 'get_llm_config', lambda: LLM),
                      mock.patch.object(research, 'get_tool_registry', Registry),
                      mock.patch.object(research, 'build_openai_client', lambda _config: self.model),
                      mock.patch.object(research.ResearchPipeline, '_prepare_research_providers', no_providers),
                      mock.patch('deeptutor.learning.workspace_visuals.assert_visual_model'),
                      mock.patch('deeptutor.agents.research.utils.citation_manager.get_path_service',
                                 lambda: SimpleNamespace(get_task_workspace=lambda *_: self.folder / 'citations'))):
            patch.start()
            self.addCleanup(patch.stop)

    def pipeline(self, given: TurnSources | None = None, **config) -> research.ResearchPipeline:
        pipeline = research.ResearchPipeline(language='zh', runtime_config=config)
        pipeline._sources = given or TurnSources()
        return pipeline

    def report(self, given: TurnSources, *, outline=None, attachments=(), language='zh', **more) -> dict:
        async def run():
            pipeline = research.ResearchPipeline(
                language=language, runtime_config={'researching': {'execution_mode': 'series'}})
            folder = SimpleNamespace(output_dir=str(self.folder / 'chat' / 'turn'))
            context = UnifiedContext(session_id='s', user_message='写一份报告', language=language,
                                     runtime=SimpleNamespace(workspace=folder))
            confirmed = None if outline is None else [research.SubTopicItem(title=t, overview='') for t in outline]
            return await pipeline.run(
                context=context, topic='写一份报告', confirmed_outline=confirmed, sources=given,
                attachments=list(attachments), stream=self.stream, **more)
        return asyncio.run(run())

    def shown(self) -> str:
        return ''.join(event.content for event in self.stream._history if event.type.value == 'content')


class ASubTopicBeginsWithItsPages(Reports):
    def block(self, given, *titles, pictures=()):
        async def research_all():
            pipeline = self.pipeline(given)
            queue, citations = DynamicTopicQueue('t', max_length=9), CitationManager('r', cache_dir=self.folder)
            found = [
                await pipeline._research_block(
                    block=queue.add_block(title, ''), queue=queue, citations=citations, topic='酶',
                    context=UnifiedContext(session_id='s', user_message='酶'), image_attachments=list(pictures),
                    stream=self.stream, client=self.model)
                for title in titles
            ]
            return pipeline, found, citations
        return asyncio.run(research_all())

    def test_it_may_finish_at_once_and_cites_the_page(self):
        _, (found,), citations = self.block(sources(), '竞争性抑制剂')
        (step,) = self.model.steps['block']
        mark = cited(step['text'])
        self.assertIn(f'{mark} 《讲义.pdf》第 12 页\n', step['text'])
        self.assertLess(len(step['text']), 12_000)
        self.assertEqual((found.block.status, found.knowledge), (TopicStatus.COMPLETED, f'这一页说明了。{mark}'))
        self.assertIn('《讲义.pdf》第 12 页', citations.format_citation_for_report(mark.strip('[]'), 'zh'))
        self.assertIn('“讲义.pdf”, page 12', citations.format_citation_for_report(mark.strip('[]'), 'en'))

    def test_a_page_has_one_number_whoever_reads_it(self):
        pipeline, found, citations = self.block(sources(), '竞争性抑制剂', '活性中心')
        numbers = [{trace.citation_id for trace in row.block.tool_traces} for row in found]
        self.assertTrue(numbers[0] & numbers[1])
        listed = [citations.place_of(number, 'zh') for number in citations.get_all_citations()]
        self.assertIn('第 12 页', listed)
        self.assertEqual(len(listed), len(set(listed)))
        section = research.ReportSectionPlan('S1', '抑制', '', tuple(row.block.block_id for row in found))
        evidence = pipeline._render_section_evidence(section=section, blocks=found, citations=citations)
        self.assertEqual(evidence.count(SAID[12]), 1)  # For the writer the page is there once.

    def test_without_material_it_has_to_look_something_up(self):
        _, (found,), citations = self.block(TurnSources(), '竞争性抑制剂')
        self.assertNotIn('CIT-', self.model.steps['block'][0]['text'])
        self.assertEqual(citations.get_all_citations(), {})

    def test_it_is_shown_the_pictures_of_its_pages(self):
        pictures = [Attachment(type='image', id=f'1-e{number:02d}', mime_type='image/jpeg', filename=f'{number}.jpg',
                               base64=base64.b64encode(bytes([number]) * 300_000).decode()) for number in range(1, 13)]
        own = Attachment(type='image', id='abc', mime_type='image/png', filename='板书.png',
                         base64=base64.b64encode(b'\0' * 300_000).decode())
        self.block(sources(text=handout(pictures=12)), '竞争性抑制剂', '别构酶', pictures=[own, *pictures])
        first, second = self.model.steps['block']
        self.assertIn('学习者发来的 1 张图片；', first['text'])
        self.assertIn('《讲义.pdf》第 12 页的 [图片 12]', first['text'])
        self.assertLess(len(first['pictures']), 8)
        self.assertEqual(len(second['pictures']), 1)  # Page 30 has none, and the learner's own always goes along.

    def test_what_one_section_reads_is_shared_fairly(self):
        pipeline = self.pipeline(sources())
        queue, citations = DynamicTopicQueue('t', max_length=9), CitationManager('r', cache_dir=self.folder)

        async def read():
            rows = []
            for number in range(3):
                block = queue.add_block(f'主题{number}', '')
                await pipeline._cite_readings(block, citations, [
                    Reading(f'at-{number}-{at}', f'{number}-{at}.pdf', ('page', '1'), f'甲{number}{at}。' * 900) for at in range(4)])
                rows.append(research.ResearchedBlock(block=block, knowledge=f'结论{number}。' * 900))
            return rows
        rows = asyncio.run(read())
        section = research.ReportSectionPlan('S1', '全部', '', ())
        evidence = pipeline._render_section_evidence(section=section, blocks=rows, citations=citations)
        for number in range(3):
            self.assertGreater(evidence.count(f'结论{number}。'), 100)
            for at in range(4):
                self.assertGreater(evidence.count(f'甲{number}{at}。'), 50)
        self.assertLess(len(evidence), research.EVIDENCE_CHARS + 2_000)


class WhatAToolHasRead(unittest.TestCase):
    """``read_source`` and the workspace tools: every page that was shown gets its number."""

    def test_a_page_and_a_search_of_a_source_name_their_pages(self):
        given = sources()
        text = given.all[0].text
        body, details = source_page(text, text.index('--- Page 5 ---'))
        rows = of_result('read_source', body, {**details, 'source_id': 'at-1'}, [], given)
        self.assertEqual(rows[0].place, ('page', '5'))
        self.assertEqual([row.place[1] for row in rows], [str(number) for number in range(5, 5 + len(rows))])
        self.assertEqual({row.name for row in rows}, {'讲义.pdf'})
        body, details = source_places(text, '3-4, 9')
        rows = of_result('read_source', body, {**details, 'source_id': 'at-1'}, [], given)
        self.assertEqual([row.place for row in rows], [('page', '3'), ('page', '4'), ('page', '9')])
        body, details = source_passages(text, '竞争性抑制剂')
        rows = of_result('read_source', body, {**details, 'source_id': 'at-1'}, [], given)
        self.assertEqual([row.place for row in rows], [('page', '12')])
        self.assertIn(SAID[12], rows[0].text)

    def test_a_call_that_showed_nothing_has_read_nothing(self):
        text = handout(3)
        for call in (source_page(text, 10**7), source_passages(text, '拿破仑')):
            self.assertEqual(units_read(text, call[1]), [])
        self.assertEqual(of_result('read_source', 'x', {'source_id': 'at-9'}, [], sources()), [])

    def test_files_of_the_workspace(self):
        given = TurnSources()
        rows = [{'path': '第三章.pdf'}]
        units = [{'locator': {'page': 2}, 'text': '甲'}, {'locator': {'page': 4}, 'text': ' '}, {'locator': {'page': 4}, 'text': '乙'}]
        found = of_result('workspace_document_read', '…', {'workspace_document': {'units': units}}, rows, given)
        self.assertEqual([(row.name, row.place, row.text.strip()) for row in found],
                         [('第三章.pdf', ('page', '2'), '甲'), ('第三章.pdf', ('page', '4'), '乙')])
        pending = of_result('workspace_document_read', 'still working', {'workspace_document': {'status': 'pending'}}, rows, given)
        self.assertEqual(pending, [])  # There is no text yet that a report could rest on.
        found = of_result('workspace_read', '要点', {'workspace_read': {'path': 'a/笔记.md'}}, [], given)
        self.assertEqual([(row.name, row.place, row.text) for row in found], [('a/笔记.md', (), '要点')])

    def test_a_file_of_the_turn_is_the_same_document_whichever_tool_opened_it(self):
        path = 'chat/attachments/s1/d4c4521650fa_讲义.pdf'
        given = TurnSources([TurnSource('at-1', '讲义.pdf', handout(20), file=path)])
        text = given.all[0].text
        _body, details = source_page(text, text.index('--- Page 5 ---'))
        page = of_result('read_source', '', {**details, 'source_id': 'at-1'}, [], given)[0]
        units = {'workspace_document': {'units': [{'locator': {'page': 5}, 'text': '甲'}]}}
        for sent, whose in ((given, ('at-1', '讲义.pdf')), (TurnSources(), (path, '讲义.pdf'))):
            [row] = of_result('workspace_document_read', '…', units, [{'path': path}], sent)
            self.assertEqual((row.document, row.name), whose)
            self.assertEqual(row.place, page.place)
        self.assertEqual((page.document, page.name), ('at-1', '讲义.pdf'))

    def test_several_pages_are_said_as_a_run(self):
        places = [('page', '9'), ('page', '3'), ('page', '5'), ('page', '4')]
        self.assertEqual(places_label(places, chinese=True), '第 3–5、9 页')
        self.assertEqual(places_label(places), 'pages 3–5, 9')
        self.assertEqual(places_label([]), '')

    def test_how_far_a_request_reads(self):
        self.assertEqual(last_page_in('根据第 9 页和第 12 页出题'), 12)
        self.assertIsNone(last_page_in('总结第三章'))


class TheWholeReport(Reports):
    def test_every_section_has_the_pages_and_the_list_names_them(self):
        result = self.report(sources(), outline=['竞争性抑制剂', '米氏方程 Km'])
        text = self.shown()
        self.assertEqual(len(self.model.steps['block']), 2)
        self.assertEqual(len(self.model.steps['section']), 2)
        self.assertIn(SAID[12], self.model.steps['section'][0]['text'])
        self.assertIn(SAID[3], self.model.steps['section'][1]['text'])
        self.assertIn('《讲义.pdf》第 12 页', text)
        self.assertIn('《讲义.pdf》第 3 页', text)
        self.assertIn('参考资料', text)
        self.assertNotIn('未经查证', text)
        self.assertTrue(result)

    def test_the_outline_is_made_from_the_material(self):
        result = self.report(sources())
        self.assertTrue(result.get('outline_preview'))
        (step,) = self.model.steps['decompose']
        self.assertIn('《讲义.pdf》', step['text'])
        # All of it: this step decides what the report is about.
        for number in range(1, PAGES + 1):
            self.assertIn(f'第 {number} 页\n', step['text'])

    def test_a_model_with_a_small_window_reads_the_material_in_parts(self):
        given = TurnSources(
            [TurnSource('at-1', '讲义.pdf', handout())], request='写一份报告', language='zh', window=32_768,
        )
        result = self.report(given)
        self.assertTrue(result.get('outline_preview'))
        parts = self.model.steps['part']
        self.assertGreater(len(parts), 1)
        read = ''.join(step['text'] for step in parts)
        for number in range(1, PAGES + 1):
            self.assertIn(f'第 {number} 页\n', read)
        (step,) = self.model.steps['decompose']
        for part in range(1, len(parts) + 1):
            self.assertIn(f'第 {part} 部分的要点', step['text'])
        self.assertLess(len(step['text']), 5_000)

    def test_a_confirmed_outline_keeps_to_the_pages_that_were_asked_for(self):
        given = TurnSources([TurnSource('at-1', '讲义.pdf', handout())], request='根据第 3 页写一份报告', language='zh')
        self.report(given, outline=['引子', '别构酶'])
        for step in self.model.steps['block']:
            self.assertIn('《讲义.pdf》第 3 页\n', step['text'])
            self.assertNotIn('《讲义.pdf》第 1 页\n', step['text'])
            self.assertIn('用户的请求指定了第 3 页', step['system'])
        self.report(sources(), outline=['引子'])
        self.assertNotIn('用户的请求指定了', self.model.steps['block'][-1]['system'])

    def test_what_the_learner_wants_and_what_was_said_reach_the_steps(self):
        self.report(sources(), background='刚才聊的是别构酶。', wishes='不要用表格。')
        for step in ('decompose',):
            text = self.model.steps[step][0]['text']
            self.assertIn('刚才聊的是别构酶。', text)
            self.assertIn('不要用表格。', text)
        self.report(sources(), outline=['竞争性抑制剂'], background='刚才聊的是别构酶。', wishes='不要用表格。')
        for step in ('block', 'intro', 'section', 'conclusion'):
            row = self.model.steps[step][0]
            self.assertIn('不要用表格。', row['system'] + row['text'], step)

    def test_a_step_looks_only_where_the_learner_allows_it(self):
        """The rule "call a tool first" had the last word, and "don't go online" was not in the request."""
        self.report(sources(), outline=['竞争性抑制剂'], wishes='不要联网，用你自己的知识。')
        self.report(sources(), outline=['竞争性抑制剂'], wishes='Do not go online.', language='en')
        for step, wish, rule in zip(self.model.steps['block'], ('不要联网，用你自己的知识。', 'Do not go online.'),
                                    ('用户说过从哪里找依据时，照他的话做', 'Where the user has said what to rely on')):
            self.assertIn(wish, step['system'])
            self.assertGreater(step['system'].index(wish), step['system'].index(rule))

    def test_what_was_written_from_knowledge_is_kept(self):
        """The program sent it back and asked for a source, whatever the learner had said."""
        first, longer = '已有知识：竞争性抑制可以用底物解除。', '改写得更完整。' * 9
        for second, stays in (('', first), ('见上文。', first), (longer, longer)):
            self.model = Model()
            replies = iter((first, second))

            def reply(system, user, *, usual=self.model.reply, left=replies):
                return ('block', f'``FINISH``\n{next(left)}') if '``APPEND``' in system else usual(system, user)

            self.model.reply = reply
            with mock.patch.object(research.ResearchPipeline, '_use_native_block_tools', lambda *_: True):
                self.report(TurnSources(), outline=['竞争性抑制剂'], wishes='不要联网，用你自己的知识。')
            self.assertEqual(len(self.model.steps['block']), 2)
            self.assertIn(stays, self.model.steps['section'][0]['text'])
        for language, words in (('zh', '用户说过不要联网'), ('en', 'If the user said not to go online')):
            asks = research.ResearchPipeline(language=language, runtime_config={})._t('protocol.finish_without_tool')
            self.assertIn(words, asks)

    def test_what_could_not_be_read_is_said_below_the_outline(self):
        photo = TurnSource('at-2', '照片.pdf', note='PDF has no text layer')
        self.report(sources('写一份报告', photo))
        self.assertIn('《照片.pdf》没能读出来', self.shown())
        self.assertIn('《照片.pdf》没有读出文字', self.model.steps['decompose'][0]['text'])


class WhatIsKeptOfAReport(Reports):
    """A report that broke off goes on where it was, unless its files are others now."""

    def test_another_file_is_another_report(self):
        keys = {given.key for given in (sources(), sources(), sources(text=handout(39)), TurnSources())}
        self.assertEqual(len(keys), 3)
        self.assertEqual(TurnSources().key, '')

    def test_a_page_keeps_its_number_when_the_report_goes_on(self):
        self.model.fail = {'outline', 'intro', 'section', 'conclusion'}
        with self.assertRaises(Exception):
            self.report(sources(), outline=['竞争性抑制剂', '米氏方程 Km'])
        self.assertEqual(len(self.model.steps['block']), 2)
        self.model.fail, before = set(), dict(self.model.steps)
        self.report(sources(), outline=['竞争性抑制剂', '米氏方程 Km'])
        self.assertEqual(self.model.steps['block'], before['block'])  # Neither was researched again.
        self.assertIn('《讲义.pdf》第 12 页', self.shown())
        self.report(sources(text=handout(39)), outline=['竞争性抑制剂', '米氏方程 Km'])
        self.assertEqual(len(self.model.steps['block']), 4)


class TheRequestItself(unittest.TestCase):
    """What :class:`DeepResearchCapability` makes of a turn before a pipeline runs."""

    def run_with(self, given: TurnSources, *, message='根据附件写一份报告', attachments=(), config=None, opened=None, metadata=None,
                 result=None):
        calls, stream = [], StreamBus()

        class Pipeline:
            def __init__(self, **options):
                calls.append(options)

            async def run(self, **options):
                calls.append(options)
                return result or {}

        async def found(_context, **options):
            calls.append(options)
            return given

        context = UnifiedContext(
            session_id='s', user_message=message, language='zh', attachments=list(attachments), metadata=metadata or {},
            config_overrides=config or {'mode': 'report', 'depth': 'quick'})
        with mock.patch.object(research_capability, 'ResearchPipeline', Pipeline), \
                mock.patch.object(research_capability, 'turn_sources', found), \
                mock.patch.object(research_capability, '_open_document', lambda _context: opened), \
                mock.patch.object(research_capability, 'get_llm_config', lambda: LLM), \
                mock.patch.object(research_capability, 'load_config_with_main', lambda _name: {}):
            asyncio.run(research_capability.DeepResearchCapability().run(context, stream))
        said = ''.join(event.content for event in stream._history if event.type.value == 'content')
        self.events = [(event.type.value, event.metadata) for event in stream._history]
        return calls, said

    def test_a_file_that_nobody_can_read_is_no_report_about_something_else(self):
        unread = TurnSources([TurnSource('at-1', '照片.pdf', note='no text layer')], request='根据附件写一份报告', language='zh')
        calls, said = self.run_with(unread)
        self.assertEqual(len(calls), 1)  # The sources were looked for, and no report was begun.
        self.assertIn('《照片.pdf》没能读出来', said)
        picture = Attachment(type='image', id='1-e01', base64='AA==')
        self.assertEqual(len(self.run_with(unread, attachments=[picture])[0]), 3)
        named = TurnSources(unread.all, request='根据附件写一份关于酶抑制的报告', language='zh')
        self.assertEqual(len(self.run_with(named)[0]), 3)

    def test_the_document_that_is_open_is_a_source(self):
        opened = SimpleNamespace(id='rd-1', label='第三章')
        calls, _ = self.run_with(sources(), opened=opened)
        self.assertIs(calls[0]['opened'], opened)
        self.assertFalse(calls[0]['goes_on'])

    def test_a_confirmed_outline_goes_on_with_the_files_of_the_request(self):
        """And with its pages, which the model may have left out of the topic."""
        confirmed = {'mode': 'report', 'depth': 'quick', 'confirmed_outline': [{'title': '抑制', 'overview': ''}]}
        calls, _ = self.run_with(sources(), message='研究酶的抑制', config=confirmed, metadata={
            '_learner_messages': ['你好', '[Workspace Context]\n第 1 页\n\n[User Question]\n根据第 12 到 14 页写一份报告']})
        self.assertTrue(calls[0]['goes_on'])
        self.assertEqual(calls[0]['request'], '根据第 12 到 14 页写一份报告')
        self.assertEqual([row.title for row in calls[-1]['confirmed_outline']], ['抑制'])
        calls, _ = self.run_with(sources(), config=confirmed)
        self.assertEqual(calls[0]['request'], '')  # Then the topic is all there is.

    def test_the_confirmation_brings_back_which_request_the_outline_was_for(self):
        """Something else may have been asked before the learner confirmed it."""
        plan = {'outline_preview': True, 'topic': '酶的抑制', 'sub_topics': []}
        self.run_with(sources(), message='[Page]\n第 1 页', result=plan, metadata={
            'turn_id': 'turn-1', 'learner_message': '根据第 12 到 14 页写一份报告'})
        config = self.events[-1][1]['research_config']
        self.assertEqual(config['outline_origin'], {'turn_id': 'turn-1', 'request': '根据第 12 到 14 页写一份报告'})

        changed = [{'title': '抑制', 'overview': ''}, {'title': '我加的一节', 'overview': '看图'}]
        calls, _ = self.run_with(sources(), config={**config, 'confirmed_outline': changed}, metadata={
            '_learner_messages': ['根据第 12 到 14 页写一份报告', '什么是别构？']})
        self.assertEqual(calls[0]['request'], '根据第 12 到 14 页写一份报告')
        # The page draws the report under this outline, also after a reload.
        self.assertEqual(self.events[0][0], 'progress')
        self.assertEqual(self.events[0][1]['confirmed_outline'], {'turn_id': 'turn-1', 'sub_topics': changed})

        self.run_with(sources(), message='长' * 5_000, result=plan)
        self.assertEqual(self.events[-1][1]['research_config']['outline_origin'], {'turn_id': '', 'request': ''})

    def test_the_conversation_and_the_wishes_go_along(self):
        calls, _ = self.run_with(sources(), metadata={
            'conversation_context_text': '旧的话。\n' * 3_000 + '刚才聊的是别构酶。',
            '_learner_messages': ['以后回答都不要用表格', '写一份报告'],
        })
        self.assertIn('刚才聊的是别构酶。', calls[-1]['background'])
        self.assertLess(len(calls[-1]['background']), 6_100)
        self.assertIn('表格', calls[-1]['wishes'])

    def test_a_message_with_only_a_file_asks_for_a_report_on_it(self):
        calls, _ = self.run_with(sources(''), message='')
        self.assertTrue(calls[-1]['topic'].strip())


class WhichSourcesAReportIsAbout(unittest.TestCase):
    def test_a_file_of_this_message_goes_before_the_course(self):
        course = TurnSource('wf-1', '课本.pdf', handout(), COURSE, 'material')
        earlier = TurnSource('at-2', '旧讲义.pdf', handout(), EARLIER)
        given = sources('写一份报告', course, earlier)
        self.assertEqual([source.id for source in given.main], ['at-1'])
        self.assertEqual(set(given.index), {'at-1', 'wf-1', 'at-2'})
        self.assertIn('《课本.pdf》', given.listing())


if __name__ == '__main__':
    unittest.main()
