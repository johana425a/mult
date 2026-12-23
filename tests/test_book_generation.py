"""Books: what the model may write, and what a reader never loses (ADR 0043).

The engine, the compiler and the storage are real. Only the model is replaced:
by its replies where reading them is the subject, and by whole blocks where the
page around them is.
"""
from __future__ import annotations

import asyncio
import base64
from contextlib import nullcontext
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))

from deeptutor.api.routers import book as book_router  # noqa: E402
from deeptutor.book import engine as engine_module, figure_picture  # noqa: E402
from deeptutor.book.agents import spine_synthesizer  # noqa: E402
from deeptutor.book.agents.page_planner import _named_block_type  # noqa: E402
from deeptutor.book.blocks import base, callout, flash_cards, timeline  # noqa: E402
from deeptutor.book.blocks.concept_graph import render_mermaid  # noqa: E402
from deeptutor.book.compiler import CompilerOptions, is_planned  # noqa: E402
from deeptutor.book.engine import BookEngine, _source_limits  # noqa: E402
from deeptutor.book.errors import OutlineUnavailable  # noqa: E402
from deeptutor.book.evidence import balanced_slice, best_passage, excerpt_of  # noqa: E402
from deeptutor.book.export import render_block, render_book_markdown  # noqa: E402
from deeptutor.book.inputs import BookInputs  # noqa: E402
from deeptutor.book.models import (  # noqa: E402
    Block, BlockStatus, BlockType, Book, BookProposal, BookStatus, Chapter, ConceptEdge, ConceptGraph,
    ConceptNode, ContentType, ExplorationReport,
    Page, PageStatus, Progress, SourceChunk, Spine)
from deeptutor.book.overview_copy import overview_copy  # noqa: E402
from deeptutor.book.storage import BookStorage  # noqa: E402


class Paths:
    def __init__(self, root: Path) -> None:
        self.root = root

    def get_book_dir(self) -> Path:
        return self.root

    def get_book_root(self, book_id: str) -> Path:
        return self.root / f'book_{book_id}'

    def ensure_book_root(self, book_id: str) -> Path:
        root = self.get_book_root(book_id)
        for name in ('pages', 'assets'):
            (root / name).mkdir(parents=True, exist_ok=True)
        return root

    def __getattr__(self, name: str):
        files = {'get_book_manifest_file': 'manifest.json', 'get_book_spine_file': 'spine.json',
                 'get_book_progress_file': 'progress.json', 'get_book_inputs_file': 'inputs.json',
                 'get_book_log_file': 'log.md', 'get_book_pages_dir': 'pages',
                 'get_book_learning_captures_file': 'learning_captures.json', 'get_book_assets_dir': 'assets'}
        if name == 'get_book_page_file':
            return lambda book_id, page_id: self.get_book_root(book_id) / 'pages' / f'{page_id}.json'
        if name in files:
            return lambda book_id: self.get_book_root(book_id) / files[name]
        raise AttributeError(name)


class Writer(base.BlockGenerator):
    """Stands in for the model: writes a block, or fails, or lets the reader act first."""

    def __init__(self, block_type: BlockType) -> None:
        self.block_type = block_type
        self.written: list[base.BlockContext] = []
        self.fail = False
        self.meanwhile = None

    async def _generate(self, ctx):
        self.written.append(ctx)
        if self.meanwhile:
            act, self.meanwhile = self.meanwhile, None
            await act()
        if self.fail:
            raise base.GenerationFailure('Connection error')
        return {'body': f'{self.block_type.value} v{len(self.written)}'}, [], {}


class ABook(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='book-generation-')
        self.addCleanup(temporary.cleanup)
        self.storage = BookStorage(path_service=Paths(Path(temporary.name)))
        scope = mock.patch.object(engine_module, 'book_model_scope', lambda *_a, **_k: nullcontext(None))
        scope.start()
        self.addCleanup(scope.stop)
        self.engine = BookEngine(
            storage=self.storage, compiler_options=CompilerOptions(phase=1, architect_llm_enabled=False))
        registry = base.BlockGeneratorRegistry()
        self.writers = {kind: Writer(kind) for kind in BlockType if kind != BlockType.USER_NOTE}
        for writer in self.writers.values():
            registry.register(writer)
        self.engine.compiler.registry = registry
        self.engine.compiler.attach_bridge_text = mock.AsyncMock()
        chapter = Chapter(id='c1', title='酶', summary='酶的作用', learning_objectives=['解释活化能'], order=0)
        self.storage.save_book(Book(id='b1', title='生化', language='zh', knowledge_bases=[]))
        self.storage.save_spine(Spine(book_id='b1', chapters=[chapter]))
        self.storage.save_page(Page(id='p1', book_id='b1', chapter_id='c1', title='酶'))
        self.storage.save_exploration('b1', ExplorationReport(chunks=[
            SourceChunk(chunk_id='k1', source='notebook', ref='n', text='酶降低反应的活化能')]))

    def page(self) -> Page:
        return self.storage.load_page('b1', 'p1')

    async def compiled(self) -> Page:
        return await self.engine.compile_page(book_id='b1', page_id='p1')

    def first(self, kind: BlockType) -> Block:
        return next(block for block in self.page().blocks if block.type == kind)


class ADraftShowsWhatItWasMadeFrom(ABook):
    """The form of a draft says which materials are behind it, also after it was reopened."""

    def setUp(self):
        super().setUp()
        units = [{'kind': 'line', 'text': '很长的讲义'}]
        place = {'workspace_id': 'ws', 'content_workspace_id': '', 'units': units, 'document': {'bytes': 9}}
        self.storage.save_inputs('b1', BookInputs(
            user_intent='学会酶动力学', source_mode='materials', language='zh', source_refs=[
                {'id': '1', 'kind': 'workspace_file', 'source_id': '讲义/课本.pdf', 'label': '课本.pdf', 'excerpt': '全文' * 99,
                 'available': True, 'metadata': {**place, 'path': '讲义/课本.pdf', 'partial': True}},
                {'id': '2', 'kind': 'workspace_file', 'source_id': '坏.pdf', 'label': '坏.pdf', 'available': False,
                 'metadata': {**place, 'path': '坏.pdf', 'read_error': 'workspace_document_unavailable'}},
                {'id': '3', 'kind': 'notebook', 'source_id': 'n1', 'label': '错题', 'excerpt': '摘录', 'metadata': {'record_count': 3}}]))

    async def opened(self, **owner):
        resolved = SimpleNamespace(
            engine=self.engine, is_shared=owner.get('shared', False), load_progress=lambda book_id: Progress(book_id=book_id),
            capabilities=dict, learning=SimpleNamespace(load_page_chat_sessions=lambda _id: {}))
        with mock.patch.object(book_router, '_resolve_book_or_404', return_value=resolved):
            return await book_router.get_book('b1', include_blocks=False)

    async def test_the_sources_come_back_without_the_text_of_the_files(self):
        inputs = (await self.opened())['inputs']
        self.assertEqual((inputs['user_intent'], inputs['source_mode']), ('学会酶动力学', 'materials'))
        book, broken, notes = inputs['sources']
        self.assertEqual((book['label'], book['available'], book['partial']), ('课本.pdf', True, True))
        self.assertEqual(book['metadata'], {'workspace_id': 'ws', 'content_workspace_id': '', 'path': '讲义/课本.pdf'})
        self.assertEqual((book['excerpt'], broken['available']), ('', False))
        self.assertEqual((notes['excerpt'], notes['metadata']), ('摘录', {'record_count': 3}))

    async def test_only_the_owner_of_a_draft_gets_them(self):
        self.assertIsNone((await self.opened(shared=True))['inputs'])
        book = self.storage.load_book('b1')
        book.status = BookStatus.READY
        self.storage.save_book(book)
        self.assertIsNone((await self.opened())['inputs'])


class WhatTheReaderDoesMeanwhile(ABook):
    async def test_a_note_written_during_generation_is_still_there(self):
        async def add_note():
            await self.engine.insert_block(
                book_id='b1', page_id='p1', block_type=BlockType.USER_NOTE, params={'body': '我的笔记'})

        self.writers[BlockType.TEXT].meanwhile = add_note
        self.writers[BlockType.SECTION].meanwhile = add_note
        page = await self.compiled()
        self.assertEqual(page.status, PageStatus.READY)
        kinds = [block.type for block in self.page().blocks]
        self.assertIn(BlockType.USER_NOTE, kinds)
        self.assertTrue(all(block.status == BlockStatus.READY for block in self.page().blocks))

    async def test_a_removed_block_does_not_come_back(self):
        await self.compiled()
        gone = self.first(BlockType.QUIZ)

        async def remove():
            await self.engine.delete_block(book_id='b1', page_id='p1', block_id=gone.id)

        for writer in self.writers.values():
            writer.meanwhile = None
        first_writer = self.writers[self.page().blocks[0].type]
        first_writer.meanwhile = remove
        await self.engine.compile_page(book_id='b1', page_id='p1', force=True)
        self.assertIsNone(self.page().block_by_id(gone.id))

    async def test_a_note_on_an_unwritten_chapter_does_not_count_as_the_chapter(self):
        await self.engine.insert_block(
            book_id='b1', page_id='p1', block_type=BlockType.USER_NOTE, params={'body': '先记一句'})
        self.assertFalse(is_planned(self.page()))
        await self.compiled()
        kinds = {block.type for block in self.page().blocks}
        self.assertIn(BlockType.USER_NOTE, kinds)
        self.assertGreater(len(kinds), 1)


class WritingAgain(ABook):
    async def test_a_block_that_cannot_be_written_again_keeps_its_text(self):
        await self.compiled()
        quiz = self.first(BlockType.QUIZ)
        self.writers[BlockType.QUIZ].fail = True
        with mock.patch('asyncio.sleep', mock.AsyncMock()):
            await self.engine.regenerate_block(book_id='b1', page_id='p1', block_id=quiz.id)
        after = self.page().block_by_id(quiz.id)
        self.assertEqual((after.status, after.payload), (BlockStatus.READY, quiz.payload))
        self.assertIn('failure', after.metadata)
        self.assertNotIn('kept_version', after.metadata)
        self.writers[BlockType.QUIZ].fail = False
        await self.engine.regenerate_block(book_id='b1', page_id='p1', block_id=quiz.id)
        after = self.page().block_by_id(quiz.id)
        self.assertNotEqual(after.payload, quiz.payload)
        self.assertNotIn('failure', after.metadata)

    async def test_a_whole_page_written_again_without_a_model_is_still_readable(self):
        await self.compiled()
        before = {block.id: block.payload for block in self.page().blocks}
        for writer in self.writers.values():
            writer.fail = True
        with mock.patch('asyncio.sleep', mock.AsyncMock()):
            await self.engine.compile_page(book_id='b1', page_id='p1', force=True)
        self.assertEqual({block.id: block.payload for block in self.page().blocks}, before)

    async def test_a_type_that_cannot_be_written_goes_back_to_the_old_one(self):
        await self.compiled()
        quiz = self.first(BlockType.QUIZ)
        self.writers[BlockType.FLASH_CARDS].fail = True
        with mock.patch('asyncio.sleep', mock.AsyncMock()):
            await self.engine.change_block_type(
                book_id='b1', page_id='p1', block_id=quiz.id, new_type=BlockType.FLASH_CARDS)
        after = self.page().block_by_id(quiz.id)
        self.assertEqual((after.type, after.payload), (BlockType.QUIZ, quiz.payload))

    async def test_a_block_written_again_still_has_the_sources_of_the_book(self):
        await self.compiled()
        quiz = self.first(BlockType.QUIZ)
        await self.engine.regenerate_block(book_id='b1', page_id='p1', block_id=quiz.id)
        added = await self.engine.insert_block(
            book_id='b1', page_id='p1', block_type=BlockType.FLASH_CARDS, params={})
        self.assertEqual(added.status, BlockStatus.READY)
        for kind in (BlockType.QUIZ, BlockType.FLASH_CARDS):
            context = self.writers[kind].written[-1]
            self.assertEqual(
                [passage.text for passage in context.sources.passages('酶', room=500)], ['酶降低反应的活化能'])


class MorePractice(ABook):
    async def asyncSetUp(self):
        await self.compiled()
        page = self.page()
        quiz = next(block for block in page.blocks if block.type == BlockType.QUIZ)
        quiz.payload = {'questions': [
            {'question_id': 'q1', 'question': '酶改变平衡吗?', 'correct_answer': '不改变'},
            {'question_id': 'q2', 'question': '酶是什么?', 'correct_answer': '催化剂'}]}
        self.storage.save_page(page)
        self.quiz = quiz.id

    async def answer(self, question: str, right: bool):
        await self.engine.record_quiz_attempt(
            book_id='b1', page_id='p1', block_id=self.quiz, question_id=question, user_answer='x', is_correct=right)

    async def test_it_is_about_the_questions_that_went_wrong(self):
        await self.answer('q1', False)
        await self.answer('q2', True)
        await self.engine.supplement_for_weakness(book_id='b1', page_id='p1', topic='酶', block_id=self.quiz)
        ids = [block.id for block in self.page().blocks]
        added = self.page().blocks[ids.index(self.quiz) + 1:][:3]
        self.assertEqual([block.type for block in added], [BlockType.CALLOUT, BlockType.TEXT, BlockType.QUIZ])
        self.assertEqual(added[2].params['missed_questions'], ['酶改变平衡吗? → 不改变'])
        self.assertIn('酶改变平衡吗?', self.writers[BlockType.QUIZ].written[-1].emphasis())

    async def test_asking_twice_adds_nothing_but_a_new_mistake_does(self):
        await self.answer('q1', False)
        first = await self.engine.supplement_for_weakness(
            book_id='b1', page_id='p1', topic='酶', block_id=self.quiz)
        count = len(self.page().blocks)
        again = await self.engine.supplement_for_weakness(
            book_id='b1', page_id='p1', topic='酶', block_id=self.quiz)
        self.assertEqual((again.id, len(self.page().blocks)), (first.id, count))
        await self.answer('q2', False)
        await self.engine.supplement_for_weakness(book_id='b1', page_id='p1', topic='酶', block_id=self.quiz)
        self.assertEqual(len(self.page().blocks), count + 3)


class ABookWrittenAsItIsRead(ABook):
    """Chapters that wait to be opened are no failure of the book."""

    def confirmed(self, on_demand: bool) -> Book:
        book = self.storage.load_book('b1')
        book.status = BookStatus.COMPILING
        book.metadata = {'lazy_compile': on_demand}
        self.storage.save_book(book)
        return book

    async def test_it_rests_between_two_chapters(self):
        overview = self.engine.generation_overview(self.confirmed(on_demand=True))
        self.assertTrue(overview['on_demand'])
        self.assertFalse(overview['interrupted'])
        self.assertFalse(overview['working'])

    async def test_a_whole_book_without_a_worker_was_cut_off(self):
        overview = self.engine.generation_overview(self.confirmed(on_demand=False))
        self.assertTrue(overview['interrupted'])
        self.assertFalse(overview['on_demand'])

    async def test_its_model_can_be_changed_without_a_pause(self):
        self.confirmed(on_demand=True)
        with mock.patch.object(engine_module, 'apply_book_model_snapshot'):
            book = self.engine.set_model_selection('b1', None)
        self.assertEqual(BookStatus.COMPILING, book.status)
        self.confirmed(on_demand=False)
        with self.assertRaises(engine_module.BookPausedError):
            self.engine.set_model_selection('b1', None)

    async def goes_on_with(self, *, paused: bool, **statuses: PageStatus) -> list[str]:
        """The chapters that are written when the reader lets the book go on."""
        for name, status in statuses.items():
            self.storage.save_page(Page(id=name, book_id='b1', chapter_id='c1', title=name, status=status))
        if paused:
            await self.engine.pause_book(book_id='b1')
        with mock.patch.object(self.engine, '_write_unfinished_pages', mock.AsyncMock()) as begun:
            await self.engine.resume_book(book_id='b1')
        return [page.id for page in self.engine.pages_of_the_run('b1')] if begun.await_count else []

    async def test_after_a_pause_only_the_chapters_go_on_that_it_interrupted(self):
        self.confirmed(on_demand=True)
        half = self.page()
        half.blocks = [Block(type=BlockType.SECTION, status=BlockStatus.PENDING)]
        self.storage.save_page(half)
        self.assertEqual(['p1', 'planning'], sorted(await self.goes_on_with(
            paused=True, planning=PageStatus.PLANNING, unopened=PageStatus.PENDING, ready=PageStatus.READY)))
        book = self.storage.load_book('b1')
        self.assertEqual(BookStatus.COMPILING, book.status)
        self.assertTrue(book.metadata['lazy_compile'])
        self.assertFalse({'pause_reason', 'pause_kind', 'stopped_pages'} & set(book.metadata))

    async def test_a_pause_between_two_chapters_leaves_the_others_unwritten(self):
        self.confirmed(on_demand=True)
        self.assertEqual([], await self.goes_on_with(paused=True, unopened=PageStatus.PENDING))
        self.assertTrue(self.engine.generation_overview(self.storage.load_book('b1'))['on_demand'])

    async def test_all_other_chapters_are_written_when_that_was_asked_for(self):
        self.confirmed(on_demand=True)
        self.assertEqual(['p1', 'unopened'], sorted(await self.goes_on_with(paused=False, unopened=PageStatus.PENDING)))
        self.assertFalse(self.storage.load_book('b1').metadata['lazy_compile'])

    async def test_a_whole_book_goes_on_as_a_whole(self):
        self.confirmed(on_demand=False)
        self.assertEqual(['p1', 'unopened'], sorted(await self.goes_on_with(paused=True, unopened=PageStatus.PENDING)))

    async def test_an_open_chapter_hears_it_too(self):
        self.confirmed(on_demand=True)
        with mock.patch.object(
                book_router, '_resolve_book_or_404', return_value=SimpleNamespace(engine=self.engine)):
            answer = await book_router.get_page('b1', 'p1')
        self.assertTrue(answer['generation']['on_demand'])
        self.assertFalse(answer['generation']['interrupted'])


class WhatModelsWrite(unittest.TestCase):
    def test_an_outline_in_any_usable_form(self):
        read = spine_synthesizer.read_outline
        for reply in (
            '{"chapters":[{"title":"酶"},{"title":"代谢"}]}',
            '```json\n{"outline":[{"name":"第1章 酶"},{"name":"第2章 代谢"}]}\n```',
            '{"spine":{"chapters":[{"title":"1. 酶"},{"title":"2. 代谢"}]},"concept_graph":{}}',
            '["酶","代谢"]',
            '好的,大纲如下:\n第1章 酶\n第2章 代谢',
        ):
            titles = [spine_synthesizer._title_of(row) for row in read(reply)['chapters']]
            self.assertEqual(titles, ['酶', '代谢'], reply)
        for reply in ('', '抱歉,我无法完成。', '["抱歉,我无法完成。"]'):
            self.assertEqual(read(reply)['chapters'], [], reply)

    def test_no_outline_is_an_error_and_not_a_book_of_one_made_up_chapter(self):
        class Silent(spine_synthesizer.SpineSynthesizer):
            def __init__(self):
                self.language, self.max_rounds, self.critique_enabled = 'zh', 1, False

            async def _ask(self, *_args, **_kwargs):
                return ''

            async def _draft(self, *_args, **_kwargs):
                raise OutlineUnavailable('no outline')

        with self.assertRaises(OutlineUnavailable):
            asyncio.run(Silent().synthesize(book_id='b1', proposal=BookProposal(title='酶'), exploration=None))

    def test_cards_and_events_with_other_field_names(self):
        self.assertEqual(flash_cards.read_card({'question': '酶?', 'answer': '催化剂'})['back'], '催化剂')
        self.assertEqual(flash_cards.read_card({'酶': '催化剂'})['front'], '酶')
        self.assertEqual(flash_cards.read_card(['酶', '催化剂'])['front'], '酶')
        self.assertIsNone(flash_cards.read_card({'front': '酶'}))
        self.assertEqual(timeline.read_event({'year': 1913, 'event': '米氏方程'}),
                         {'date': '1913', 'title': '米氏方程', 'description': ''})
        self.assertIsNone(timeline.read_event({}))

    def test_a_planned_block_type_in_other_words(self):
        for value, kind in (('Flash Cards', BlockType.FLASH_CARDS), ('flash-cards', BlockType.FLASH_CARDS),
                            ('QUIZ', BlockType.QUIZ)):
            self.assertEqual(_named_block_type(value), kind, value)
        self.assertIsNone(_named_block_type('poem'))

    def test_each_block_is_told_what_it_alone_is_about(self):
        asked: list[str] = []

        async def prose(*, user_prompt, **_kwargs):
            asked.append(user_prompt)
            return '酶不改变平衡。'

        block = Block(type=BlockType.CALLOUT, params={'focus': '活化能', 'missed_questions': ['酶改变平衡吗?']})
        context = base.BlockContext(book_id='b1', chapter=Chapter(id='c1', title='酶'), page=Page(book_id='b1'),
                                    block=block, language='zh')
        with mock.patch.object(callout, 'llm_prose', prose):
            asyncio.run(callout.CalloutGenerator().generate(context))
        self.assertIn('本块只讲：活化能', asked[0])
        self.assertIn('酶改变平衡吗?', asked[0])


class WhatAPromptSeesOfTheSources(unittest.TestCase):
    @staticmethod
    def page(number: int, file: str = 'a.pdf', text: str = '') -> SourceChunk:
        return SourceChunk(
            chunk_id=f'{file}-{number}', source='workspace_file', ref=file,
            text=f'[{file}; sha256={"a" * 64}; locator={{"page": {number}}}; partial=False]\n' + (text or f'第 {number} 页'),
            metadata={'path': file, 'locator': {'page': number}})

    def test_pages_from_all_over_every_file(self):
        chunks = [self.page(number) for number in range(1, 301)] + [self.page(number, 'b.md') for number in range(1, 5)]
        chosen = balanced_slice(chunks, limit=20)
        self.assertEqual(len(chosen), 20)
        pages = [chunk.metadata['locator']['page'] for chunk in chosen if chunk.ref == 'a.pdf']
        self.assertGreater(max(pages), 200)
        self.assertEqual(sum(chunk.ref == 'b.md' for chunk in chosen), 4)

    def test_the_passage_about_the_question_and_where_it_stands(self):
        text = '前言。' * 200 + '\n米氏常数等于最大速度一半时的底物浓度。\n' + '附录。' * 200
        shown = best_passage(text, '米氏常数是什么', 120)
        self.assertIn('米氏常数等于', shown)
        self.assertLessEqual(len(shown), 122)
        excerpt = excerpt_of(self.page(7, text='酶降低活化能'), limit=100, query='活化能')
        self.assertEqual(excerpt, '[a.pdf, page 7] 酶降低活化能')


class WhatTheOverviewAdmits(unittest.TestCase):
    def test_a_material_read_in_part_or_not_at_all_is_named(self):
        inputs = BookInputs(source_refs=[
            {'kind': 'workspace_file', 'label': '教材.pdf', 'available': True, 'metadata': {'partial': True}},
            {'kind': 'workspace_file', 'label': '坏.pdf', 'available': False, 'metadata': {}},
            {'kind': 'workspace_file', 'label': '好.md', 'available': True, 'metadata': {'partial': False}},
            {'kind': 'workspace_file', 'label': '选段.pdf', 'available': True,
             'metadata': {'partial': True, 'locator': {'page': 3}}}])
        lines = _source_limits(inputs, ExplorationReport(unseen_pictures=4), overview_copy('zh'))
        self.assertEqual(len(lines), 3)
        self.assertIn('教材.pdf', lines[0])
        self.assertIn('坏.pdf', lines[1])
        self.assertIn('4 处图、表格或公式', lines[2])
        self.assertNotIn('好.md', ''.join(lines))
        self.assertNotIn('选段.pdf', ''.join(lines))


class TheChapterMap(unittest.TestCase):
    def test_its_nodes_are_numbered_whatever_the_chapters_are_called(self):
        # Mermaid stops at "CO₂" and "复合体Ⅱ" as a name and keeps "end" for itself.
        titles = ['生物化学', 'CO₂ 的固定', '复合体Ⅱ', 'end']
        chart = render_mermaid(ConceptGraph(
            nodes=[ConceptNode(id=title, label=title, chapter_id='' if title == '生物化学' else f'c-{title}')
                   for title in titles],
            edges=[ConceptEdge(src='生物化学', dst=title) for title in titles[1:]]))
        self.assertEqual(chart.splitlines(), [
            'graph TD', '  n1(["生物化学"])', '  n2["01 · CO₂ 的固定"]', '  n3["02 · 复合体Ⅱ"]',
            '  n4["03 · end"]', '  n1 --> n2', '  n1 --> n3', '  n1 --> n4'])


class TheMapOfAnEditedOutline(ABook):
    """The first page of a book shows the chapters that the reader has confirmed."""

    def setUp(self):
        super().setUp()
        titles = ('酶', '抑制剂', '历史')
        self.outline = [Chapter(id=f'c{n}', title=title, prerequisites=[before] if before else [], order=n)
                        for n, (title, before) in enumerate(zip(titles, ('', '酶', '')), 1)]
        self.storage.delete_page('b1', 'p1')
        self.map = spine_synthesizer._build_chapter_map(self.outline, ConceptGraph(), book_title='生化')

    async def confirmed(self, *chapters: Chapter) -> tuple[list[str], list[tuple[str, str]], Book]:
        await self.engine.confirm_spine(
            book_id='b1', auto_compile=False,
            edited_spine=Spine(book_id='b1', chapters=list(chapters), concept_graph=self.map))
        spine = self.storage.load_spine('b1')
        overview = next(page for page in self.storage.list_pages('b1') if page.chapter_id == spine.chapters[0].id)
        drawn = next(block for block in overview.blocks if block.type == BlockType.CONCEPT_GRAPH)
        graph = ConceptGraph.model_validate(drawn.payload['graph'])
        names = {node.id: node.label for node in graph.nodes}
        self.assertIn(f'n1(["{names[graph.nodes[0].id]}"])', drawn.payload['code']['content'])
        return (list(names.values()), [(names[edge.src], names[edge.dst]) for edge in graph.edges],
                self.storage.load_book('b1'))

    async def test_what_was_not_touched_stays(self):
        names, arrows, book = await self.confirmed(*self.outline)
        self.assertEqual(names, ['生化', '酶', '抑制剂', '历史'])
        self.assertEqual(arrows, [('酶', '抑制剂'), ('生化', '酶'), ('生化', '历史')])
        self.assertEqual(book.chapter_count, 3)

    async def test_a_chapter_that_was_renamed_moved_added_or_removed(self):
        enzymes, inhibitors, history = self.outline
        inhibitors.title = '竞争性抑制'
        names, arrows, book = await self.confirmed(history, inhibitors, Chapter(id='ch_new_1', title='糖代谢'))
        self.assertEqual(names, ['生化', '历史', '竞争性抑制', '糖代谢'])
        self.assertEqual(arrows, [('生化', '历史'), ('生化', '竞争性抑制'), ('生化', '糖代谢')])
        self.assertEqual(book.chapter_count, 3)

    async def test_an_old_map_of_concepts_is_left_alone(self):
        self.map = ConceptGraph(nodes=[ConceptNode(id='a', label='活化能'), ConceptNode(id='b', label='过渡态')],
                                edges=[ConceptEdge(src='a', dst='b')])
        await self.engine.confirm_spine(
            book_id='b1', auto_compile=False,
            edited_spine=Spine(book_id='b1', chapters=self.outline, concept_graph=self.map))
        self.assertEqual(self.storage.load_spine('b1').concept_graph, self.map)


class ABookTakenOut(unittest.TestCase):
    """The Markdown a reader takes away from the app."""

    @staticmethod
    def of(kind, payload, language='zh', title=''):
        return render_block(Block(type=kind, status=BlockStatus.READY, payload=payload, title=title), language)

    def test_nothing_gives_the_answer_away(self):
        text = self.of(BlockType.QUIZ, {'questions': [
            {'question': '酶降低活化能', 'question_type': 'concept', 'options': {},
             'correct_answer': 'true', 'explanation': '过渡态更稳定。'},
            {'question': '看表：\n\n| a | b |', 'question_type': 'choice', 'options': {'a': '一', 'b': '二'},
             'correct_answer': 'A'}]})
        first, second = text.split('</details>')[:2]
        self.assertIn('**1. 酶降低活化能**\n\n- 对\n- 错\n\n<details>', first)
        self.assertIn('对\n\n过渡态更稳定。', first.split('<summary>答案</summary>')[1])
        self.assertIn('**2.** 看表：\n\n| a | b |\n\n- **A.** 一', second)

    def test_a_note_of_several_lines_stays_one_note(self):
        text = self.of(BlockType.CALLOUT, {'label': '常见误区', 'body': '### 小节\n\n酶不改变平衡。'})
        self.assertEqual(text, '> **常见误区**\n>\n> ### 小节\n>\n> 酶不改变平衡。')
        self.assertEqual(self.of(BlockType.CALLOUT, {'body': '一句话'}), '> **提示** — 一句话')
        cards = self.of(BlockType.FLASH_CARDS, {'cards': [{'front': '两\n行', 'back': 'a|b'}]})
        self.assertIn('| 两<br>行 | a\\|b |', cards)

    def test_a_figure_is_a_picture_and_a_program_is_folded(self):
        svg = self.of(BlockType.FIGURE, {'code': {'language': 'svg', 'content': '<svg>酶</svg>'}})
        self.assertTrue(svg.startswith('![图](data:image/svg+xml;base64,'))
        drawn = base64.b64decode(svg.split('base64,')[1].rstrip(')')).decode()
        self.assertRegex(drawn, r'^<svg><style>[^<]+</style>酶</svg>$')
        code = {'language': 'mermaid', 'content': 'graph LR'}
        told = self.of(BlockType.FIGURE, {'code': code, 'description': '让学习者看出……', 'caption': '酶的循环。'})
        self.assertEqual(told, '酶的循环。\n\n```mermaid\ngraph LR\n```')
        self.assertTrue(self.of(BlockType.FIGURE, {'code': code, 'description': '旧书的说明'}).startswith('旧书的说明'))
        widget = self.of(BlockType.INTERACTIVE, {'code': {'language': 'html', 'content': '<p>1</p>'}})
        self.assertIn('（此处有互动图，只能在应用里打开。）', widget)
        self.assertIn('<details><summary>互动图的源代码</summary>\n\n```html', widget)
        video = self.of(BlockType.ANIMATION, {'video_url': '/api/outputs/a.mp4', 'summary': '酶的循环'})
        self.assertNotIn('/api/', video)
        self.assertIn('酶的循环\n\n_（此处有动画，只能在应用里打开。）_', video)

    def test_every_heading_stands_once_and_below_its_block(self):
        """A passage is stored with its heading, and the export wrote it a second time."""
        code = '```python\n# 注释\n```'
        payload = {'intro': '先看能垒。', 'subsections': [
            {'heading': '降低能垒', 'body': f'### 降低能垒\n\n一句。\n\n#### 例子\n\n{code}'},
            {'heading': '只有正文', 'body': '第二句。'}]}
        self.assertEqual(self.of(BlockType.SECTION, payload), (
            '先看能垒。\n\n### 降低能垒\n\n一句。\n\n#### 例子\n\n' + code + '\n\n### 只有正文\n\n第二句。'))
        self.assertEqual(self.of(BlockType.SECTION, payload, title='三种办法'), (
            '### 三种办法\n\n先看能垒。\n\n#### 降低能垒\n\n一句。\n\n##### 例子\n\n' + code
            + '\n\n#### 只有正文\n\n第二句。'))
        self.assertEqual(self.of(BlockType.TEXT, {'body': '# 全书\n\n## 索引'}), '### 全书\n\n#### 索引')
        self.assertEqual(self.of(BlockType.TIMELINE, {'events': [{'title': '一'}]}, title='接力'),
                         '### 接力\n\n- **一**')

    def test_a_figure_brings_its_colours_along(self):
        """The classes of a drawing live in the app's style sheet: outside, all was black."""
        app = (ROOT / 'upstream/DeepTutor/web/components/visualize/svg-theme.css').read_text('utf-8')
        light = app.split('.dark .dt-svg-root')[0]
        shown = {name: tuple(re.findall(r'--(?:fill|stroke|text): (#[0-9a-f]{6});', body))
                 for name, body in re.findall(r'\.dt-svg-root \.c-(\w+) \{([^}]*)\}', light)}
        self.assertEqual(shown, figure_picture.COLOURS)

        svg = ('<svg viewBox="0 0 9 9" aria-label="a > b"><g id="h" class="c-teal"><rect width="9" height="9"/>'
               '<text>$K_m$ &lt; 5</text></g><use href="#h"/><text>\\1 $5</text></svg>')
        picture = figure_picture.picture_to_read_anywhere(svg)
        self.assertTrue(picture.startswith('<svg viewBox="0 0 9 9" aria-label="a > b"><style>:root{'))
        self.assertIn('.c-teal{--fill:#e1f5ee;--stroke:#0f6e56;--text:#085041;', picture)
        self.assertIn('<text>Km &lt; 5</text>', picture)
        self.assertIn('<text>\\1 $5</text>', picture)
        ElementTree.fromstring(picture)

    def test_a_highlight_keeps_its_paragraphs(self):
        text = book_router._normalize_capture_text(' 酶  降低\t活化能。\r\n\n $K_m$  不变。 ')
        self.assertEqual(text, '酶 降低 活化能。\n$K_m$ 不变。')

    def test_the_overview_is_no_chapter(self):
        spine = Spine(book_id='b', chapters=[
            Chapter(title='导览', content_type=ContentType.OVERVIEW), Chapter(title='一'), Chapter(title='二')])
        self.assertIn('**章节**：2', render_book_markdown(Book(title='酶', language='zh'), spine, []))


if __name__ == '__main__':
    unittest.main()
