"""What lies in the reading library is material of a course and of a book (ADR 0069).

The library, its files and the document reader are real; only the process that
the reader runs in is replaced by a direct call.
"""
from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))

from deeptutor.book.inputs import build_book_inputs  # noqa: E402
from deeptutor.learning import (  # noqa: E402
    reading_documents, topic_generation, whole_documents, workspace_sources, workspace_visuals)
from deeptutor.learning.corpus_index import (  # noqa: E402
    build_materials_manifest, chunks_between, place_of, units_of)
from deeptutor.learning.lesson_brief import place_label, run_label  # noqa: E402
from deeptutor.learning.material_notes import PageIndex  # noqa: E402
from deeptutor.learning.models import TopicSource, TopicSourceKind  # noqa: E402
from deeptutor.learning.topic_materials import build_topic_materials, render_topic_manifest  # noqa: E402
from deeptutor.reading.catalog_store import ReadingCatalogStore  # noqa: E402
from deeptutor.reading.models import OutlineEntry, ReadingPosition, UnitReference  # noqa: E402
from deeptutor.reading.store import MEDIA_DIR, MEDIA_INDEX_NAME, ReadingStore  # noqa: E402
from integration.native_formula_review import present_mastery_source  # noqa: E402
from scripts import workspace_document_reader as reader  # noqa: E402


def picture() -> bytes:
    from PIL import Image

    data = io.BytesIO()
    Image.new('RGB', (1800, 900), (30, 90, 200)).save(data, 'PNG')
    return data.getvalue()


class Library(unittest.TestCase):
    def setUp(self):
        (ROOT / 'runtime').mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix='reading-material-', dir=ROOT / 'runtime')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.stores = {'': ReadingStore(self.root / 'own'), 'ws_other': ReadingStore(self.root / 'other')}
        self.here = ''
        whole_documents.forget_all()
        reading_documents._rows_of.cache_clear()

        async def managed(root, path, action='read', **request):
            return reader.handle_request({'root': str(root), 'path': path, 'action': action, **request})

        def library(workspace_id):
            if workspace_id not in self.stores:
                raise ValueError('Unknown workspace')
            return self.stores[workspace_id]

        state = mock.Mock()
        state.return_value.get_runtime_state_dir.return_value = self.root / '.state'
        self.addCleanup(whole_documents.wait_until_read)
        for patch in (mock.patch.object(reading_documents, '_library', library),
                      mock.patch.object(workspace_sources, 'current_workspace_id', lambda: self.here),
                      mock.patch('deeptutor.services.workspace.context.current_workspace_id', lambda: self.here),
                      mock.patch('integration.workspace_documents.read_managed_document', managed),
                      mock.patch('deeptutor.services.path_service.get_path_service', state)):
            patch.start()
            self.addCleanup(patch.stop)

    def pdf(self, name='酶动力学.pdf', pages=3, *, origin='', drawn=()) -> str:
        import pymupdf

        document = pymupdf.open()
        for number in range(1, pages + 1):
            page = document.new_page()
            if number in drawn:
                page.draw_rect(pymupdf.Rect(80, 80, 300, 300), fill=(0.2, 0.4, 0.8))
            else:
                page.insert_text((40, 60), f'Chapter {number}\nKm of enzyme{number} is explained here.')
        file = self.root / name
        document.save(file)
        document.close()
        return self.stores[origin].ingest(file).material_id

    def text(self, name: str, body: str) -> str:
        file = self.root / name
        file.write_text(body, encoding='utf-8')
        return self.stores[''].ingest(file).material_id

    @staticmethod
    def source(material_id: str, origin: str = '', **metadata) -> TopicSource:
        return TopicSource(id='s1', kind=TopicSourceKind.WORKSPACE_FILE, source_id=material_id,
                           label='资料', metadata={'material_id': material_id, 'content_workspace_id': origin,
                                                 **metadata})

    def ground(self, source: TopicSource, **options) -> TopicSource:
        return asyncio.run(workspace_sources.ground_workspace_source(source, **options))


class APdf(Library):
    def test_a_lesson_finds_a_page_the_way_it_does_in_a_file_of_the_folder(self):
        materials = build_topic_materials([self.source(self.pdf())])
        manifest, index = render_topic_manifest(materials)
        [(sid, text)] = index.items()
        self.assertTrue(sid.startswith('wf-'))
        self.assertIn(f'id={sid}', manifest)
        self.assertEqual([place for place, _ in units_of(text)], [('page', '1'), ('page', '2'), ('page', '3')])
        self.assertIn('Km of enzyme3', text)

    def test_the_library_names_it_and_a_later_name_counts(self):
        material_id = self.pdf('scan0001.pdf')
        store = self.stores['']
        catalog = ReadingCatalogStore(store.root)
        catalog.register_manifest(store.manifest(material_id))
        self.assertIn('[Workspace document: scan0001;', self.ground(self.source(material_id)).excerpt)
        catalog.upsert_material(content_id=material_id, material_id=material_id, filename='scan0001.pdf',
                                title='生物化学\n(第五版)', source_kind='file', render_mode='pdf', status='ready')
        grounded = self.ground(self.source(material_id, path='anything the browser sent'))
        self.assertIn('[Workspace document: 生物化学 (第五版);', grounded.excerpt)
        self.assertEqual(grounded.source_id, material_id)

    def test_a_page_without_text_is_shown_as_a_picture(self):
        grounded = self.ground(self.source(self.pdf(drawn=(2,))), max_chars=24_000, whole=True)
        self.assertEqual([len(unit['assets']) for unit in grounded.metadata['units']], [0, 1, 0])
        with mock.patch.object(workspace_visuals, 'assert_visual_model', lambda **_: None), \
                mock.patch('integration.native_formula_review.review_native_visuals',
                           mock.AsyncMock(side_effect=lambda content, manifest, source_text: (content, None))):
            visuals = asyncio.run(workspace_visuals.collect_workspace_visuals([grounded]))
        self.assertEqual([item['locator']['page'] for item in visuals.manifest], [2])
        self.assertEqual(visuals.unseen, 0)
        # The original is open in the library already; there is no second copy to show.
        self.assertEqual(asyncio.run(present_mastery_source(grounded)), [])

    def test_another_version_of_the_file_is_not_quoted_as_this_one(self):
        source = self.source(self.pdf(), document_sha256='0' * 64)
        grounded = self.ground(source)
        self.assertFalse(grounded.available)

    def test_two_files_with_one_name_are_two_materials(self):
        first = self.pdf('讲义.pdf', pages=1)
        second = self.pdf('讲义.pdf', pages=2)
        index = build_topic_materials([self.source(first), self.source(second)]).source_index()
        self.assertEqual(len(index), 2)
        self.assertEqual(sorted(text.count('Km of enzyme') for text in index.values()), [1, 2])


class TheSameFileInTheFolder(Library):
    def test_what_the_library_has_read_is_not_read_again(self):
        """The text of a scan takes a quarter of an hour, wherever its copies lie."""
        material_id, folder = self.pdf(), []
        self.here = 'w1'
        library_file = workspace_sources._original

        async def read(workspace_id, **request):
            folder.append(request['path'])
            return {**reader.handle_request({'root': str(self.root), **request}), 'workspace_id': workspace_id}

        def original(metadata):
            return library_file(metadata) if metadata.get('material_id') else self.root / metadata['path']

        def units(source):
            grounded = self.ground(source, max_chars=60_000, whole=True, library=True, wait=30.0)
            whole_documents.wait_until_read()
            return grounded.metadata['units']

        def in_the_folder(name):
            return TopicSource(id='s2', kind=TopicSourceKind.WORKSPACE_FILE, source_id=name, label=name,
                               metadata={'path': name, 'workspace_id': 'w1'})

        self.text('别的.md', '# 别的\n\n另一份资料。\n')
        with mock.patch.object(workspace_sources, '_read_document', read), \
                mock.patch.object(workspace_sources, '_original', original):
            there = units(self.source(material_id))
            self.assertEqual(units(in_the_folder('酶动力学.pdf')), there)
            self.assertEqual((len(there), folder), (3, []))
            units(in_the_folder('别的.md'))
        self.assertEqual(set(folder), {'别的.md'})


class WhereItLies(Library):
    def test_it_may_be_in_another_workspace_of_the_account(self):
        material_id = self.pdf(origin='ws_other')
        grounded = self.ground(self.source(material_id, 'ws_other'))
        self.assertTrue(grounded.available)
        self.assertEqual(grounded.metadata['content_workspace_id'], 'ws_other')

    def test_a_library_that_moved_with_the_course_is_found(self):
        material_id = self.pdf(origin='ws_other')
        self.assertFalse(self.ground(self.source(material_id)).available)
        self.here = 'ws_other'
        self.assertTrue(self.ground(self.source(material_id)).available)

    def test_what_is_gone_or_not_allowed_is_named_as_unreadable(self):
        material_id = self.pdf()
        for bad in ('0' * 16, '../own', 7):
            with self.subTest(bad):
                source = self.source(material_id)
                source.metadata['material_id'] = bad
                self.assertFalse(self.ground(source).available)
        with mock.patch('deeptutor.multi_user.learning_access.learning_material_allowed', lambda _: False):
            manifest, index = render_topic_manifest(build_topic_materials([self.source(material_id)]))
        self.assertEqual(index, {})
        self.assertIn('unavailable:', manifest)


class WhatWasCutAtTheImport(Library):
    def test_a_section_goes_by_its_heading_and_a_long_one_stays_searchable(self):
        long = '\n\n'.join(f'第 {n} 段：竞争性抑制使表观 Km 增大。' * 6 for n in range(1, 60))
        material_id = self.text('笔记.md', f'# 酶\n\n酶是催化剂。\n\n# 抑制\n\n{long}\n')
        grounded = self.ground(self.source(material_id), max_chars=240_000, whole=True)
        units = grounded.metadata['units']
        self.assertFalse(grounded.metadata['partial'])
        self.assertEqual({unit['locator'].get('section') for unit in units}, {'酶', '抑制'})
        self.assertLessEqual(max(len(unit['text']) for unit in units), 3_000)
        self.assertIn('第 59 段', units[-1]['text'])
        self.assertEqual(place_label(place_of(units[-1]['locator']), chinese=True), '抑制')
        self.assertEqual(''.join(''.join(unit['text'].split()) for unit in units).count('表观Km'), 59 * 6)

    def test_sections_of_the_same_name_are_told_apart(self):
        def book(content_id: str, below: int) -> str:
            headings = [(f'第 {at // 2 + 1} 章', 1) if at % 2 == 0 else ('小结', below) for at in range(10)]
            self.stores[''].ingest_units(
                content_id, filename='教材.epub', unit='chapter',
                units=[f'第 {at} 份正文。' for at in range(1, 11)],
                outline=[OutlineEntry(locator=at, title=title, level=level)
                         for at, (title, level) in enumerate(headings, 1)])
            return self.ground(self.source(content_id), max_chars=24_000, whole=True).excerpt

        for content_id, below, name in (('d' * 16, 1, '小结'), ('e' * 16, 2, '第 4 章 · 小结')):
            with self.subTest(name):
                text = book(content_id, below)
                index = PageIndex({'epub': text})
                [found] = index.find('A8')
                place = found.place(source_id='s1', name='教材', chinese=True)
                self.assertEqual((place.label, place.first), (name, ['section', name, '8']))
                [passage] = index.between('epub', place.first, place.last)
                [chunk] = chunks_between(build_materials_manifest({'epub': text}), 'epub', place.first, place.last)
                self.assertIn('第 8 份正文', passage.text)
                self.assertIn('第 8 份正文', chunk.text)

    def test_a_run_of_sections_goes_by_its_ends(self):
        def said(*titles):
            return run_label([('section', title, str(at)) for at, title in enumerate(titles, 4)], chinese=True)

        self.assertEqual(said('第 4 章', '4.1 酶', '4.2 抑制', '第 5 章'), '第 4 章 – 第 5 章')
        self.assertEqual(said('10', '注释', '2'), '10 – 2')
        self.assertEqual(said('小结'), '小结')
        self.assertEqual(run_label([('unit', '4'), ('unit', '6')], chinese=True), '第 4–6 节')

    def test_a_section_without_a_heading_goes_by_its_number(self):
        material_id = self.text('讲稿.txt', '\n\n'.join(f'第 {n} 句。' * 60 for n in range(40)))
        units = self.ground(self.source(material_id), max_chars=240_000, whole=True).metadata['units']
        self.assertGreater(len(units), 1)
        self.assertEqual(place_label(place_of(units[1]['locator']), chinese=True), '第 2 节')

    def test_what_was_said_carries_its_time(self):
        store = self.stores['']
        cues = tuple(f'第 {n} 句字幕，讲的是米氏方程。' for n in range(1, 301))
        manifest = store.ingest_units(
            material_id='a' * 16, filename='公开课.mp4', unit='segment', units=cues, render_mode='audio',
            raw_data=b'sound', mime='audio/mpeg', extractor='configured-stt',
            unit_refs=[UnitReference(n, f'#t={n * 5}', f'{n * 5 // 60:02d}:{n * 5 % 60:02d}')
                       for n in range(1, 301)],
        )
        units = self.ground(self.source(manifest.material_id), max_chars=240_000, whole=True).metadata['units']
        self.assertLess(len(units), 20)
        self.assertEqual(place_label(place_of(units[0]['locator'])), '00:05')
        self.assertEqual(sum(unit['text'].count('字幕') for unit in units), 300)

    def test_a_recording_opened_at_a_cue_starts_at_its_time(self):
        store = self.stores['']
        refs = [UnitReference(n, f'#t={n * 5}', f'0:{n * 5}') for n in range(1, 11)]
        for content_id, unit, mode in (('a' * 16, 'segment', 'audio'), ('b' * 16, 'chapter', 'epub')):
            store.ingest_units(content_id, filename='x', unit=unit, units=['字幕'] * 10, render_mode=mode,
                               raw_data=b'x', extractor='test', unit_refs=refs)
            store.save_position(content_id, ReadingPosition(locator=7))
        self.assertEqual(store.position('a' * 16).source_anchor, '#t=35')
        self.assertEqual(store.position('b' * 16).source_anchor, '')
        store.save_position('a' * 16, ReadingPosition(locator=7, source_anchor='#t=38'))
        self.assertEqual(store.position('a' * 16).source_anchor, '#t=38')

    def test_the_picture_of_a_slide_can_be_looked_at(self):
        store = self.stores['']
        store.ingest_units('b' * 16, filename='第3讲.pptx', unit='slide',
                           units=('标题页', '双倒数图\n[图片 1: figure.png]'))
        place = store.root / ('b' * 16)
        (place / MEDIA_DIR).mkdir(exist_ok=True)
        (place / MEDIA_DIR / 'figure.png').write_bytes(picture())
        (place / MEDIA_INDEX_NAME).write_text(json.dumps([{'name': 'figure.png', 'locator': 2}]))
        grounded = self.ground(self.source('b' * 16), max_chars=24_000, whole=True)
        self.assertEqual(grounded.metadata['units'][1]['text'], '双倒数图')
        with mock.patch.object(workspace_visuals, 'assert_visual_model', lambda **_: None), \
                mock.patch('integration.native_formula_review.review_native_visuals',
                           mock.AsyncMock(side_effect=lambda content, manifest, source_text: (content, None))):
            visuals = asyncio.run(workspace_visuals.collect_workspace_visuals([grounded]))
        self.assertEqual([item['locator'] for item in visuals.manifest], [{'slide': 2}])
        self.assertTrue(visuals.content[1]['image_url']['url'].startswith('data:image/png;base64,'))

    def test_a_book_as_long_as_a_textbook_is_seen_from_end_to_end(self):
        chapters = tuple(f'第 {n} 章的内容。' * 2_000 for n in range(1, 61))
        store = self.stores['']
        store.ingest_units(material_id='c' * 16, filename='教材.epub', unit='chapter', units=chapters,
                           outline=[OutlineEntry(locator=n, title=f'第 {n} 章') for n in range(1, 61)])
        part = self.ground(self.source('c' * 16), max_chars=240_000, whole=True)
        named = {unit['locator']['section'] for unit in part.metadata['units']}
        self.assertTrue(part.metadata['partial'])
        self.assertLessEqual({'第 1 章', '第 16 章', '第 31 章', '第 46 章'}, named)
        self.ground(self.source('c' * 16), max_chars=240_000, whole=True, library=True)
        whole_documents.wait_until_read()
        whole = self.ground(self.source('c' * 16), max_chars=240_000, whole=True, library=True)
        self.assertFalse(whole.metadata['partial'])
        self.assertEqual(len({unit['locator']['section'] for unit in whole.metadata['units']}), 60)


class ABook(Library):
    def test_a_book_is_written_from_it(self):
        material_id = self.pdf()
        row = self.source(material_id).model_dump(mode='json')
        inputs, context = asyncio.run(build_book_inputs(user_intent='酶', source_refs=[row], source_mode='materials'))
        [captured] = inputs.source_refs
        self.assertTrue(captured['available'])
        self.assertEqual(captured['metadata']['material_id'], material_id)
        self.assertEqual(len(captured['metadata']['units']), 3)
        self.assertIn('Km of enzyme1', context.render())


if __name__ == '__main__':
    unittest.main()
