"""The documents of a knowledge base are read whole for a goal (ADR 0099).

The base, its files and the document reader are real; only the process that the
reader runs in is replaced by a direct call.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))

from deeptutor.knowledge.manager import KnowledgeBaseManager  # noqa: E402
from deeptutor.learning import (  # noqa: E402
    knowledge_documents, whole_documents, workspace_sources, workspace_visuals)
from deeptutor.learning.corpus_index import units_of  # noqa: E402
from deeptutor.learning.lesson_brief import place_label  # noqa: E402
from deeptutor.learning.material_notes import PageIndex  # noqa: E402
from deeptutor.learning.models import TopicSource, TopicSourceKind  # noqa: E402
from deeptutor.learning.topic_materials import (  # noqa: E402
    build_topic_materials, materials_of, open_document, render_topic_manifest)
from deeptutor.multi_user import knowledge_access  # noqa: E402
from integration.native_formula_review import present_mastery_source  # noqa: E402
from scripts import workspace_document_reader as reader  # noqa: E402


def a_pdf(file: Path, pages: int = 3, *, drawn=(), password: str = '') -> None:
    import pymupdf

    document = pymupdf.open()
    for number in range(1, pages + 1):
        page = document.new_page()
        if number in drawn:
            page.draw_rect(pymupdf.Rect(80, 80, 300, 300), fill=(0.2, 0.4, 0.8))
        else:
            page.insert_text((40, 60), f'Chapter {number}\n{file.stem.encode().hex()} page{number} of it.')
    locked = {'encryption': pymupdf.PDF_ENCRYPT_AES_256, 'user_pw': password} if password else {}
    document.save(file, **locked)
    document.close()


def an_epub(file: Path, chapters: dict[str, str]) -> None:
    """The smallest book whose table of contents names its chapters."""
    names = [f'c{number}.xhtml' for number in range(1, len(chapters) + 1)]
    items = ''.join(f'<item id="{name}" href="{name}" media-type="application/xhtml+xml"/>' for name in names)
    spine = ''.join(f'<itemref idref="{name}"/>' for name in names)
    points = ''.join(
        f'<navPoint id="n{name}" playOrder="1"><navLabel><text>{title}</text></navLabel><content src="{name}"/></navPoint>'
        for name, title in zip(names, chapters))
    with zipfile.ZipFile(file, 'w') as book:
        book.writestr('mimetype', 'application/epub+zip')
        book.writestr('META-INF/container.xml', '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                      '<rootfiles><rootfile full-path="b.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        book.writestr('b.opf', '<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
                      f'<item id="ncx" href="t.ncx" media-type="application/x-dtbncx+xml"/>{items}</manifest>'
                      f'<spine toc="ncx">{spine}</spine></package>')
        book.writestr('t.ncx', f'<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>{points}</navMap></ncx>')
        for name, (title, text) in zip(names, chapters.items()):
            book.writestr(name, f'<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>{title}</h1><p>{text}</p></body></html>')


class Bases(unittest.TestCase):
    def setUp(self):
        super().setUp()
        (ROOT / 'runtime').mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix='base-material-', dir=ROOT / 'runtime')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manager = KnowledgeBaseManager(base_dir=str(self.root / 'bases'))
        self.asked = []
        whole_documents.forget_all()

        async def managed(root, path, action='read', **request):
            self.asked.append(path)
            return reader.handle_request({'root': str(root), 'path': path, 'action': action, **request})

        state = mock.Mock()
        state.return_value.get_runtime_state_dir.return_value = self.root / '.state'
        self.addCleanup(whole_documents.wait_until_read)
        for patch in (mock.patch.object(knowledge_access, 'current_kb_base_dir', lambda: self.root / 'bases'),
                      mock.patch.object(knowledge_access, 'current_kb_manager', lambda: self.manager),
                      mock.patch.object(workspace_sources, 'current_workspace_id', lambda: ''),
                      mock.patch('integration.workspace_documents.read_managed_document', managed),
                      mock.patch('deeptutor.services.path_service.get_path_service', state)):
            patch.start()
            self.addCleanup(patch.stop)

    def base(self, name: str = '生物化学', files: dict | None = None) -> TopicSource:
        """A base with *files*, whose value is the text of a file or the pages of a PDF."""
        folder = self.root / 'bases' / name / 'raw'
        folder.mkdir(parents=True, exist_ok=True)
        for path, content in (files or {}).items():
            file = folder / path
            file.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, int):
                a_pdf(file, content)
            else:
                file.write_text(content, encoding='utf-8')
        self.manager.register_knowledge_base(name)
        return TopicSource(id=f's-{name}', kind=TopicSourceKind.KNOWLEDGE_BASE,
                           source_id=f'account:kb:{name}', label=name)

    def names(self, *sources: TopicSource, **about) -> list[list[str]]:
        return [[row.source_id for row in found.documents]
                for found in knowledge_documents.files_of(list(sources), **about)]

    def picked(self, path: str, base: str = '生物化学', **metadata) -> TopicSource:
        return TopicSource(id='s-file', kind=TopicSourceKind.FILE, source_id=path, label=path,
                           metadata={'kb_name': f'account:kb:{base}', 'path': path, **metadata})

    def progress(self, *sources: TopicSource, whole: bool = True, wait: float = 5.0, **about):
        return asyncio.run(workspace_sources.materials_progress(list(sources), whole=whole, wait=wait, **about))


class WhichOnes(Bases):
    def test_every_document_with_a_text_in_the_order_of_its_number(self):
        base = self.base(files={'第10章.md': 'x', '第2章.md': 'x', '绪论.txt': 'x', '图/图1.png': '', '程序.py': 'x', '.隐藏.md': 'x'})
        [found] = knowledge_documents.files_of([base])
        self.assertEqual([row.source_id for row in found.documents], ['第2章.md', '第10章.md', '绪论.txt'])
        self.assertEqual(sorted(found.others), ['图/图1.png', '程序.py'])
        self.assertEqual({(row.id, row.metadata['kb_name']) for row in found.documents},
                         {('s-生物化学', 'account:kb:生物化学')})

    def test_a_large_base_gives_what_the_goal_and_the_outline_need(self):
        large = self.base('大', {f'讲义{number}.md': 'x' for number in range(60)} | {'酶动力学.md': 'x', '附录 旧.md': 'x'})
        small = self.base('小', {'第1章.md': 'x', '第2章.md': 'x'})
        with_goal, beside = self.names(large, small, goal='弄懂酶的动力学', taught={'附录 旧.md'})
        self.assertEqual((len(with_goal), beside), (38, ['第1章.md', '第2章.md']))
        self.assertIn('酶动力学.md', with_goal)
        self.assertIn('附录 旧.md', with_goal)
        self.assertEqual(with_goal[:3], ['讲义0.md', '讲义1.md', '讲义2.md'])
        self.assertNotIn('酶动力学.md', self.names(large, small)[0])

    def test_a_file_stands_for_itself_and_a_notebook_for_nothing(self):
        file = TopicSource(id='s1', kind=TopicSourceKind.WORKSPACE_FILE, label='a.pdf', metadata={'path': 'a.pdf'})
        notes = TopicSource(id='s2', kind=TopicSourceKind.NOTEBOOK, source_id='nb', label='笔记')
        self.base(files={'第2章.md': 'x'})
        old = self.picked('第2章.md').model_copy(update={'metadata': {'knowledge_base': '生物化学'}})
        rows = knowledge_documents.files_of([file, notes, old])
        self.assertEqual([len(found.documents) for found in rows], [1, 0, 1])
        self.assertIs(rows[0].documents[0], file)
        self.assertEqual(rows[2].documents[0].metadata, {'kb_name': '生物化学', 'path': '第2章.md'})

    def test_a_base_that_is_gone_or_somewhere_else_has_none(self):
        gone = self.base(files={'第2章.md': 'x'}).model_copy(update={'source_id': 'account:kb:没有'})
        self.assertEqual(self.names(gone), [[]])
        self.manager.register_lightrag_server_kb('远端', 'http://127.0.0.1:9')
        self.assertEqual(self.names(gone.model_copy(update={'source_id': '远端'})), [[]])


class ForALesson(Bases):
    def rows(self, *sources: TopicSource, **options):
        found = build_topic_materials(list(sources), wait=5.0, **options)
        whole_documents.wait_until_read()
        return build_topic_materials(list(sources), wait=5.0, **options) if any(
            row.growing for row in found.materials) else found

    def test_each_document_is_read_by_page_beside_the_search(self):
        found = self.rows(self.base(files={'第2章.pdf': 3, '第10章.pdf': 2, '图.png': ''}))
        search, second, tenth = found.materials
        self.assertEqual((search.kind, search.sid), ('knowledge_base', ''))
        self.assertEqual(search.note, "search with rag: kb_name='account:kb:生物化学'. 2 of its documents have rows "
                                      'of their own. Only this search reaches 图.png')
        self.assertEqual([(row.name, row.pages, row.source) for row in (second, tenth)],
                         [('第2章.pdf', (3, 3), 's-生物化学'), ('第10章.pdf', (2, 2), 's-生物化学')])
        index = PageIndex({second.sid: second.full_text, tenth.sid: tenth.full_text})
        [pages] = index.find(['A2-3'])
        place = pages.place(source_id=tenth.source, name=second.name, chinese=True)
        self.assertEqual((place.label, place.first, place.last), ('第 2–3 页', ['page', '2'], ['page', '3']))
        manifest, texts = render_topic_manifest(found)
        self.assertIn(f"- id={second.sid}  type=file  name='第2章.pdf'", manifest)
        self.assertIn('page3 of it', texts[second.sid])

    def test_the_same_file_is_there_once(self):
        base = self.base(files={'第2章.pdf': 3, '副本/第2章.pdf': 3, '第3章.md': '# 三\n另一章'})
        copy = (self.root / 'bases/生物化学/raw/第2章.pdf').read_bytes()
        (self.root / 'bases/生物化学/raw/副本/第2章.pdf').write_bytes(copy)
        self.assertEqual([row.name for row in self.rows(base).materials[1:]], ['第2章.pdf', '第3章.md'])
        chosen = self.rows(base, self.picked('第2章.pdf')).materials
        self.assertEqual([row.name for row in chosen], ['生物化学', '第3章.md', '第2章.pdf'])
        self.assertEqual(chosen[-1].source, 's-file')

    def test_what_cannot_be_opened_is_left_to_the_search(self):
        base = self.base(files={'第1章.md': '# 一\n正文'})
        a_pdf(self.root / 'bases/生物化学/raw/加密.pdf', password='x')
        search, first = self.rows(base).materials
        self.assertIn('Only this search reaches 加密.pdf (locked)', search.note)
        self.assertEqual(first.name, '第1章.md')
        locked = self.rows(self.picked('加密.pdf')).materials[0]
        self.assertEqual((locked.available, locked.sid), (True, ''))
        self.assertEqual(locked.note, "search with rag (kb_name='account:kb:生物化学'); this goal uses only this document")

    def test_a_base_without_an_index_still_has_its_files(self):
        base = self.base(files={'第1章.md': '# 一\n正文'}).model_copy(update={'available': False})
        self.assertEqual([row.name for row in self.rows(base).materials], ['生物化学', '第1章.md'])
        empty = self.base('空', {'图.png': ''}).model_copy(update={'available': False})
        [row] = self.rows(empty).materials
        self.assertEqual((row.available, row.note), (False, 'marked unavailable when the topic was created'))

    def test_a_book_of_the_library_and_a_web_page_open_at_their_chapters(self):
        base = self.base(files={'米氏.html': '<html><body><article><h1>动力学</h1><p>' + '米氏常数 Km 的意义。' * 40 + '</p></article></body></html>'})
        an_epub(self.root / 'bases/生物化学/raw/小书.epub', {'绪论': '酶是催化剂。' * 30, '动力学': '双倒数作图。' * 30})
        search, book, page = self.rows(base).materials
        self.assertEqual([book.name, page.name], ['小书.epub', '米氏.html'])
        units = units_of(book.full_text)
        self.assertEqual([place_label(place) for place, _ in units][:2], ['绪论', '动力学'])
        self.assertIn('双倒数作图', book.full_text)
        self.assertIn('米氏常数', page.full_text)

    def test_a_picked_document_of_another_kind_is_read_too(self):
        self.base(files={'笔记.asciidoc': '= 标题\n' + '一段文字。' * 20, '程序.py': 'def km():\n    return 1\n'})
        for name, said in (('笔记.asciidoc', '一段文字'), ('程序.py', 'def km')):
            [row] = self.rows(self.picked(name)).materials
            self.assertIn(said, row.full_text)

    def test_pictures_of_its_pages_reach_the_tutor(self):
        base = self.base(files={'第1章.md': 'x'})
        a_pdf(self.root / 'bases/生物化学/raw/图谱.pdf', 3, drawn=(2,))
        [found] = knowledge_documents.files_of([base])
        atlas = next(row for row in found.documents if row.source_id == '图谱.pdf')
        grounded = asyncio.run(workspace_sources.ground_workspace_source(atlas, max_chars=50_000, whole=True, wait=5.0))
        with mock.patch.object(workspace_visuals, 'assert_visual_model', lambda **_: None), \
                mock.patch('integration.native_formula_review.review_native_visuals',
                           mock.AsyncMock(side_effect=lambda content, *_a, **_k: (content, {}))):
            visuals = asyncio.run(workspace_visuals.collect_workspace_visuals([grounded]))
        self.assertEqual([row['locator'] for row in visuals.manifest], [{'page': 2, 'page_kind': 'pdf_physical'}])
        # The learner opens the original in the base, so nothing is published for it.
        self.assertEqual(asyncio.run(present_mastery_source(grounded)), [])


class Opening(Bases):
    def document(self, path: str, base: str = '生物化学') -> TopicSource:
        return TopicSource(id='s', kind=TopicSourceKind.WORKSPACE_FILE, source_id=path, label=path,
                           metadata={'kb_name': f'account:kb:{base}', 'path': path})

    def test_the_original_has_an_address(self):
        self.base('酶 学', {'第一部分/第 2 章.pdf': 1})
        item = workspace_sources.present_original(self.document('第一部分/第 2 章.pdf', '酶 学'))
        self.assertEqual((item['filename'], item['mime_type']), ('第 2 章.pdf', 'application/pdf'))
        self.assertEqual(item['url'], '/api/knowledge-bases/account%3Akb%3A%E9%85%B6%20%E5%AD%A6/files/'
                         '%E7%AC%AC%E4%B8%80%E9%83%A8%E5%88%86/%E7%AC%AC%202%20%E7%AB%A0.pdf?resource_library=true')
        self.assertGreater(item['size_bytes'], 500)

    def test_nothing_outside_of_the_base_is_opened(self):
        self.base(files={'第1章.md': 'x'})
        (self.root / 'bases/别人的.md').write_text('geheim', encoding='utf-8')
        for path in ('../../别人的.md', str(self.root / 'bases/别人的.md'), '没有.md'):
            with self.subTest(path=path):
                with self.assertRaisesRegex(ValueError, 'workspace_document_gone'):
                    workspace_sources.present_original(self.document(path))
                read = asyncio.run(workspace_sources.ground_workspace_source(self.document(path), wait=5.0, whole=True))
                self.assertEqual((read.available, read.metadata['read_error']), (False, 'workspace_document_gone'))
        for metadata in ({'kb_name': ['x'], 'path': 'a'}, {'kb_name': 'x', 'path': ''}, {'kb_name': 'x', 'path': 'a\0b'}):
            with self.assertRaisesRegex(ValueError, 'workspace_document_path_invalid'):
                knowledge_documents.identify(metadata)

    def test_a_folder_that_is_linked_is_read_where_it_is(self):
        vault = self.root / 'vault'
        vault.mkdir()
        (vault / '酶.md').write_text('# 酶\n[[底物]] 与活性中心。', encoding='utf-8')
        (vault / '.obsidian').mkdir()
        (vault / '.obsidian/app.md').write_text('x', encoding='utf-8')
        self.manager.register_obsidian_vault('笔记库', str(vault))
        base = TopicSource(id='s-v', kind=TopicSourceKind.KNOWLEDGE_BASE, source_id='account:kb:笔记库', label='笔记库')
        found = build_topic_materials([base], wait=5.0)
        self.assertEqual([row.name for row in found.materials], ['笔记库', '酶.md'])
        self.assertIn('活性中心', found.materials[1].full_text)

    def test_two_copies_of_a_file_are_read_once(self):
        one, two = self.base('一', {'书.pdf': 3}), self.base('二')
        (self.root / 'bases/二/raw/抄本.pdf').write_bytes((self.root / 'bases/一/raw/书.pdf').read_bytes())
        self.progress(one)
        read = len(self.asked)
        self.progress(two)
        self.assertEqual(len(self.asked), read)


class HowFar(Bases):
    def test_a_base_counts_its_documents(self):
        base = self.base(files={'第1章.md': 'x', '第2章.md': 'y'})
        a_pdf(self.root / 'bases/生物化学/raw/加密.pdf', password='x')
        [row] = self.progress(base)
        self.assertEqual((row.state, row.units_read, row.unit_count, row.format), ('ready', 3, 3, 'documents'))
        only = self.base('锁', {})
        a_pdf(self.root / 'bases/锁/raw/加密.pdf', password='x')
        [row] = self.progress(only)
        self.assertEqual((row.state, row.error), ('failed', 'workspace_document_locked'))

    def test_nobody_reads_a_base_that_is_only_looked_at(self):
        base = self.base(files={'第1章.md': 'x'})
        looked, picked, notes = self.progress(
            base, self.picked('第1章.md'), TopicSource(id='n', kind=TopicSourceKind.NOTEBOOK, label='笔记'), whole=False)
        self.assertEqual((looked.state, looked.unit_count, notes.state), ('ready', 0, 'ready'))
        self.assertEqual((picked.state, picked.unit_count, self.asked), ('ready', 1, ['第1章.md']))

    def test_what_is_still_being_read_is_neither_missing_nor_forgotten(self):
        base = self.base(files={'第1章.md': 'x', '第2章.md': 'y', '第3章.md': 'z', '第4章.md': 'w'})
        go = threading.Event()
        self.addCleanup(go.set)
        answered, seen, most = reader.handle_request, set(), []

        async def slowly(root, path, action='read', **request):
            seen.add(path)
            most.append(len(seen))
            if path != '第1章.md':
                await asyncio.to_thread(go.wait)
            seen.discard(path)
            return answered({'root': str(root), 'path': path, 'action': action, **request})

        with mock.patch('integration.workspace_documents.read_managed_document', slowly):
            # Which document of a base comes first is open, so this one is there before.
            self.assertEqual(self.progress(self.picked('第1章.md'))[0].state, 'ready')
            deadline = time.monotonic() + 60
            [row] = self.progress(base, wait=0.0)
            while row.units_read < 1 and time.monotonic() < deadline:
                time.sleep(0.02)
                [row] = self.progress(base, wait=0.0)
            self.assertEqual((row.state, row.units_read, row.unit_count), ('reading', 1, 4))
            found = build_topic_materials([base, self.picked('第2章.md')], wait=0.0)
            self.assertEqual([(material.name, material.readable, material.growing) for material in found.materials[1:]],
                             [('第1章.md', True, False), ('第2章.md', False, True), ('第3章.md', False, True),
                              ('第4章.md', False, True), ('第2章.md', False, True)])
            self.assertTrue(found.materials[-1].note.endswith(
                "Until then search with rag (kb_name='account:kb:生物化学'); this goal uses only this document"))
            go.set()
            whole_documents.wait_until_read()
            self.assertLessEqual(max(most), 2)
        self.assertEqual(self.progress(base)[0].state, 'ready')


class AGoal(Bases):
    """The routes of the page and the tools of the tutor, for a goal that has a base."""

    def setUp(self):
        super().setUp()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        # The router reads the settings of an installed program while it is imported.
        with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
            from deeptutor.api.routers import knowledge, mastery_path
        from deeptutor.learning.storage import LearningStore

        store = LearningStore(str(self.root / 'learning'))
        for patch in (mock.patch('deeptutor.learning.storage.LearningStore', lambda: store),
                      mock.patch.object(mastery_path, 'LearningStore', lambda: store)):
            patch.start()
            self.addCleanup(patch.stop)
        app = FastAPI()
        app.include_router(mastery_path.router, prefix='/api/mastery-paths')
        app.include_router(knowledge.router, prefix='/api')
        self.client = TestClient(app)

    def goal(self, *sources: TopicSource) -> str:
        made = self.client.post('/api/mastery-paths/topics', json={
            'name': '酶学', 'goal': '能推导米氏方程',
            'sources': [row.model_dump(include={'id', 'kind', 'source_id', 'label', 'metadata'}, mode='json') for row in sources]})
        self.assertEqual(made.status_code, 200, made.text)
        whole_documents.wait_until_read()
        return made.json()['path_id']

    def open(self, path_id: str, source_id: str, status: int = 200, **body) -> dict:
        answer = self.client.post(f'/api/mastery-paths/topics/{path_id}/sources/{source_id}/open', json=body or None)
        self.assertEqual(answer.status_code, status, answer.text)
        return answer.json()

    def test_its_documents_are_read_when_it_is_made(self):
        base = self.base(files={'第1章.md': 'x', '第2章.md': 'y'})
        path_id = self.goal(base)
        self.assertEqual(sorted(set(self.asked)), ['第1章.md', '第2章.md'])
        said = self.client.post('/api/mastery-paths/materials/progress', json={
            'path_id': path_id, 'whole': True, 'sources': [base.model_dump(mode='json')]}).json()['materials']
        self.assertEqual([(row['state'], row['units_read'], row['unit_count']) for row in said], [('ready', 2, 2)])

    def test_what_a_book_is_to_teach_decides_what_is_read_for_it(self):
        base = self.base(files={f'讲义{number}.md': f'第 {number} 讲' for number in range(45)} | {'酶动力学.md': '米氏方程'})
        self.client.post('/api/mastery-paths/materials/progress', json={
            'goal': '弄懂酶的动力学', 'whole': True, 'sources': [base.model_dump(mode='json')]})
        whole_documents.wait_until_read()
        self.assertEqual((len(set(self.asked)), '酶动力学.md' in self.asked), (40, True))

    def test_a_document_is_shown_where_a_knowledge_point_says(self):
        path_id = self.goal(self.base(files={'第1章.md': '# 一', '部分 二/第2章.md': '# 二'}), self.picked('第1章.md'))
        for source_id, name, text in (('s-生物化学', '部分 二/第2章.md', '# 二'), ('s-file', '第1章.md', '# 一'), ('s-file', '', '# 一')):
            with self.subTest(source=source_id, name=name):
                item = self.open(path_id, source_id, name=name)['item']
                shown = self.client.get(item['url'])
                self.assertEqual((shown.status_code, shown.text), (200, text))
        self.assertEqual(self.open(path_id, 's-生物化学', 404, name='第9章.md')['detail'], {'code': 'workspace_document_gone'})
        self.open(path_id, 'source_x', 404)

    def test_a_file_of_a_linked_folder_is_shown_and_not_deleted(self):
        vault = self.root / 'vault'
        vault.mkdir()
        (vault / '酶.md').write_text('# 酶', encoding='utf-8')
        self.manager.register_obsidian_vault('笔记库', str(vault))
        path_id = self.goal(TopicSource(id='s-v', kind=TopicSourceKind.KNOWLEDGE_BASE, source_id='account:kb:笔记库', label='笔记库'))
        url = self.open(path_id, 's-v', name='酶.md')['item']['url']
        self.assertEqual(self.client.get(url).text, '# 酶')
        self.assertEqual(self.client.get(url.replace('%E9%85%B6.md', '..%2F..%2F.state')).status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 409)
        self.assertTrue((vault / '酶.md').exists())

    def test_the_tutor_opens_a_document_by_either_of_its_ids(self):
        from integration.native_formula_review import mastery_source_evidence

        picked = self.picked('第1章.md').model_copy(update={'id': 'source_file'})
        base = self.base(files={'第1章.md': '# 一\n正文一', '第2章.md': '# 二\n正文二'}).model_copy(update={'id': 'source_base'})
        path_id = self.goal(base, picked)
        materials = materials_of(path_id)
        second = next(row for row in materials.materials if row.name == '第2章.md')
        grounded, visuals = asyncio.run(mastery_source_evidence(path_id, second.sid))
        self.assertIn('正文二', grounded.excerpt)
        self.assertEqual(visuals.manifest, [])
        index = materials.source_index()
        [first] = [row.sid for row in materials.materials if row.source == 'source_file']
        for source_id, sid in (('source_file', first), ('source_base', None), ('source_none', None)):
            opened = asyncio.run(open_document(path_id, source_id, index))
            self.assertEqual(opened and opened.sid, sid)


class InTurn(unittest.TestCase):
    def test_the_first_in_line_goes_next_and_nobody_blocks_who_leaves(self):
        queue = workspace_sources._Queue(1)
        order = []

        def go(number, done: threading.Event):
            queue.wait(number)
            order.append(number)
            done.wait(5)
            queue.leave(number)

        first = threading.Event()
        numbers = [(1, 3), (1, 1), (0, 9), (1, 2)]
        queue.line_up((1, 0))
        for number in numbers:
            queue.line_up(number)
        threads = [threading.Thread(target=go, args=((1, 0), first))]
        done = threading.Event()
        done.set()
        threads += [threading.Thread(target=go, args=(number, done)) for number in numbers if number != (1, 2)]
        for thread in threads:
            thread.start()
        queue.leave((1, 2))  # It gives up while it waits.
        first.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(order, [(1, 0), (0, 9), (1, 1), (1, 3)])
        self.assertEqual((queue._inside, queue._line), (set(), []))

    def test_a_request_that_is_given_up_leaves_the_way_free(self):
        async def both():
            async def hold(metadata, number):
                async with workspace_sources._in_turn(metadata, 1, number):
                    await asyncio.sleep(0.05)

            inside = asyncio.create_task(hold({'kb_name': 'x'}, 1))
            await asyncio.sleep(0.01)
            waiting = asyncio.create_task(hold({}, 0))
            await asyncio.sleep(0.01)
            waiting.cancel()
            await asyncio.gather(inside, waiting, return_exceptions=True)
            await asyncio.wait_for(hold({}, 0), 60)

        asyncio.run(both())


if __name__ == '__main__':
    unittest.main()
