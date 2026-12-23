"""A book has the documents of its knowledge bases from their first page to their last (ADR 0099).

The bases, their files, the document reader, the inputs and the engine are real.
Replaced are the model and the search in a base.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import shutil
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))
sys.path.insert(0, str(ROOT / 'tests'))

from fastapi import HTTPException  # noqa: E402
from test_book_from_whole_materials import AnEngine, pages  # noqa: E402
from test_knowledge_base_as_material import Bases, a_pdf  # noqa: E402

from deeptutor.api.routers import book as book_router  # noqa: E402
from deeptutor.book import source_files  # noqa: E402
from deeptutor.book.agents.source_explorer import SourceExplorer  # noqa: E402
from deeptutor.book.blocks import _rag_helpers, base  # noqa: E402
from deeptutor.book.blocks._rag_helpers import RagLookup, optional_rag_lookup  # noqa: E402
from deeptutor.book.evidence import ChapterSources  # noqa: E402
from deeptutor.book.inputs import build_book_inputs  # noqa: E402
from deeptutor.book.materials import BookMaterials  # noqa: E402
from deeptutor.book.models import (  # noqa: E402
    Block, BlockType, Book, BookInputs, Chapter, ExplorationReport, Page, ReadBase, SourceAnchor, SourceChunk,
    is_from_base)
from deeptutor.learning.models import TopicSource, TopicSourceKind  # noqa: E402
from scripts import workspace_document_reader as reader  # noqa: E402


def asked(*sources: TopicSource, **options) -> dict:
    """What the page sends for a book from *sources*."""
    chosen = {'kind', 'source_id', 'label', 'metadata'}
    return {'user_intent': '弄懂酶的动力学', 'source_mode': 'materials', 'language': 'zh',
            'source_refs': [row.model_dump(mode='json', include=chosen) for row in sources],
            'knowledge_bases': [row.source_id for row in sources if row.kind == TopicSourceKind.KNOWLEDGE_BASE], **options}


def read_whole(inputs: BookInputs) -> list[dict]:
    return [row for row in inputs.source_refs if is_from_base(row)]


class WhatABookIsMadeFrom(Bases):
    def made(self, *sources: TopicSource, **options) -> BookInputs:
        return asyncio.run(build_book_inputs(**asked(*sources, **options)))[0]

    def locked(self, name: str = '加密.pdf', base: str = '生物化学') -> None:
        a_pdf(self.root / 'bases' / base / 'raw' / name, password='x')

    def test_its_documents_are_there_from_the_first_page_to_the_last(self):
        base = self.base(files={'第10章.pdf': 2, '第2章.pdf': 3})
        inputs, context = asyncio.run(build_book_inputs(**asked(base)))
        chosen, second, tenth = inputs.source_refs
        self.assertEqual((chosen['kind'], second['label'], tenth['label']), ('knowledge_base', '第2章.pdf', '第10章.pdf'))
        self.assertEqual([unit['locator']['page'] for unit in second['metadata']['units']], [1, 2, 3])
        self.assertEqual((second['excerpt'], inputs.whole_bases), ('', [base.source_id]))
        # The model that proposes the book sees more than the name of the base.
        self.assertIn('page3 of it', context.source_context)
        rows = [(chunk.place.name, chunk.place.label, chunk.kb_name) for chunk in BookMaterials(inputs, language='zh').chunks]
        self.assertEqual(rows, [(name, f'第 {page} 页', base.source_id)
                                for name, last in (('第2章.pdf', 3), ('第10章.pdf', 2)) for page in range(1, last + 1)])

    def test_a_base_that_is_only_named_is_read_too(self):
        base = self.base(files={'第1章.md': '# 酶\n酶降低活化能。'})
        inputs = self.made(base, source_refs=None)
        self.assertEqual([row['label'] for row in inputs.source_refs], ['第1章.md'])

    def test_the_same_text_is_one_material_under_a_lasting_name(self):
        base = self.base(files={'第2章.pdf': 3, '第3章.md': '另一章'})
        folder = self.root / 'bases/生物化学/raw'
        shutil.copy(folder / '第2章.pdf', folder / '第2章 副本.pdf')
        picked = self.picked('第2章.pdf')
        inputs = self.made(base, picked)
        self.assertEqual([row['kind'] for row in inputs.source_refs], ['knowledge_base', 'file', 'workspace_file', 'workspace_file'])
        second, third = read_whole(inputs)
        self.assertEqual((second['label'], third['label'], inputs.whole_bases), ('第2章.pdf', '第3章.md', [base.source_id]))
        # The chapters name their material by its id. A document that comes later moves none of them.
        (folder / '第1章.md').write_text('绪论', encoding='utf-8')
        again = {row['label']: row['id'] for row in read_whole(self.made(base))}
        self.assertEqual(again['第3章.md'], third['id'])
        self.assertEqual(len(again), 3)

    def test_what_only_a_search_reaches_is_named(self):
        base = self.base(files={f'讲义{number}.md': f'第 {number} 讲' for number in range(41)} | {'图.png': ''})
        self.locked()
        inputs = self.made(base)
        [row] = inputs.bases
        self.assertEqual((row.read, len(row.others), inputs.whole_bases), (39, 4, []))
        self.assertTrue({'图.png', '加密.pdf'} < set(row.others))

    def test_a_picked_document_has_its_pages(self):
        self.base(files={'第2章.pdf': 3, '第3章.md': '另一章'})
        inputs = self.made(self.picked('第2章.pdf'))
        [row] = read_whole(inputs)
        self.assertEqual((row['label'], len(row['metadata']['units']), inputs.bases), ('第2章.pdf', 3, []))
        self.assertEqual([row.name for row in inputs.texts], [])

    def test_a_picked_document_without_pages_is_read_as_before(self):
        self.base(files={'第1章.md': 'x'})
        self.locked()

        async def ground(*, sources, **_about):
            return [row.model_copy(update={'excerpt': '从索引里读到的文字', 'available': True}) for row in sources]

        with mock.patch('deeptutor.learning.topic_generation.ground_topic_sources', ground):
            inputs = self.made(self.picked('加密.pdf'))
        self.assertEqual(([row.text for row in inputs.texts], read_whole(inputs)), (['从索引里读到的文字'], []))

    def test_only_a_document_that_was_chosen_holds_up_the_book(self):
        base = self.base(files={'第1章.md': '# 酶\n酶降低活化能。', '扫描件.md': '很慢'})
        go = threading.Event()
        self.addCleanup(go.set)

        async def slowly(root, path, action='read', **request):
            if path == '扫描件.md':
                await asyncio.to_thread(go.wait, 20)
            return reader.handle_request({'root': str(root), 'path': path, 'action': action, **request})

        turn = mock.patch('deeptutor.learning.workspace_sources.ground_workspace_source.__kwdefaults__',
                          {**source_files.ground_workspace_source.__kwdefaults__, 'wait': 0.2})
        with mock.patch('integration.workspace_documents.read_managed_document', slowly), turn, \
                mock.patch.object(source_files, '_READ_SECONDS', 0.3):
            inputs = self.made(base)
            self.assertEqual(([row['label'] for row in read_whole(inputs)], inputs.bases[0].others), (['第1章.md'], ['扫描件.md']))
            with self.assertRaisesRegex(ValueError, '扫描件.md” is still being read'):
                self.made(self.picked('扫描件.md'))
            go.set()

    def test_the_form_of_a_draft_has_what_was_chosen(self):
        inputs = self.made(self.base(files={'第1章.md': 'x', '第2章.md': 'y'}), self.picked('第1章.md'))
        engine = SimpleNamespace(storage=SimpleNamespace(load_inputs=lambda _id: inputs))
        shown = book_router._draft_inputs(engine, Book(id='b1', title='酶'), SimpleNamespace(is_shared=False))
        self.assertEqual([row['kind'] for row in shown['sources']], ['knowledge_base', 'file'])

    def test_a_click_on_its_pages_opens_the_document(self):
        inputs = self.made(self.base(files={'第2章.pdf': 3}))
        [row] = read_whole(inputs)
        storage = SimpleNamespace(load_inputs=lambda _id: inputs)
        resolved = SimpleNamespace(engine=SimpleNamespace(storage=storage), is_shared=False)
        with mock.patch.object(book_router, '_resolve_book_or_404', lambda _id: resolved):
            item = asyncio.run(book_router.open_book_source('b1', row['id']))['item']
            self.assertEqual((item['filename'], item['mime_type']), ('第2章.pdf', 'application/pdf'))
            (self.root / 'bases/生物化学/raw/第2章.pdf').unlink()
            with self.assertRaises(HTTPException) as gone:
                asyncio.run(book_router.open_book_source('b1', row['id']))
        self.assertEqual(gone.exception.detail, {'code': 'workspace_document_gone'})


class WhileABlockIsWritten(unittest.TestCase):
    def looked_up(self, *bases: ReadBase, text: str = '米氏常数。') -> tuple[RagLookup, list[list[str]]]:
        """What a block about the page finds, and which bases were searched for it."""
        inputs = BookInputs(knowledge_bases=[row.ref for row in bases], bases=list(bases))
        page = SourceChunk(chunk_id='1', source='workspace_file', kb_name='生化', text=text, place=pages(1, 1))
        report = ExplorationReport(chunks=[page], whole_bases=inputs.whole_bases)
        chapter, block = Chapter(title='酶', places=[pages(1, 1)]), Block(type=BlockType.TEXT)
        context = base.BlockContext(
            book_id='b1', chapter=chapter, page=Page(book_id='b1', blocks=[block]), block=block, language='zh',
            knowledge_bases=inputs.knowledge_bases, sources=ChapterSources(report, chapter, language='zh'))
        searched = []

        async def search(_query, names, _left):
            searched.append(names)
            return RagLookup(text='搜到的', anchors=[SourceAnchor(kind='kb', kb_name=name) for name in names], used=True)

        with mock.patch.object(_rag_helpers, '_search', search):
            return asyncio.run(optional_rag_lookup(query='米氏常数', ctx=context)), searched

    def test_a_base_that_the_book_has_whole_is_not_searched(self):
        found, searched = self.looked_up(ReadBase(ref='生化', read=2))
        self.assertEqual((searched, len(found.passages)), ([], 1))

    def test_one_that_has_more_is_searched_and_its_pages_stay(self):
        found, searched = self.looked_up(ReadBase(ref='生化', read=2, others=['图.png']), ReadBase(ref='细胞', read=1))
        self.assertEqual(searched, [['生化']])
        self.assertIn('米氏常数。', found.text)
        self.assertIn('搜到的', found.text)


class FromABase(Bases, AnEngine):
    """The engine of the app, a book from real bases, a model and a search that are played."""

    def setUp(self):
        super().setUp()
        self.searched, self.found = [], []

        async def queries(_agent, *, knowledge_bases, **_about):
            self.searched.append(knowledge_bases)
            return ['米氏方程']

        async def retrieve(_agent, _queries, _bases, **_about):
            return list(self.found)

        self.patched(mock.patch.object(SourceExplorer, '_design_queries', queries),
                     mock.patch.object(SourceExplorer, '_retrieve_kb_chunks', retrieve),
                     mock.patch.object(SourceExplorer, '_summarise', mock.AsyncMock(return_value=('', [], []))))

    async def outlined(self, *sources: TopicSource) -> str:
        """The id of a book whose outline the learner has agreed to."""
        book, _ = await self.engine.create_book(**asked(*sources))
        await self.engine.confirm_proposal(book_id=book.id)
        await self.engine.confirm_spine(book_id=book.id, auto_compile=False)
        return book.id

    def overview(self, book_id: str) -> str:
        return json.dumps([page.model_dump(mode='json') for page in self.storage.list_pages(book_id)], ensure_ascii=False)


class ThePlan(FromABase):
    source_pages = (['A1-3'], ['B1-2'])

    async def test_the_chapters_name_the_pages_and_nothing_is_searched(self):
        base = self.base(files={'第10章.pdf': 2, '第2章.pdf': 3})
        book_id = await self.outlined(base)
        _overview, *chapters = self.storage.load_spine(book_id).chapters
        self.assertEqual([[(place.name, place.label) for place in chapter.places] for chapter in chapters],
                         [[('第2章.pdf', '第 1–3 页')], [('第10章.pdf', '第 1–2 页')]])
        report = self.storage.load_exploration(book_id)
        self.assertEqual((self.searched, report.whole_bases, len(report.chunks)), ([], [base.source_id], 5))
        quality = self.storage.load_book(book_id).metadata['source_quality']
        self.assertEqual((quality['status'], quality['covered_kbs']), ('ready', [base.source_id]))
        self.assertNotIn('没有通读', self.overview(book_id))

    async def test_a_base_with_more_than_that_is_searched_as_well(self):
        base = self.base(files={'第10章.pdf': 2, '第2章.pdf': 3})
        a_pdf(self.root / 'bases/生物化学/raw/加密.pdf', password='x')
        self.found = [SourceChunk(chunk_id=name, source='kb', kb_name=base.source_id, ref=f'C:\\bases\\raw\\{name}', text=f'{name} 的一段')
                      for name in ('第2章.pdf', '加密.pdf')]
        book_id = await self.outlined(base)
        self.assertEqual(self.searched, [[base.source_id]])
        report = self.storage.load_exploration(book_id)
        # The pages of chapter 2 are all there: a piece of them once more would only take room.
        self.assertEqual([chunk.text for chunk in report.chunks if chunk.source == 'kb'], ['加密.pdf 的一段'])
        self.assertEqual((len(report.chunks), report.whole_bases), (6, []))
        self.assertIn('知识库里有 1 份文件没有通读：**加密.pdf**。', self.overview(book_id))


class WrittenOnceMore(FromABase):
    """A page that is written again says what the bases say now."""

    source_pages = (['A1'], ['B1'])

    def write(self, name: str, text: str) -> None:
        (self.root / 'bases/生物化学/raw' / name).write_text(text, encoding='utf-8')

    async def made(self) -> None:
        """A book of two chapters, of which the first one is written."""
        base = self.base(files={'第1章.md': '# 酶\n酶降低活化能。', '第2章.md': '# 代谢\n糖酵解有十步。'})
        self.book = await self.outlined(base)
        self.page_id = next(page.id for page in self.storage.list_pages(self.book) if page.title == '动力学')
        await self.engine.compile_page(book_id=self.book, page_id=self.page_id)

    async def again(self) -> str:
        """Write the page once more; what its blocks have of the pages of the chapter."""
        for writer in self.writers.values():
            writer.written.clear()
        await self.engine.compile_page(book_id=self.book, page_id=self.page_id, force=True)
        [text] = {original.text for writer in self.writers.values() for context in writer.written
                  for original in context.sources.originals()}
        return text

    def labels(self) -> list[str]:
        return [row['label'] for row in read_whole(self.storage.load_inputs(self.book))]

    async def test_the_new_text_of_a_document(self):
        await self.made()
        self.write('第1章.md', '# 酶\n酶不改变反应的平衡。')
        text = await self.again()
        self.assertIn('酶不改变反应的平衡。', text)
        self.assertNotIn('活化能', text)

    async def test_a_document_that_is_new_and_one_that_was_deleted(self):
        await self.made()
        self.write('第3章.md', '# 膜\n磷脂双分子层。')
        (self.root / 'bases/生物化学/raw/第2章.md').unlink()
        page = self.storage.load_page(self.book, self.page_id)
        await self.engine.regenerate_block(book_id=self.book, page_id=page.id, block_id=page.blocks[0].id)
        self.assertEqual(self.labels(), ['第1章.md', '第3章.md'])
        report = self.storage.load_exploration(self.book)
        self.assertEqual([chunk.ref for chunk in report.chunks], ['第1章.md', '第3章.md'])
        self.assertEqual(report.whole_bases, ['account:kb:生物化学'])

    async def test_the_whole_book(self):
        await self.made()
        self.write('第3章.md', '# 膜\n磷脂双分子层。')
        await self.engine.rebuild_book(book_id=self.book, auto_compile=False)
        self.assertEqual(self.labels(), ['第1章.md', '第2章.md', '第3章.md'])

    async def test_nothing_is_done_where_nothing_has_changed(self):
        await self.made()
        self.model.asked.clear()
        with mock.patch.object(self.storage, 'save_inputs') as saved, mock.patch.object(self.storage, 'save_exploration') as kept:
            self.assertIn('酶降低活化能。', await self.again())
        self.assertEqual((saved.call_count, kept.call_count, self.model.asked), (0, 0, []))

    async def test_a_base_that_is_gone_stays_in_the_book(self):
        await self.made()
        shutil.rmtree(self.root / 'bases/生物化学')
        self.assertIn('酶降低活化能。', await self.again())
        self.assertEqual(self.labels(), ['第1章.md', '第2章.md'])

    async def test_a_document_that_cannot_be_read_any_more_stays_as_it_was(self):
        await self.made()
        self.write('第1章.md', '')
        self.write('第2章.md', '# 代谢\n糖酵解在细胞质里。')
        self.assertIn('酶降低活化能。', await self.again())
        inputs = self.storage.load_inputs(self.book)
        self.assertEqual((sorted(self.labels()), inputs.bases[0].others), (['第1章.md', '第2章.md'], ['第1章.md']))
        self.assertIn('细胞质', str([row['metadata']['units'] for row in read_whole(inputs)]))

    async def test_what_the_reader_writes_meanwhile_is_kept(self):
        await self.made()
        page = self.storage.load_page(self.book, self.page_id)
        work = {
            'page': lambda: self.engine.compile_page(book_id=self.book, page_id=page.id, force=True),
            'block': lambda: self.engine.regenerate_block(book_id=self.book, page_id=page.id, block_id=page.blocks[0].id)}
        for name, write in work.items():
            async def look(_inputs, **_about):
                await self.engine.insert_block(book_id=self.book, page_id=page.id, block_type=BlockType.USER_NOTE,
                                               params={'body': f'我的笔记：{name}'}, position=0)

            with self.subTest(name), mock.patch('deeptutor.book.engine.read_again', look):
                await write()
                self.assertIn(f'我的笔记：{name}', self.storage.load_page(self.book, page.id).model_dump_json())


if __name__ == '__main__':
    unittest.main()
