"""A book is planned from all of its materials and written from the pages of each chapter (ADR 0099).

The engine, the compiler, the storage and the reading of the materials are real.
Only the model is replaced, by what it answers to each kind of request.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import os
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))
sys.path.insert(0, str(ROOT / 'tests'))

from fastapi import HTTPException, WebSocketDisconnect  # noqa: E402
from test_book_generation import ABook, Paths  # noqa: E402
from test_material_notes import Model  # noqa: E402

from deeptutor.api.routers import book as book_router  # noqa: E402
from deeptutor.book import engine as engine_module, evidence  # noqa: E402
from deeptutor.book.agents import ideation_agent  # noqa: E402
from deeptutor.book.agents.source_explorer import SourceExplorer  # noqa: E402
from deeptutor.book.agents.spine_synthesizer import SpineSynthesizer  # noqa: E402
from deeptutor.book.blocks import _llm_writer, _rag_helpers, base  # noqa: E402
from deeptutor.book.blocks._rag_helpers import RagLookup, optional_rag_lookup  # noqa: E402
from deeptutor.book.context import build_book_context  # noqa: E402
from deeptutor.book.evidence import PICTURE_ONLY, ChapterSources  # noqa: E402
from deeptutor.book.export import render_book_markdown  # noqa: E402
from deeptutor.book.inputs import BookInputs, IdeationContext  # noqa: E402
from deeptutor.book.materials import BookMaterials  # noqa: E402
from deeptutor.book.models import (  # noqa: E402
    Block, BlockStatus, BlockType, Book, BookProposal, Chapter, ExplorationReport, NotebookRef, Page, PageNote,
    SelectedText, SourceAnchor, SourceChunk, Spine)
from deeptutor.book.storage import BookStorage  # noqa: E402
from deeptutor.learning import material_notes, topic_materials  # noqa: E402
from deeptutor.learning.models import SourcePlace  # noqa: E402
from deeptutor.services.session import source_inventory  # noqa: E402
from deeptutor.tools.builtin import ReadSourceTool  # noqa: E402

SUBJECTS = {12: '米氏常数等于反应速度达到最大速度一半时的底物浓度。', 13: '竞争性抑制剂使米氏常数变大，最大速度不变。',
            200: '酮体在肝脏里生成，在肝外组织里被利用。'}


def file_of(pages: int, *, name: str = '书.pdf', texts: dict[int, str] | None = None, sid: str = 'book-source-0',
            **metadata) -> dict:
    """A PDF as the inputs of a book keep it. Every page has a word of its own."""
    texts = SUBJECTS if texts is None else texts
    units = [{'locator': {'page': page}, 'extraction': 'text',
              'text': texts.get(page, f'第 {page} 页讲标记{page:04d}。' + '糖代谢。' * 120)}
             for page in range(1, pages + 1)]
    return {'id': sid, 'kind': 'workspace_file', 'source_id': name, 'label': name, 'available': True, 'excerpt': '',
            'metadata': {'workspace_id': 'ws', 'path': f'课本/{name}', 'document_sha256': sid, 'units': units, **metadata}}


def pages(first: int, last: int, *, name: str = '书.pdf', material: str = 'book-source-0') -> SourcePlace:
    return SourcePlace(source_id=material, material=material, name=name, label=f'第 {first}–{last} 页',
                       first=['page', str(first)], last=['page', str(last)])


def labels(anchors) -> list[str]:
    return [anchor.place.label if anchor.place else anchor.ref for anchor in anchors]


class TakesNotes:
    """The materials are read for real; what the model writes about them comes from :class:`Model`."""

    def setUp(self):
        super().setUp()
        self.model = Model()
        kept: dict[str, object] = {}
        self.patched(mock.patch.object(material_notes, '_keep', kept.__setitem__),
                     mock.patch.object(material_notes, '_kept', kept.get),
                     mock.patch.object(material_notes, '_model', lambda: (200_000, True)),
                     mock.patch.object(material_notes, '_ask_the_model', self.model))

    def patched(self, *patches):
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    @staticmethod
    async def read(inputs: BookInputs) -> BookMaterials:
        materials = BookMaterials(inputs, language='zh')
        await materials.begin()
        await materials.wait()
        return materials


class EverythingThatWasChosen(TakesNotes, unittest.TestCase):
    def test_a_file_has_a_passage_for_every_page_with_the_place_to_open(self):
        materials = BookMaterials(BookInputs(source_refs=[file_of(300)]), language='zh')
        self.assertEqual([chunk.place.label for chunk in materials.chunks], [f'第 {page} 页' for page in range(1, 301)])
        chunk = materials.chunks[11]
        self.assertEqual((chunk.text, chunk.place.name, chunk.place.source_id),
                         (SUBJECTS[12], '书.pdf', 'book-source-0'))
        self.assertEqual(chunk.metadata['locator'], {'page': 12})

    def test_a_page_with_only_a_picture_is_no_empty_page(self):
        source = file_of(3)
        source['metadata']['units'][1].update(text='', assets=[{'id': 'a1'}])
        source['metadata']['units'][2].update(text='')
        chunks = BookMaterials(BookInputs(source_refs=[source]), language='zh').chunks
        self.assertEqual([chunk.text for chunk in chunks][1:], [PICTURE_ONLY])

    def test_notes_chats_and_goals_are_materials_like_the_files(self):
        manager = mock.Mock()
        manager.get_records_by_references.return_value = [{'title': '错题', 'output': '抑制剂分三种。', 'summary': '摘要'}]
        inputs = BookInputs(texts=[SelectedText(id='nb-1', name='课堂笔记', text='酶降低活化能。')],
                            notebook_refs=[NotebookRef(notebook_id='n')],
                            chat_history=[{'role': 'user', 'content': '什么是辅酶？'}])
        with mock.patch('deeptutor.services.notebook.notebook_manager', manager):
            chunks = BookMaterials(inputs, language='zh').chunks
        self.assertEqual([(chunk.place.name, chunk.text) for chunk in chunks],
                         [('课堂笔记', '酶降低活化能。'), ('错题', '抑制剂分三种。'), ('对话记录', 'user: 什么是辅酶？')])
        # Only a file has an original that the reader can open.
        self.assertEqual({chunk.place.source_id for chunk in chunks}, {''})

    def test_a_book_from_before_still_has_its_materials(self):
        inputs = BookInputs(source_refs=[file_of(2)], grounded_source_context='## 笔记\n酶降低活化能。')
        chunks = BookMaterials(inputs, language='zh').chunks
        self.assertEqual([chunk.place.name for chunk in chunks], ['书.pdf', '书.pdf', '所选资料'])
        general = BookInputs(source_inventory={'workspace_id': 'ws'}, source_context='Nothing has been read.')
        self.assertEqual(BookMaterials(general, language='zh').chunks, [])

    def test_the_plan_gets_notes_on_every_page(self):
        async def plan():
            materials = await self.read(BookInputs(source_refs=[file_of(300), file_of(
                4, name='讲义.pdf', sid='book-source-1', texts={1: '磷酸戊糖途径。'})]))
            return materials, materials.told(about='酶')

        materials, told = asyncio.run(plan())
        self.assertIn('## A = 书.pdf（300 页）', told)
        self.assertIn('## B = 讲义.pdf（4 页）', told)
        self.assertIn('磷酸戊糖途径。', told)
        marks = {f'标记{page:04d}' for page in range(1, 301) if page not in SUBJECTS}
        self.assertEqual(marks - set(re.findall(r'标记\d+', told)), set())
        self.assertIn('"source_pages"', told)
        self.assertEqual(materials.skimmed, [])
        self.assertEqual([place.label for place in materials.places(['A12-14', 'B2', 'C7'])], ['第 12–14 页', '第 2 页'])

    def test_what_nobody_has_read_is_said(self):
        self.model.answers = [RuntimeError('offline')] * 100
        materials = asyncio.run(self.read(BookInputs(source_refs=[file_of(120)])))
        self.assertEqual(materials.skimmed, ['书.pdf 第 1–120 页'])
        self.assertIn('没有通读，只有标题', materials.told(about=''))

    def test_pages_without_a_chapter_and_chapters_without_pages(self):
        materials = asyncio.run(self.read(BookInputs(source_refs=[file_of(60)])))
        chapters = [Chapter(title='动力学', places=materials.places(['A1-30'])), Chapter(title='应用')]
        self.assertEqual([note.place.label for note in materials.left_out(chapters)], ['第 31–60 页'])
        ends = materials.loose_ends(chapters)
        self.assertIn('没有任何一章用到的页：A31-60', ends)
        self.assertIn('没有写明资料页的章：应用', ends)
        chapters[1].places = materials.places('A31-60')
        self.assertEqual((materials.left_out(chapters), materials.loose_ends(chapters)), ([], ''))

    def test_what_stands_on_the_pages_without_a_chapter(self):
        """The reader decides whether a topic is missing or only the index."""
        materials = asyncio.run(self.read(BookInputs(source_refs=[file_of(60)])))
        front, back = materials.left_out([Chapter(title='动力学', places=materials.places(['A7-54']))])
        self.assertEqual((front.place.label, front.title), ('第 1–6 页', '小节1、小节4'))
        # More than three say no more than where they begin.
        self.assertEqual((back.place.label, back.title), ('第 55–60 页', '小节55、小节58'))
        *_, back = materials.left_out([Chapter(title='动力学', places=materials.places(['A1-30']))])
        self.assertEqual(back.title, '小节31、小节34、小节37…')

    def test_the_headings_stand_for_a_text_that_nobody_had_to_shorten(self):
        texts = {1: '# 酶\n酶降低活化能。', 20: '# 糖代谢\n糖酵解有十步。'}
        materials = asyncio.run(self.read(BookInputs(source_refs=[file_of(30, texts=texts)])))
        self.assertEqual(self.model.asked, [])
        rest, = materials.left_out([Chapter(title='酶', places=materials.places(['A1-15']))])
        self.assertEqual((rest.place.label, rest.title), ('第 16–30 页', '酶、糖代谢'))

    def test_an_outline_that_names_no_pages_leaves_none_out(self):
        materials = asyncio.run(self.read(BookInputs(source_refs=[file_of(60)])))
        self.assertEqual(materials.left_out([Chapter(title='动力学'), Chapter(title='应用')]), [])


class WhatAChapterIsWrittenFrom(unittest.TestCase):
    def report(self, source: dict, *notes: tuple[int, int, str, str]) -> ExplorationReport:
        return ExplorationReport(
            chunks=BookMaterials(BookInputs(source_refs=[source]), language='zh').chunks,
            page_notes=[PageNote(place=pages(first, last), title=title, text=text) for first, last, title, text in notes])

    def sources(self, report, *places, **chapter) -> ChapterSources:
        chapter = {'title': '酶动力学', 'learning_objectives': ['解释米氏常数'], **chapter}
        return ChapterSources(report, Chapter(places=list(places), **chapter), language='zh')

    def test_its_own_pages_come_before_others_with_the_same_words(self):
        # The table of contents has the word more often than the page about it.
        texts = {3: '目录：米氏常数、米氏常数的测定、米氏常数的意义。', 12: SUBJECTS[12]}
        sources = self.sources(self.report(file_of(300, texts=texts)), pages(12, 40))
        found, = sources.passages('米氏常数', room=160)
        self.assertEqual((found.chunk.place.label, found.text), ('第 12 页', f'[书.pdf 第 12 页] {SUBJECTS[12]}'))
        # What has room beside it stands in the order of the pages.
        both = sources.passages('米氏常数', room=600)
        self.assertEqual([passage.chunk.place.label for passage in both], ['第 3 页', '第 12 页'])

    def test_what_is_said_elsewhere_in_the_book_is_found_too(self):
        sources = self.sources(self.report(file_of(300)), pages(12, 40))
        found = sources.passages('酮体在哪里生成、在哪里利用', room=600)
        self.assertIn('第 200 页', [passage.chunk.place.label for passage in found])

    def test_a_chinese_chapter_finds_its_pages_in_an_english_textbook(self):
        texts = {page: f'Page {page} is about carbohydrates and nothing else. ' * 12 for page in range(1, 61)}
        texts[12] = 'Km is the substrate concentration at half of the maximal velocity.'
        texts[13] = 'A competitive inhibitor raises the apparent Km.'
        report = self.report(file_of(60, texts=texts), (12, 12, '米氏常数的定义', '最大速度一半时的底物浓度'),
                             (13, 13, '竞争性抑制', '表观米氏常数变大'), (14, 60, '糖类', '分类'))
        sources = self.sources(report, pages(12, 60))
        found = sources.passages('竞争性抑制剂怎样改变酶促反应', room=600)
        self.assertEqual(found[0].chunk.place.label, '第 13 页')
        self.assertIn('raises the apparent Km', found[0].text)

    def test_a_prompt_gets_no_more_than_it_has_room_for(self):
        texts = {page: f'米氏常数第 {page} 种测定方法。' + '双倒数作图。' * 300 for page in range(1, 11)}
        sources = self.sources(self.report(file_of(10, texts=texts)), pages(1, 10))
        found = sources.passages('米氏常数', room=1_500)
        self.assertGreater(len(found), 1)
        self.assertLess(sum(evidence.tokens_in(passage.text) for passage in found), 1_600)

    def test_the_reader_is_told_the_pages_as_runs(self):
        texts = {page: f'米氏常数的第 {page} 点。' for page in (12, 13, 14, 20)}
        sources = self.sources(self.report(file_of(30, texts=texts)), pages(12, 20))
        found = sources.passages('米氏常数', room=2_000)
        self.assertEqual(labels(sources.anchors([*found, *found])), ['第 12–14 页', '第 20 页'])
        searched = SourceChunk(chunk_id='k', source='kb', kb_name='生化', ref='doc-1', text='酶')
        anchors = sources.anchors([evidence.Passage(searched, '酶'), *found])
        self.assertEqual((labels(anchors)[-1], anchors[-1].kb_name), ('doc-1', '生化'))

    def test_the_notes_on_its_pages_or_the_ones_that_speak_of_it(self):
        report = self.report(file_of(40), (1, 10, '蛋白质', '一级结构'), (11, 20, '酶动力学', '米氏常数'), (21, 40, '糖', '分类'))
        self.assertEqual(self.sources(report, pages(12, 25)).notes(room=500), ['酶动力学｜米氏常数', '糖｜分类'])
        # A chapter that the learner has added names no pages.
        self.assertEqual(self.sources(report).notes(room=500), ['酶动力学｜米氏常数'])

    def test_a_material_that_has_changed_leaves_no_wrong_pages(self):
        sources = self.sources(self.report(file_of(10)), pages(12, 40))
        self.assertEqual(sources.notes(room=500), [])
        self.assertEqual(self.sources(None, pages(1, 2)).passages('酶', room=500), [])


class ThePlanOfTheChapters(TakesNotes, unittest.TestCase):
    """The real planner. Its model answers with an outline and hears what is missing in it."""

    def planned(self, *replies: dict, request: str = '') -> tuple[Spine, list[str]]:
        asked: list[str] = []
        answers = list(replies)

        class Planner(SpineSynthesizer):
            def __init__(self):
                self.language, self.max_rounds, self.critique_enabled = 'zh', 2, True

            def get_prompt(self, key, *_args):
                from deeptutor.book.blocks._prompts import load_book_prompts
                return load_book_prompts('spine_synthesizer', 'zh').get(key)

            async def _ask(self, *, user_prompt, read, **_kwargs):
                asked.append(user_prompt)
                return read(json.dumps(answers.pop(0), ensure_ascii=False))

        async def plan():
            materials = await self.read(BookInputs(source_refs=[file_of(60)]))
            report = ExplorationReport(chunks=materials.chunks, page_notes=materials.page_notes)
            return await Planner().synthesize(
                book_id='b1', proposal=BookProposal(title='生化'), exploration=report, materials=materials,
                request=request)

        return asyncio.run(plan()), asked

    def test_the_chapters_stay_in_the_order_in_which_the_model_wrote_them(self):
        """They were sorted by the graph. Turned round, it put the first chapter of a lecture last."""
        chapters = {'buffers': '水与缓冲体系', 'proteins': '蛋白质', 'enzymes': '酶', 'metabolism': '代谢'}
        builds_on = (('proteins', 'buffers'), ('enzymes', 'proteins'), ('metabolism', 'enzymes'))
        for turned in (False, True):  # "A depends_on B" can be read both ways, and models write both.
            outline = {
                'concept_graph': {'nodes': [{'id': name, 'label': name} for name in chapters], 'edges': [
                    {'src': later if turned else earlier, 'dst': earlier if turned else later, 'relation': 'depends_on'}
                    for later, earlier in builds_on]},
                'chapters': [{'title': title, 'covers': [name], 'source_pages': ['A1-60']}
                             for name, title in chapters.items()]}
            spine, _ = self.planned(outline, {'verdict': 'ok', 'issues': []})
            self.assertEqual([chapter.title for chapter in spine.chapters], list(chapters.values()), turned)
            # The arrows of the map on the first page follow the reader as well.
            names = {node.id: node.label for node in spine.concept_graph.nodes}
            self.assertEqual([(names[edge.src], names[edge.dst]) for edge in spine.concept_graph.edges
                              if edge.relation == 'depends_on'],
                             [('水与缓冲体系', '蛋白质'), ('蛋白质', '酶'), ('酶', '代谢')], turned)

    def test_every_step_hears_the_learner_and_not_only_the_proposal(self):
        outline = {'chapters': [{'title': '动力学', 'source_pages': ['A1-60']}]}
        _, asked = self.planned(outline, {'verdict': 'revise', 'issues': [{'detail': '章数不对'}]}, outline,
                                request='每一章讲义对应书里的一章')
        self.assertEqual(['learner_request: 每一章讲义对应书里的一章' in prompt for prompt in asked], [True] * 3)

    def test_a_book_with_many_chapters_has_room_in_the_reply(self):
        limits: list[int] = []

        class Planner(SpineSynthesizer):
            def __init__(self):
                self.language, self.max_rounds = 'zh', 1

            def get_prompt(self, *_args):
                return None

            def get_max_tokens(self):
                return 12_000

            async def stream_llm(self, *, max_tokens, **_kwargs):
                limits.append(max_tokens)
                yield '{"chapters": [{"title": "酶"}]}'

        for count in (3, 30):
            asyncio.run(Planner().synthesize(
                book_id='b1', proposal=BookProposal(title='生化', estimated_chapters=count), exploration=None))
        # Six chapters took a real model 6,700 tokens.
        self.assertEqual(limits[0], 12_000)
        self.assertGreater(limits[1], 30 * 1_200)

    def test_the_learner_can_have_a_chapter_for_every_chapter_of_the_lecture(self):
        read = ideation_agent.IdeationAgent._coerce_proposal
        for said, kept in ((12, 12), ('12', 12), (None, 4), (500, 60)):
            proposal = read({'title': '生化', 'estimated_chapters': said}, IdeationContext(user_intent='十二章'))
            self.assertEqual(proposal.estimated_chapters, kept, said)

    def test_every_chapter_keeps_its_pages(self):
        first = {'chapters': [{'title': '动力学', 'source_pages': ['A1-30']}, {'title': '应用'}]}
        better = {'chapters': [{'title': '动力学'}, {'title': '应用', 'source_pages': ['A31-58']}]}
        spine, asked = self.planned(first, {'verdict': 'revise', 'issues': [{'detail': '第 31 页以后没有写'}]}, better,
                                    {'verdict': 'ok', 'issues': []})
        # The one who looks through the draft hears what the program has counted.
        self.assertIn('没有任何一章用到的页：A31-60', asked[1])
        self.assertIn('没有写明资料页的章：应用', asked[1])
        # The revision said nothing about the pages of the first chapter.
        self.assertEqual([[place.label for place in chapter.places] for chapter in spine.chapters],
                         [['第 1–30 页'], ['第 31–58 页']])
        for prompt in asked[:3]:
            self.assertIn('标记0058', prompt)

    def test_pages_that_are_left_out_are_kept_with_the_outline(self):
        spine, _ = self.planned({'chapters': [{'title': '动力学', 'source_pages': 'A1-30'}, {'title': '应用'}]},
                                {'verdict': 'ok', 'issues': []})
        self.assertEqual([note.place.label for note in spine.left_out], ['第 31–60 页'])

    def test_passages_go_into_the_plan_only_where_nobody_took_notes(self):
        report = ExplorationReport(chunks=[
            SourceChunk(chunk_id='1', source='workspace_file', text='第一页', place=pages(1, 1)),
            SourceChunk(chunk_id='2', source='kb', kb_name='生化', text='知识库里的一段')])
        render = SpineSynthesizer._render_chunks
        self.assertEqual(render(report), '- [生化] 知识库里的一段')
        report.skimmed = ['书.pdf 第 1 页']
        self.assertIn('第一页', render(report))


class AnEngine(TakesNotes, ABook):
    """The real engine. Its model proposes a book of two chapters and names the pages of each."""

    source_pages = (['A1-30'], ['A31-40'])

    def setUp(self):
        super().setUp()

        async def propose(_self, **_kwargs):
            return BookProposal(title='生化', estimated_chapters=2)

        self.outline_prompts = []

        async def ask(_self, *, read, user_prompt='', stage='', **_kwargs):
            self.outline_prompts.append(user_prompt)
            if 'critique' in stage:
                return {'verdict': 'ok', 'issues': []}
            first, second = self.source_pages
            return read(json.dumps({'chapters': [
                {'title': '动力学', 'source_pages': first}, {'title': '应用', 'source_pages': second}]}))

        self.patched(mock.patch.object(engine_module, 'apply_book_model_snapshot'),
                     mock.patch.object(ideation_agent.IdeationAgent, '__init__', lambda *_a, **_k: None),
                     mock.patch.object(ideation_agent.IdeationAgent, 'process', propose),
                     mock.patch.object(SourceExplorer, '__init__', self.explorer),
                     mock.patch.object(SourceExplorer, 'get_model', lambda _self: 'm'),
                     mock.patch.object(SpineSynthesizer, '__init__', self.planner),
                     mock.patch.object(SpineSynthesizer, '_ask', ask))

    @staticmethod
    def explorer(agent, *, language):
        agent.language, agent.binding, agent.max_queries = language, 'openai', 4
        agent.skipped_knowledge_bases, agent.failed_knowledge_bases = [], {}

    @staticmethod
    def planner(agent, *, language):
        from deeptutor.book.blocks._prompts import load_book_prompts

        agent.language, agent.max_rounds, agent.critique_enabled = language, 2, True
        agent.prompts = load_book_prompts('spine_synthesizer', 'zh')
        agent.get_prompt = agent.prompts.get


class TheWholeWay(AnEngine):
    """From the request to the written page."""

    def setUp(self):
        super().setUp()
        self.inputs = BookInputs(source_refs=[file_of(60)], source_mode='materials', texts=[], language='zh',
                                 user_intent='学会酶动力学')

        async def inputs(**_kwargs):
            return self.inputs, IdeationContext()

        self.patched(mock.patch.object(engine_module, 'build_book_inputs', inputs))

    async def created(self):
        book, _ = await self.engine.create_book(user_intent='学会酶动力学', source_refs=[{}], language='zh')
        return book

    async def test_the_materials_are_read_while_the_learner_looks_at_the_proposal(self):
        self.model.gate = asyncio.Event()
        book = await self.created()
        while not self.model.asked:
            await asyncio.sleep(0.01)
        self.model.gate.set()
        _, spine = await self.engine.confirm_proposal(book_id=book.id)
        # Read once: what had been begun is what the outline waited for.
        prompts = [prompt for _, prompt, _ in self.model.asked]
        self.assertEqual(len(prompts), len(set(prompts)))
        self.assertEqual([[place.label for place in chapter.places] for chapter in spine.chapters],
                         [['第 1–30 页'], ['第 31–40 页']])
        for prompt in self.outline_prompts:
            self.assertIn('learner_request: 学会酶动力学', prompt)
        report = self.storage.load_exploration(book.id)
        self.assertEqual(report.skimmed, [])
        self.assertEqual(sum(len(note.text) > 0 for note in report.page_notes), len(report.page_notes))

    async def test_a_draft_that_is_thrown_away_is_not_read_any_further(self):
        self.model.gate = asyncio.Event()
        book = await self.created()
        while not self.model.asked:
            await asyncio.sleep(0.01)
        reading, = self.engine._book_operations[book.id]
        reading.cancel()
        self.model.gate.set()
        await asyncio.gather(reading, return_exceptions=True)
        self.assertTrue(reading.cancelled())
        self.assertNotIn(reading, self.engine._book_operations.get(book.id, ()))

    async def test_the_page_hears_how_far_the_reading_is(self):
        from deeptutor.book.event_hub import get_book_bus

        self.model.gate = asyncio.Event()
        book = await self.created()
        heard = []
        bus = get_book_bus(book.id)
        emit = bus.emit

        async def listen(event, *args, **kwargs):
            heard.append(event)
            return await emit(event, *args, **kwargs)

        with mock.patch.object(bus, 'emit', listen):
            waiting = asyncio.create_task(self.engine.confirm_proposal(book_id=book.id))
            # Half of the notes are written. The model is still at it.
            while not any(event.metadata.get('pages_read') for event in heard):
                await asyncio.sleep(0.01)
            self.model.gate.set()
            await waiting
        told = [(event.metadata.get('pages_read'), event.metadata.get('page_count')) for event in heard
                if 'materials_reading' in str(event)]
        self.assertEqual(told[-2:], [(30, 60), (None, None)])

    async def test_the_overview_names_the_pages_that_are_in_no_chapter(self):
        book = await self.created()
        await self.engine.confirm_proposal(book_id=book.id)
        await self.engine.confirm_spine(book_id=book.id, auto_compile=False)
        spine = self.storage.load_spine(book.id)
        self.assertEqual([note.place.label for note in spine.left_out], ['第 41–60 页'])
        overview = json.dumps([page.model_dump(mode='json') for page in self.storage.list_pages(book.id)],
                              ensure_ascii=False)
        self.assertIn('**书.pdf** 第 41–60 页', overview)

    async def test_a_chapter_that_the_learner_makes_of_them_is_counted(self):
        book = await self.created()
        _, spine = await self.engine.confirm_proposal(book_id=book.id)
        self.assertEqual([note.title for note in spine.left_out], ['小节40、小节43、小节46…'])
        spine.chapters.append(Chapter(title='糖代谢', places=[note.place for note in spine.left_out], order=2))
        await self.engine.confirm_spine(book_id=book.id, edited_spine=spine, auto_compile=False)
        self.assertEqual(self.storage.load_spine(book.id).left_out, [])


class WhatTheWriterSees(unittest.TestCase):
    """Every block of a page is written from the text of its sources."""

    def setUp(self):
        self.asked: list[tuple[str, str]] = []
        self.replies: list[str] = []

        async def text(*, user_prompt, system_prompt, outcome=None, **_kwargs):
            self.asked.append((system_prompt, user_prompt))
            return self.replies.pop(0) if self.replies else '### 小节\n\n米氏常数是底物浓度。'

        patch = mock.patch.object(_llm_writer, 'llm_text', text)
        patch.start()
        self.addCleanup(patch.stop)
        materials = BookMaterials(BookInputs(source_refs=[file_of(60)]), language='zh')
        self.report = ExplorationReport(chunks=materials.chunks, page_notes=[
            PageNote(place=pages(12, 13), title='米氏方程', text='米氏常数的定义；竞争性抑制')])
        self.chapter = Chapter(id='c1', title='酶动力学', learning_objectives=['解释米氏常数'], places=[pages(12, 13)])

    def context(self, kind: BlockType, *, report=None, blocks=(), **params) -> base.BlockContext:
        block = Block(type=kind, params=params)
        sources = ChapterSources(self.report if report is None else report, self.chapter, language='zh')
        return base.BlockContext(book_id='b1', chapter=self.chapter, page=Page(book_id='b1', blocks=[*blocks, block]),
                                 block=block, language='zh', sources=sources)

    def written(self, kind: BlockType, **options) -> Block:
        context = self.context(kind, **options)
        return asyncio.run(base.get_block_registry().get(kind).generate(context))

    def test_a_section_and_each_of_its_parts(self):
        self.replies = [json.dumps({'subsections': [
            {'heading': '米氏常数的定义'}, {'heading': '竞争性抑制'}]}, ensure_ascii=False)]
        other = Block(type=BlockType.SECTION, params={'focus': '酶的调节'})
        block = self.written(BlockType.SECTION, focus='米氏常数与抑制剂', blocks=[other])
        self.assertEqual((block.status, block.metadata['used_rag']), (BlockStatus.READY, True))
        (_, plan), *parts = self.asked
        self.assertIn('米氏方程｜米氏常数的定义；竞争性抑制', plan)
        self.assertIn(SUBJECTS[12], plan)
        self.assertIn('- [section] 酶的调节\n→ [section] 米氏常数与抑制剂', plan)
        self.assertEqual(len(parts), 2)
        for (_, prompt), page in zip(parts, (12, 13)):
            self.assertIn(f'[书.pdf 第 {page} 页] {SUBJECTS[page]}', prompt)
            self.assertIn('不要说成是资料里写的', prompt)
        self.assertEqual(labels(block.source_anchors)[0], '第 12–13 页')

    def test_the_short_blocks_too(self):
        cards = json.dumps({'cards': [{'front': '米氏常数', 'back': '一种底物浓度'}]}, ensure_ascii=False)
        events = json.dumps({'events': [{'date': '1913', 'title': '米氏方程'}]}, ensure_ascii=False)
        code = json.dumps({'language': 'python', 'code': 'print(1)', 'explanation': '一'}, ensure_ascii=False)
        for kind, reply in ((BlockType.TEXT, '正文'), (BlockType.CALLOUT, '记住'), (BlockType.FLASH_CARDS, cards),
                            (BlockType.TIMELINE, events), (BlockType.CODE, code)):
            with self.subTest(kind.value):
                self.asked, self.replies = [], [reply]
                block = self.written(kind, focus='米氏常数的定义')
                self.assertEqual((block.status, block.metadata.get('used_rag')), (BlockStatus.READY, True), block.error)
                self.assertIn(SUBJECTS[12], self.asked[0][1])
                self.assertIn('第 12', labels(block.source_anchors)[0])

    def test_a_drawing_has_the_text_and_not_only_the_title(self):
        from deeptutor.agents.visualize.models import VisualizationAnalysis

        drawn = []

        async def draw(_self, *, user_input, history_context, render_mode):
            drawn.append(history_context)
            return (VisualizationAnalysis(render_type='svg', description='让学习者看出……', caption='半最大速率处即 Km。'),
                    SimpleNamespace(optimized_code='<svg/>', changed=False, review_notes=''))

        config = SimpleNamespace(api_key='', base_url='', api_version='', model='m', max_tokens=None, context_window=None)
        with mock.patch('deeptutor.agents.visualize.pipeline.VisualizePipeline.__init__', lambda *_a, **_k: None), \
                mock.patch('deeptutor.agents.visualize.pipeline.VisualizePipeline.draw', draw), \
                mock.patch('deeptutor.services.llm.config.get_llm_config', lambda: config):
            for kind in (BlockType.FIGURE, BlockType.INTERACTIVE):
                block = self.written(kind, focus='米氏常数')
                self.assertEqual(block.status, BlockStatus.READY, block.error)
                self.assertTrue(block.metadata['used_rag'])
                # The brief for the drawing is not what stands below it.
                self.assertEqual(block.payload['caption'], '半最大速率处即 Km。')
        self.assertEqual(len(drawn), 2)
        for context in drawn:
            self.assertIn(SUBJECTS[12], context)
            self.assertIn('- 解释米氏常数', context)

    def test_the_questions_are_about_the_page_and_its_sources(self):
        seen = {}

        class Pipeline:
            def __init__(self, **_kwargs):
                pass

            async def run(self, *, sources, **_kwargs):
                seen['sources'] = sources
                return {'summary': {'results': [{'qa_pair': {'question': '米氏常数是什么？'}}]}}

        section = Block(type=BlockType.SECTION, status=BlockStatus.READY, payload={
            'subsections': [{'heading': '定义', 'body': '米氏常数记作 Km。'}]})
        unwritten = Block(type=BlockType.SECTION, payload={'intro': '还没有写完'})
        with mock.patch('deeptutor.agents.question.pipeline.QuestionPipeline', Pipeline):
            block = self.written(BlockType.QUIZ, focus='米氏常数', blocks=[section, unwritten])
        self.assertEqual(block.status, BlockStatus.READY, block.error)
        material = seen['sources'].common()
        self.assertIn('米氏常数记作 Km。', material)
        self.assertIn(f'[书.pdf 第 12 页] {SUBJECTS[12]}', material)
        self.assertNotIn('还没有写完', material)

    def test_a_block_without_sources_says_so(self):
        block = self.written(BlockType.TEXT, report=ExplorationReport())
        self.assertEqual((block.status, block.metadata['used_rag'], block.source_anchors), (BlockStatus.READY, False, []))
        self.assertNotIn('资料原文', self.asked[0][1])

    def test_a_page_knows_whether_there_was_anything_to_write_from(self):
        """Only then is a text without sources worth a remark."""
        elsewhere = Chapter(id='c1', title='zz', learning_objectives=['yy'], places=[])
        self.chapter = elsewhere
        nothing_found = self.written(BlockType.TEXT, focus='xx')
        self.assertEqual((nothing_found.metadata['used_rag'], nothing_found.metadata['had_sources']), (False, True))
        no_materials = self.written(BlockType.TEXT, report=ExplorationReport(), focus='xx')
        self.assertEqual((no_materials.metadata['used_rag'], no_materials.metadata['had_sources']), (False, False))
        context = self.context(BlockType.TEXT, report=ExplorationReport())
        context.knowledge_bases = ['生化']
        self.assertTrue(context.has_sources)

    def test_a_text_that_is_written_again_does_not_keep_the_old_origin(self):
        context = self.context(BlockType.TEXT, focus='米氏常数')
        writer = base.get_block_registry().get(BlockType.TEXT)
        block = asyncio.run(writer.generate(context))
        self.assertEqual(labels(block.source_anchors), ['第 12–13 页'])
        context.sources = ChapterSources(ExplorationReport(), self.chapter, language='zh')
        block = asyncio.run(writer.generate(context))
        self.assertEqual((block.status, block.source_anchors), (BlockStatus.READY, []))
        self.assertEqual((block.metadata['used_rag'], block.metadata['had_sources']), (False, False))

    def test_the_plan_of_a_page_has_the_notes_on_its_pages(self):
        from deeptutor.book.agents.page_planner import SectionArchitect

        async def planned(report):
            self.replies = ['{"blocks": [{"type": "section", "focus": "米氏常数"}]}']
            sources = ChapterSources(report, self.chapter, language='zh')
            return await SectionArchitect().plan_blocks_async(self.chapter, sources=sources, language='zh')

        blocks = asyncio.run(planned(self.report))
        self.assertEqual(blocks[0].params['focus'], '米氏常数')
        self.assertIn('米氏方程｜米氏常数的定义；竞争性抑制', self.asked[0][1])
        # A book from a knowledge base alone has the summary of what was found there.
        asyncio.run(planned(ExplorationReport(summary='讲酶的三章')))
        self.assertIn('讲酶的三章', self.asked[1][1])

    def planned(self, blocks: list[dict], allowed: set[BlockType] | None = None) -> list[Block]:
        from deeptutor.book.agents.page_planner import SectionArchitect

        self.replies = [json.dumps({'blocks': blocks}, ensure_ascii=False)]
        return asyncio.run(SectionArchitect().plan_blocks_async(self.chapter, language='zh', allowed=allowed))

    def test_the_brief_of_a_block_reaches_its_writer_whole(self):
        covers = '竞争性、反竞争性、混合型抑制各改变什么；' * 20 + '最后说明不可逆失活。'
        section, figure = self.planned([
            {'type': 'section', 'title': '可逆与不可逆抑制', 'focus': covers},
            {'type': 'figure', 'title': '能垒与平衡', 'focus': '对照两条路径', 'params': {'focus': '只有峰高不同'}},
        ])
        self.assertEqual((section.title, section.params['focus']), ('可逆与不可逆抑制', covers))
        self.assertEqual(figure.params['focus'], '对照两条路径\n只有峰高不同')
        self.assertIn('"title"', self.asked[0][0])

    def test_a_kind_that_the_reader_left_out_is_not_offered(self):
        chosen = {BlockType.SECTION, BlockType.QUIZ}
        plan = [{'type': 'section', 'focus': '米氏常数'}, {'type': 'text', 'title': '不可逆抑制', 'focus': '持续失活'},
                {'type': 'figure', 'focus': '能垒'}, {'type': 'quiz', 'focus': '自测'}]
        # What a short text was to explain is explained in a section, not dropped.
        kinds = [(block.type, block.params['focus']) for block in self.planned(plan, chosen)]
        self.assertEqual(kinds, [(BlockType.SECTION, '米氏常数'), (BlockType.SECTION, '持续失活'),
                                 (BlockType.QUIZ, '自测')])
        told = self.asked[0][0]
        self.assertTrue('- **quiz**' in told and '- **section**' in told and '别的类型都不要用' in told)
        self.assertFalse('- **text**' in told or '- **figure**' in told or 'mindmap / class' in told)
        self.assertEqual([block.type.value for block in self.planned(plan)], ['section', 'text', 'figure', 'quiz'])
        self.assertTrue('- **text**' in self.asked[1][0] and '别的类型都不要用' not in self.asked[1][0])

    def test_a_short_text_is_among_what_a_chapter_may_contain(self):
        from deeptutor.api.routers.book import block_types

        offered = asyncio.run(block_types())['block_types']
        self.assertEqual({row['value'] for row in offered if not row['planner_default']}, set())
        self.assertIn('text', {row['value'] for row in offered})

    def test_a_small_model_gets_less(self):
        with mock.patch.object(evidence, 'current_context_window', lambda: 8_000):
            self.assertEqual(evidence.room_for(5_000), 1_000)
        with mock.patch.object(evidence, 'current_context_window', lambda: 200_000):
            self.assertEqual(evidence.room_for(5_000), 5_000)


class TheKnowledgeBasesAreAskedAgain(unittest.TestCase):
    def looked_up(self, report: ExplorationReport, *, room: int = 5_000):
        asked = []

        async def search(query, names, left):
            asked.append((query, left))
            return RagLookup(text='知识库的新答案', anchors=[SourceAnchor(kind='kb', kb_name='生化', ref='d1')], used=True)

        chapter, block = Chapter(title='酶', places=[pages(1, 60)]), Block(type=BlockType.TEXT)
        context = base.BlockContext(
            book_id='b1', chapter=chapter, page=Page(book_id='b1', blocks=[block]), block=block, language='zh',
            knowledge_bases=['生化'], sources=ChapterSources(report, chapter, language='zh'))
        with mock.patch.object(_rag_helpers, '_search', search):
            return asyncio.run(optional_rag_lookup(query='米氏常数', ctx=context, room=room)), asked

    def test_only_where_the_pages_say_little(self):
        chunk = SourceChunk(chunk_id='1', source='workspace_file', text='米氏常数。' * 700, place=pages(1, 1))
        found, asked = self.looked_up(ExplorationReport(chunks=[chunk]))
        self.assertEqual((asked, len(found.passages)), ([], 1))
        chunk.text = '米氏常数。'
        found, asked = self.looked_up(ExplorationReport(chunks=[chunk]))
        self.assertEqual(len(asked), 1)
        self.assertIn('米氏常数。', found.text)
        self.assertIn('知识库的新答案', found.text)

    def test_the_new_answer_takes_the_place_of_the_old_one(self):
        old = SourceChunk(chunk_id='1', source='kb', kb_name='生化', text='米氏常数，规划时找到的。')
        found, _ = self.looked_up(ExplorationReport(chunks=[old]))
        self.assertEqual((found.text, found.passages), ('知识库的新答案', []))


class TheOriginalBehindAPage(unittest.TestCase):
    """The reader clicks the pages under a text and sees them."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='book-originals-')
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        storage = BookStorage(path_service=Paths(self.folder / 'books'))
        storage.save_book(Book(id='b1', title='生化', language='zh'))
        library = file_of(3, name='精读.pdf', sid='s2', material_id='rm_1', content_workspace_id='ws_2')
        note = {'id': 's3', 'kind': 'notebook', 'source_id': 'n1', 'label': '错题', 'metadata': {}}
        file = file_of(3, sid='s1', document_sha256='ab' * 32)
        storage.save_inputs('b1', BookInputs(source_refs=[file, library, note]))
        self.resolved = SimpleNamespace(engine=SimpleNamespace(storage=storage), is_shared=False)
        shown = SimpleNamespace(to_dict=lambda: {'filename': '书.pdf', 'url': '/files/x'})
        workspaces = SimpleNamespace(binding_by_id=lambda name: name, resolve=lambda _binding, path: self.folder / path,
                                     publish=lambda _binding, _items: [shown])
        for patch in (mock.patch.object(book_router, '_resolve_book_or_404', lambda _id: self.resolved),
                      mock.patch('deeptutor.learning.workspace_sources.current_workspace_id', lambda: 'ws'),
                      mock.patch('deeptutor.services.workspace.get_content_workspace_service', lambda: workspaces)):
            patch.start()
            self.addCleanup(patch.stop)

    @staticmethod
    def open(source_id: str) -> dict:
        return asyncio.run(book_router.open_book_source('b1', source_id))

    def refused(self, source_id: str) -> object:
        with self.assertRaises(HTTPException) as refused:
            self.open(source_id)
        self.assertEqual(refused.exception.status_code, 404)
        return refused.exception.detail

    def test_a_file_is_shown_beside_the_book(self):
        (self.folder / '课本').mkdir()
        (self.folder / '课本' / '书.pdf').write_bytes(b'%PDF')
        self.assertEqual(self.open('s1'), {'item': {'filename': '书.pdf', 'url': '/files/x'}})

    def test_a_file_that_is_gone_says_so(self):
        self.assertEqual(self.refused('s1'), {'code': 'workspace_document_gone'})

    def test_a_document_of_the_reading_library_opens_there(self):
        self.assertEqual(self.open('s2'), {
            'reading': {'material_id': 'rm_1', 'title': '精读.pdf', 'workspace_id': 'ws_2'}})

    def test_nothing_else_is_opened(self):
        for source_id in ('s3', 'unknown'):
            self.assertEqual(self.refused(source_id), 'Material not found')
        # The files are on the computer of the one who made the book.
        self.resolved.is_shared = True
        self.assertEqual(self.refused('s1'), 'Material not found')


class ABookTakenOut(unittest.TestCase):
    """The Markdown says where the text comes from: there is no app to ask."""

    def exported(self, *places, knowledge_bases=(), language='zh') -> str:
        spine = Spine(book_id='b1', chapters=[
            Chapter(id='c1', title='酶', places=list(places)), Chapter(id='c2', title='应用')])
        written = [Page(book_id='b1', chapter_id=chapter.id, title=chapter.title) for chapter in spine.chapters]
        book = Book(id='b1', title='生化', language=language, knowledge_bases=list(knowledge_bases))
        return render_book_markdown(book, spine, written)

    def test_every_chapter_names_its_pages(self):
        text = self.exported(pages(12, 14), pages(18, 20), pages(1, 3, name='讲义.pdf', material='s2'),
                             knowledge_bases=['account:kb:细胞'])
        head, enzymes, use = text.split('\n## ')
        self.assertIn('**来源**：细胞、书.pdf、讲义.pdf', head)
        self.assertIn('**来源**：书.pdf 第 12–14 页、第 18–20 页 · 讲义.pdf 第 1–3 页', enzymes)
        self.assertNotIn('来源', use)

    def test_a_book_without_materials_names_none(self):
        self.assertNotIn('来源', self.exported())

    def test_a_chapter_that_no_material_is_about_says_so(self):
        remark = '你的资料里没有讲到这一章'
        book, page = Book(id='b1', title='生化', language='zh'), Page(book_id='b1', title='应用')
        said = lambda *blocks: remark in render_book_markdown(book, None, [page.model_copy(update={'blocks': blocks})])
        general = Block(type=BlockType.TEXT, metadata={'had_sources': True, 'used_rag': False})
        found = Block(type=BlockType.TEXT, metadata={'had_sources': True}, source_anchors=[SourceAnchor(ref='c1')])
        self.assertTrue(said(general))
        self.assertFalse(said(general, found))
        self.assertFalse(said(Block(type=BlockType.TEXT, metadata={'had_sources': False})))


class AModelThatThinksForMinutes(unittest.IsolatedAsyncioTestCase):
    """The page takes a silent connection for a broken one, and gave up on a good outline."""

    async def told(self, action: dict, **patches) -> list[str]:
        sent, orders = [], [action]

        class Socket:
            headers, cookies, query_params = {}, {}, {}

            async def accept(self):
                pass

            async def close(self):
                pass

            async def receive_json(self):
                if orders:
                    return orders.pop()
                await asyncio.sleep(0.05)
                raise WebSocketDisconnect

            async def send_json(self, data):
                sent.append(data['type'])

        async def admitted(_ws):
            return None

        async def think(**_kwargs):
            await asyncio.sleep(0.2)
            raise ValueError('done')

        engine = SimpleNamespace(create_book=think)
        with mock.patch.object(book_router, '_ALIVE_SECONDS', 0.02), \
                mock.patch.object(book_router, 'get_book_engine', lambda: engine), \
                mock.patch.object(book_router, 'can_create_book', lambda: True), \
                mock.patch('deeptutor.api.routers.auth.ws_require_auth', admitted):
            await book_router.book_websocket(Socket())
        return sent

    async def test_the_page_hears_that_the_work_goes_on(self):
        sent = await self.told({'type': 'create', 'user_intent': '酶'})
        self.assertGreater(sent.count('working'), 1)
        # Not a word more once there is an answer.
        self.assertEqual(sent.index('error'), len(sent) - 1)


class AQuestionAboutAPage(unittest.TestCase):
    """What a conversation can open when the learner asks about a page of a book."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='book-questions-')
        self.addCleanup(folder.cleanup)
        self.storage = BookStorage(path_service=Paths(Path(folder.name)))
        for patch in (mock.patch('deeptutor.book.context.get_book_storage', lambda: self.storage),
                      mock.patch('deeptutor.book.storage.get_book_storage', lambda: self.storage),
                      mock.patch.dict(os.environ, {'DEEPSTEAM_HARNESS_CORE': '1'})):
            patch.start()
            self.addCleanup(patch.stop)
        source = file_of(60)
        source['metadata']['units'][12]['assets'] = [{'id': 'fig-13'}]
        source['metadata']['units'][39]['assets'] = [{'id': 'fig-40'}]
        self.save('b1', '生化', [('p1', '酶动力学', '前一半。\n\n---\n\n后一半。', [pages(12, 20)]),
                              ('p2', '糖代谢', '糖酵解。' * 3_000 + '最后一句。', [pages(30, 31)])],
                  BookInputs(source_refs=[source]))

    def save(self, book_id, title, written, inputs=None):
        inputs = inputs or BookInputs()
        self.storage.save_book(Book(id=book_id, title=title, language='zh'))
        self.storage.save_inputs(book_id, inputs)
        self.storage.save_exploration(
            book_id, ExplorationReport(chunks=BookMaterials(inputs, language='zh').chunks))
        chapters = []
        for page_id, name, text, places in written:
            chapters.append(Chapter(id=f'c-{page_id}', title=name, page_ids=[page_id], places=places))
            self.storage.save_page(Page(id=page_id, book_id=book_id, chapter_id=f'c-{page_id}', title=name, blocks=[
                Block(type=BlockType.TEXT, status=BlockStatus.READY, payload={'content': text})]))
        self.storage.save_spine(Spine(book_id=book_id, chapters=chapters))

    @staticmethod
    def choice(book_id, *page_ids):
        return {'book_id': book_id, 'page_ids': list(page_ids)}

    def opened(self, *choices, earlier=(), originals=True):
        """The manifest and the texts of a message with *choices*, after others with *earlier*."""
        store = SimpleNamespace(get_messages=mock.AsyncMock(return_value=[
            {'id': at, 'role': 'user', 'metadata': {'request_snapshot': {'bookReferences': [ref]}}}
            for at, ref in enumerate(earlier, 1)]))
        inventory = asyncio.run(source_inventory.build_inventory(
            store, session_id='s1', leaf_message_id=None, current_turn_ordinal=len(earlier) + 1,
            fresh_attachment_records=[], fresh_notebook_records=[], fresh_book_references=list(choices),
            fresh_history_session_ids=[], fresh_question_entry_ids=[], book_originals=originals, language='zh'))
        return source_inventory.render_manifest(inventory)

    def test_a_page_is_there_to_its_last_word(self):
        """It ended at the first horizontal rule, and a long section after 4,000 characters."""
        manifest, texts = self.opened(self.choice('b1', 'p1', 'p2'), originals=False)
        self.assertEqual(list(texts), ['bk-b1-p1', 'bk-b1-p2'])
        self.assertIn('后一半。', texts['bk-b1-p1'])
        self.assertIn('最后一句。', texts['bk-b1-p2'])
        self.assertIn("name='生化 · 酶动力学'", manifest)
        self.assertIn('Written from: 书.pdf 第 12–20 页', texts['bk-b1-p1'])

    def test_two_pages_of_one_book_in_two_messages(self):
        manifest, texts = self.opened(self.choice('b1', 'p2'), earlier=[self.choice('b1', 'p1')], originals=False)
        self.assertEqual(sorted(texts), ['bk-b1-p1', 'bk-b1-p2'])
        self.assertIn('previously attached (turn 1)', manifest)

    def test_a_book_that_is_gone_does_not_lend_its_name_to_the_next(self):
        self.save('b2', '细胞', [('q1', '膜', '磷脂双层。', [])])
        _, texts = self.opened(self.choice('gone', 'x'), self.choice('b2', 'q1'))
        self.assertEqual(list(texts), ['bk-b2-q1'])
        self.assertIn('磷脂双层。', texts['bk-b2-q1'])

    def test_the_original_of_the_page_can_be_opened(self):
        manifest, texts = self.opened(self.choice('b1', 'p1'))
        self.assertEqual(list(texts), ['bk-b1-p1', 'bo-b1-c-p1-0'])
        original = texts['bo-b1-c-p1-0']
        self.assertIn(SUBJECTS[12], original)
        self.assertIn('标记0020', original)
        self.assertNotIn('标记0021', original)
        row = next(line for line in manifest.splitlines() if 'id=bo-' in line)
        self.assertIn("name='书.pdf'  part: 第 12–20 页", row)
        self.assertIn('length', row)
        # The tutor sees that it is there, and opens it when the question needs it.
        self.assertNotIn(SUBJECTS[12], manifest)
        read = asyncio.run(ReadSourceTool().execute(source_index=texts, source_id='bo-b1-c-p1-0', pages='13'))
        self.assertIn(SUBJECTS[13], read.content)
        self.assertNotIn(SUBJECTS[12], read.content)

    def test_the_pictures_are_those_of_its_own_pages(self):
        _, texts = self.opened(self.choice('b1', 'p1'))
        self.assertIn('fig-13', texts['bk-b1-p1'])
        self.assertNotIn('fig-40', texts['bk-b1-p1'])
        # An outline from before says nothing about pages: all of them may be meant.
        spine = self.storage.load_spine('b1')
        spine.chapters[0].places = []
        self.storage.save_spine(spine)
        _, texts = self.opened(self.choice('b1', 'p1'))
        self.assertEqual(list(texts), ['bk-b1-p1'])
        self.assertIn('fig-40', texts['bk-b1-p1'])

    def test_a_mode_without_sources_still_gets_a_text_with_a_limit(self):
        result = build_book_context([self.choice('b1', 'p1', 'p2'), self.choice('gone', 'x')])
        self.assertLess(len(result.text), 12_000)
        self.assertIn('后一半。', result.text)
        self.assertEqual(result.warnings, ['book_not_found:gone'])

    def test_a_goal_from_a_book_has_its_chapters_to_the_end(self):
        chapters = topic_materials._load_book_materials('b1', '生化', topic_materials.MAX_TOTAL_CHARS)
        self.assertIn('最后一句。', chapters[1].full_text)


if __name__ == '__main__':
    unittest.main()
