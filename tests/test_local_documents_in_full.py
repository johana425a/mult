"""A selected local document is read to its end (ADR 0044).

The reader, the units and the files are real; only the bridge between the
learning code and the reader process is replaced by a direct call.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))

from deeptutor.learning import whole_documents, workspace_sources, workspace_visuals  # noqa: E402
from deeptutor.learning.document_pieces import overview, pieces_of, text_pieces  # noqa: E402
from deeptutor.learning.models import TopicSource, TopicSourceKind  # noqa: E402
from integration.workspace_documents import joined_units, model_view, without_page_budget  # noqa: E402
from scripts import workspace_document_reader as reader  # noqa: E402


def note(sections: int, *, lines: int = 12) -> str:
    out = []
    for number in range(1, sections + 1):
        out.append(f'## 第 {number} 节 主题{number}')
        out += [f'第 {number} 节第 {line} 行:这里讲主题{number}的一个要点。' for line in range(1, lines)]
        out.append('')
    return '\n'.join(out)


class Files(unittest.TestCase):
    def setUp(self):
        (ROOT / 'runtime').mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix='local-documents-', dir=ROOT / 'runtime')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        workspace_sources._whole_documents.clear()
        whole_documents._failed.clear()
        self.requests: list[dict] = []

        async def read(workspace_id, **request):
            self.requests.append(request)
            return {**reader.handle_request({'root': str(self.root), **request}), 'workspace_id': workspace_id}

        state = mock.Mock()
        state.return_value.get_runtime_state_dir.return_value = self.root / '.state'
        self.addCleanup(whole_documents.wait_until_read)
        for patch in (mock.patch.object(workspace_sources, '_read_document', read),
                      mock.patch.object(workspace_sources, 'current_workspace_id', lambda: 'w1'),
                      mock.patch('deeptutor.services.path_service.get_path_service', state)):
            patch.start()
            self.addCleanup(patch.stop)

    def write(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text, encoding='utf-8')
        return path

    def pdf(self, name: str, pages: int, *, words: int = 60, blank: tuple[int, ...] = ()) -> Path:
        import pymupdf

        document = pymupdf.open()
        for number in range(1, pages + 1):
            page = document.new_page()
            if number not in blank:
                text = f'Chapter {number} topic{number}\n' + '\n'.join(
                    f'line {line} of page {number} explains topic{number}' for line in range(words // 6))
                page.insert_text((40, 60), text, fontsize=8)
            else:
                page.draw_rect(pymupdf.Rect(80, 80, 300, 300), fill=(0.2, 0.4, 0.8))
        path = self.root / name
        document.save(path)
        document.close()
        return path

    def ground(self, path: str, **options) -> TopicSource:
        locator = options.pop('locator', None)
        source = TopicSource(
            kind=TopicSourceKind.WORKSPACE_FILE, id='s1', source_id=path, label=path, position=0,
            metadata={'path': path, 'workspace_id': 'w1', **({'locator': locator} if locator else {})})
        return asyncio.run(workspace_sources.ground_workspace_source(source, **options))


class TheReader(Files):
    def test_a_note_is_not_cut_after_ten_lines(self):
        self.write('笔记.md', note(20))
        answer = reader.handle_request({'root': str(self.root), 'path': '笔记.md', 'max_chars': 60_000})
        self.assertTrue(answer['ok'], answer)
        self.assertIn('第 20 节第 11 行', ''.join(unit['text'] for unit in answer['units']))
        self.assertFalse(answer['truncated'])

    def test_max_chars_still_ends_a_read_and_the_cursor_goes_on(self):
        self.write('long.md', note(200))
        first = reader.handle_request({'root': str(self.root), 'path': 'long.md', 'max_chars': 2_000})
        self.assertTrue(first['truncated'])
        second = reader.handle_request(
            {'root': str(self.root), 'path': 'long.md', 'max_chars': 2_000, 'cursor': first['next_cursor']})
        self.assertGreater(second['units'][0]['unit_index'], 1)

    def test_a_pdf_keeps_its_page_budget(self):
        self.pdf('book.pdf', 14)
        answer = reader.handle_request({'root': str(self.root), 'path': 'book.pdf', 'max_chars': 60_000})
        self.assertEqual(len(answer['units']), 10)

    def test_a_budget_of_few_lines_is_dropped_for_formats_without_pages(self):
        for path in ('a.md', 'A.TXT', 'b.docx', 'c.xlsx'):
            self.assertEqual(without_page_budget(path, {'max_units': 3, 'max_chars': 9}), {'max_chars': 9})
        self.assertEqual(without_page_budget('a.pdf', {'max_units': 3}), {'max_units': 3})


class WhatTheModelSees(unittest.TestCase):
    @staticmethod
    def line(number: int, text: str, **more) -> dict:
        return {'kind': 'line', 'text': text, 'unit_index': number, 'extraction': 'text', 'status': 'ready',
                'locator': {'line_start': number, 'line_end': number}, **more}

    def test_neighbouring_lines_are_one_unit_with_one_range(self):
        units = joined_units([self.line(1, 'a\n'), self.line(2, 'b'), self.line(3, 'c\n')])
        self.assertEqual([(unit['text'], unit['locator']) for unit in units],
                         [('a\nb\nc\n', {'line_start': 1, 'line_end': 3})])
        self.assertEqual((units[0]['unit_index'], units[0]['unit_index_end']), (1, 3))

    def test_pages_pictures_tables_and_gaps_stay_apart(self):
        page = {'kind': 'page', 'text': 'p', 'locator': {'page': 1}}
        figure = self.line(2, 'figure', assets=[{'id': 'x'}])
        units = joined_units([self.line(1, 'a'), figure, self.line(3, 'b'), self.line(5, 'c'), page, page])
        self.assertEqual([unit['text'] for unit in units], ['a', 'figure', 'b', 'c', 'p', 'p'])
        self.assertEqual(units[1], figure)

    def test_rows_of_two_sheets_are_not_mixed(self):
        rows = [{'kind': 'worksheet_row', 'text': name, 'extraction': 'text', 'status': 'ready',
                 'locator': {'sheet': sheet, 'row': row, 'row_end': row}}
                for name, sheet, row in (('a', 'One', 1), ('b', 'One', 2), ('c', 'Two', 3))]
        self.assertEqual([unit['text'] for unit in joined_units(rows)], ['a\nb', 'c'])

    def test_the_reply_is_not_ten_times_its_text(self):
        import json

        lines = [self.line(number, f'第 {number} 行讲一个要点。\n') for number in range(1, 301)]
        body = model_view({'ok': True, 'units': lines, 'truncated': False, 'coverage': {
            'returned_locators': [unit['locator'] for unit in lines]}})
        text = sum(len(unit['text']) for unit in lines)
        self.assertLess(len(json.dumps(body, ensure_ascii=False)), text * 1.5)


class OneSource(Files):
    def test_a_long_note_is_read_to_its_last_line(self):
        self.write('笔记.md', note(120))
        source = self.ground('笔记.md', max_chars=200_000, whole=True)
        self.assertTrue(source.available)
        self.assertFalse(source.metadata['partial'])
        self.assertIn('第 120 节第 11 行', source.excerpt)
        self.assertLess(len(source.metadata['units']), 200)

    def test_a_pdf_longer_than_one_request_is_read_to_its_last_page(self):
        self.pdf('book.pdf', 95)
        source = self.ground('book.pdf', max_chars=300_000, whole=True)
        self.assertFalse(source.metadata['partial'])
        self.assertEqual([unit['locator']['page'] for unit in source.metadata['units']], list(range(1, 96)))
        self.assertGreater(len(self.requests), 1)

    def test_a_document_that_does_not_fit_is_read_in_parts_from_all_over_it(self):
        self.write('huge.md', note(4_000))
        source = self.ground('huge.md', max_chars=180_000, whole=True)
        self.assertTrue(source.metadata['partial'])
        self.assertLessEqual(len(source.excerpt), 180_000)
        starts = [unit['locator']['line_start'] for unit in source.metadata['units']]
        self.assertEqual(starts, sorted(starts))
        self.assertGreater(starts[-1], 4_000 * 13 * 0.6)

    def test_the_plain_call_stays_short_and_says_so(self):
        self.write('笔记.md', note(120))
        source = self.ground('笔记.md', max_chars=4_000)
        self.assertLessEqual(len(source.excerpt), 4_000)
        self.assertTrue(source.metadata['partial'])
        self.assertIn('partial excerpt', source.excerpt)

    def test_a_picked_page_is_not_the_rest_of_the_book(self):
        self.pdf('book.pdf', 60)
        source = self.ground('book.pdf', max_chars=300_000, whole=True, locator={'page': 30})
        pages = [unit['locator']['page'] for unit in source.metadata['units']]
        self.assertEqual((pages[0], len(pages)), (30, workspace_sources.MAX_DOCUMENT_UNITS))
        self.assertEqual(len(self.requests), 1)

    def test_a_whole_document_is_kept_until_the_file_changes(self):
        self.write('笔记.md', note(120))
        self.ground('笔记.md', max_chars=200_000, whole=True)
        self.requests.clear()
        again = self.ground('笔记.md', max_chars=200_000, whole=True)
        self.assertEqual([request['max_chars'] for request in self.requests], [512])
        self.assertIn('第 120 节', again.excerpt)
        again.metadata['units'].clear()
        self.assertTrue(self.ground('笔记.md', max_chars=200_000, whole=True).metadata['units'])
        self.write('笔记.md', note(3) + '\n新的结尾')
        self.assertIn('新的结尾', self.ground('笔记.md', max_chars=200_000, whole=True).excerpt)

    def test_readable_pages_do_not_ask_for_a_model_that_sees(self):
        self.pdf('book.pdf', 6)
        source = self.ground('book.pdf', max_chars=60_000, whole=True)
        self.assertFalse(source.metadata['requires_visual_input'])
        self.assertFalse(source.metadata['partial'])

    def test_a_page_without_text_still_has_to_be_looked_at(self):
        self.pdf('book.pdf', 6, blank=(4,))
        source = self.ground('book.pdf', max_chars=60_000, whole=True)
        self.assertTrue(source.metadata['requires_visual_input'])
        self.assertEqual([unit['locator']['page'] for unit in source.metadata['units'] if unit['assets']], [4])


class ATextbookTooLongForOneTurn(Files):
    """ADR 0060: the first turn gets parts of it, the next ones the whole text."""

    LIMIT = 60_000

    def lesson(self, path='教科书.md', **options):
        return self.ground(path, max_chars=self.LIMIT, whole=True, library=True, **options)

    def test_the_whole_text_is_there_once_it_has_been_read_behind_the_turn(self):
        self.write('教科书.md', note(900))
        first = self.lesson()
        self.assertTrue(first.metadata['partial'])
        self.assertLessEqual(len(first.excerpt), self.LIMIT)
        whole_documents.wait_until_read()
        self.requests.clear()
        second = self.lesson()
        self.assertEqual([request['max_chars'] for request in self.requests], [512])
        self.assertFalse(second.metadata['partial'])
        for number in range(1, 901):
            self.assertIn(f'第 {number} 节第 11 行', second.excerpt)
        # A book or a report asks for what fits, and still gets only that.
        self.assertLessEqual(len(self.ground('教科书.md', max_chars=self.LIMIT, whole=True).excerpt), self.LIMIT)

    def test_it_is_kept_when_the_app_restarts_and_read_again_when_the_file_changes(self):
        self.write('教科书.md', note(900))
        self.lesson()
        whole_documents.wait_until_read()
        workspace_sources._whole_documents.clear()
        self.requests.clear()
        self.assertIn('第 455 节第 3 行', self.lesson().excerpt)
        self.assertEqual(len(self.requests), 1)
        self.write('教科书.md', note(900).replace('要点', '重点'))
        changed = self.lesson()
        self.assertNotIn('要点', changed.excerpt)
        whole_documents.wait_until_read()
        self.assertIn('第 455 节第 3 行:这里讲主题455的一个重点', self.lesson().excerpt)
        self.assertEqual(len(list((self.root / '.state/document-text').glob('*'))), 1)

    def test_a_short_document_starts_nothing(self):
        self.write('教科书.md', note(20))
        with mock.patch.object(whole_documents, 'read_behind') as behind:
            self.assertFalse(self.lesson().metadata['partial'])
        behind.assert_not_called()

    def test_a_failed_read_is_not_repeated_with_every_message(self):
        self.write('教科书.md', note(900))
        read, tries = workspace_sources._read_document, []

        async def broken(workspace_id, **request):
            import threading

            if threading.current_thread().name == 'deeptutor-whole-document':
                tries.append(request)
                return {'ok': False}
            return await read(workspace_id, **request)

        with mock.patch.object(workspace_sources, '_read_document', broken), \
                self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            for _ in range(3):
                self.assertTrue(self.lesson().available)
                whole_documents.wait_until_read()
        self.assertEqual(len(tries), 1)

    def test_a_kept_text_that_is_damaged_is_read_again(self):
        self.write('教科书.md', note(900))
        self.lesson()
        whole_documents.wait_until_read()
        workspace_sources._whole_documents.clear()
        kept = next((self.root / '.state/document-text').glob('*.json'))
        kept.write_text('{"format": 1, "docum', encoding='utf-8')
        with self.assertLogs('deeptutor.learning.whole_documents', 'WARNING'):
            self.assertTrue(self.lesson().metadata['partial'])
        whole_documents.wait_until_read()
        self.assertFalse(self.lesson().metadata['partial'])

    def test_every_page_of_a_long_pdf_keeps_its_number(self):
        self.pdf('book.pdf', 130, words=360)
        self.LIMIT = 40_000
        self.assertTrue(self.lesson('book.pdf').metadata['partial'])
        whole_documents.wait_until_read()
        whole = self.lesson('book.pdf')
        self.assertEqual([unit['locator']['page'] for unit in whole.metadata['units']], list(range(1, 131)))

    def test_a_scanned_page_far_into_the_book_brings_its_picture(self):
        self.pdf('scan.pdf', 40, blank=tuple(range(2, 41)))
        source = self.lesson('scan.pdf')
        page = next(unit for unit in source.metadata['units'] if unit['locator']['page'] == 35)
        self.assertEqual((page['assets'], page['pictures_not_shown']), ([], 1))
        header = workspace_sources.unit_header(page)
        near = workspace_sources.units_in(f'{header}\n', source.metadata['units'])
        self.assertEqual([(unit['locator']['page'], len(unit['assets'])) for unit in near], [(35, 1)])
        self.assertNotIn('not looked at', workspace_sources.without_unseen_notes(header))


class TheCourseOfALongTextbook(Files):
    def materials(self, *paths):
        from deeptutor.learning.topic_materials import build_topic_materials

        return build_topic_materials([
            TopicSource(kind=TopicSourceKind.WORKSPACE_FILE, id=f's{place}', source_id=path, label=path,
                        position=place, metadata={'path': path, 'workspace_id': 'w1'})
            for place, path in enumerate(paths)])

    def test_a_passage_on_any_page_is_found_for_the_lesson(self):
        from deeptutor.learning import topic_materials
        from deeptutor.learning.corpus_index import build_materials_manifest, material_gap
        from deeptutor.learning.lesson_brief import build_lesson_brief

        self.write('教科书.md', note(900).replace('主题457的一个要点', '底物水平磷酸化的一个例子'))
        with mock.patch.object(topic_materials, 'MAX_BOOK_CHARS', 60_000):
            rows = []
            for _ in range(2):
                index = self.materials('教科书.md').source_index()
                brief = build_lesson_brief(build_materials_manifest(index), objective_id='k',
                                           objective_name='底物水平磷酸化')
                rows.append((brief.coverage, *map(material_gap, index.values())))
                whole_documents.wait_until_read()
        self.assertEqual(rows, [('none', 'only parts of it have been read so far'), ('full', '')])

    def test_the_last_of_many_textbooks_is_not_called_unreadable(self):
        names = [f'书{number}.md' for number in range(5)]
        for name in names:
            self.write(name, note(1_300))
        materials = self.materials(*names)
        self.assertEqual([row.available for row in materials.materials], [True] * 5)
        self.assertEqual(materials.warnings, [])

    def test_pages_without_text_are_counted_for_the_tutor(self):
        from deeptutor.learning.corpus_index import material_gap

        self.pdf('scan.pdf', 6, blank=(2, 5, 6))
        text = next(iter(self.materials('scan.pdf').source_index().values()))
        self.assertEqual(material_gap(text), '3 page(s) or picture(s) without text')


class PlansAndPieces(Files):
    def test_a_plan_sees_the_end_of_a_long_document(self):
        self.write('笔记.md', note(120))
        whole = self.ground('笔记.md', max_chars=200_000, whole=True)
        brief = workspace_sources.overview_of_source(whole, limit=12_000)
        self.assertLessEqual(len(brief.excerpt), 12_000)
        self.assertIn('第 1 节第 5 行', brief.excerpt)
        self.assertIn('主题120', brief.excerpt)
        self.assertTrue(brief.metadata['partial'])
        self.assertEqual(whole.metadata['partial'], False)

    def test_a_short_document_is_its_own_overview(self):
        self.write('short.md', note(2))
        whole = self.ground('short.md', max_chars=200_000, whole=True)
        self.assertIs(workspace_sources.overview_of_source(whole, limit=12_000), whole)

    def test_pieces_begin_at_headings_and_lose_nothing(self):
        text = note(30)
        pieces = text_pieces(text)
        self.assertEqual(''.join(piece['text'] for piece in pieces), text)
        self.assertGreater(len(pieces), 5)
        self.assertLessEqual(max(len(piece['text']) for piece in pieces), 3_000)
        self.assertTrue(all(piece['text'].startswith('## ') for piece in pieces))

    def test_one_long_line_uses_the_room_of_the_overview(self):
        shown = overview([{'kind': 'line', 'text': 'x' * 50_000, 'locator': {}}], limit=6_000)
        self.assertEqual([len(piece['text']) for piece in shown], [6_000])

    def test_a_sentence_is_not_a_heading(self):
        from deeptutor.learning.document_pieces import _is_heading

        for line in ('## 酶', '第一章 绪论', '第一章绪论', '1.2 米氏方程', 'Chapter 3 Enzymes', '一、酶的定义',
                     '(二)底物', '3、酶'):
            self.assertTrue(_is_heading(line), line)
        for line in ('第 2 节第 10 行:这里讲一个要点。', '1. 酶降低活化能,不改变平衡。', '酶'):
            self.assertFalse(_is_heading(line), line)

    def test_a_page_or_a_unit_with_a_picture_keeps_its_place(self):
        lines = [{'kind': 'line', 'text': f'{number}\n', 'locator': {'line_start': number, 'line_end': number}}
                 for number in range(1, 5)]
        lines[1]['assets'] = [{'id': 'x'}]
        self.assertEqual([piece['locator'] for piece in pieces_of(lines)],
                         [{'line_start': 1, 'line_end': 1}, {'line_start': 2, 'line_end': 2},
                          {'line_start': 3, 'line_end': 4}])

    def test_an_overview_keeps_its_limit_and_reaches_the_last_part(self):
        pieces = [{'kind': 'page', 'text': f'Chapter {number}\n' + 'x' * 900, 'locator': {'page': number}}
                  for number in range(1, 901)]
        shown = overview(pieces, limit=6_000)
        self.assertLessEqual(sum(len(piece['text']) for piece in shown), 6_000)
        self.assertGreater(shown[-1]['locator']['page'], 880)


class PicturesNobodyLookedAt(unittest.TestCase):
    @staticmethod
    def source(*units) -> TopicSource:
        return TopicSource(
            kind=TopicSourceKind.WORKSPACE_FILE, id='s1', source_id='a.pdf', label='a.pdf', available=True, excerpt='x',
            metadata={'path': 'a.pdf', 'workspace_id': 'w1', 'document_sha256': 'a' * 64,
                      'grounded_for_route': True, 'units': list(units)})

    @staticmethod
    def page(number: int, text: str = '', pictures: int = 1) -> dict:
        return {'kind': 'page', 'text': text, 'locator': {'page': number},
                'assets': [{'id': f'pdf-page:{number}', 'mime_type': 'image/png', 'locator': {'page': number}}] * pictures}

    def collect(self, *sources, sees=True):
        async def asset(_workspace_id, **request):
            import base64

            return {'ok': True, 'asset': {'id': request['asset_id'], 'mime_type': 'image/png',
                                          'data_base64': base64.b64encode(b'\x89PNG').decode()}}

        def visual(**_kwargs):
            if not sees:
                raise workspace_visuals.WorkspaceVisualError('no pictures')

        with mock.patch.object(workspace_sources, 'current_workspace_id', lambda: 'w1'), \
                mock.patch.object(workspace_visuals, 'assert_visual_model', visual), \
                mock.patch.object(workspace_visuals, '_read_asset', asset):
            return asyncio.run(workspace_visuals.collect_workspace_visuals(list(sources)))

    def test_a_model_without_eyes_still_gets_the_text(self):
        found = self.collect(self.source(self.page(1, 'text', 0), self.page(2)), sees=False)
        self.assertEqual((found.content, found.unseen), ([], 1))
        self.assertIn('1 picture(s)', found.unseen_note())
        self.assertIn('Do not describe the pictures', found.unseen_note())

    def test_pictures_alone_and_a_model_without_eyes_fail_openly(self):
        with self.assertRaises(workspace_visuals.WorkspaceVisualError):
            self.collect(self.source(self.page(1), self.page(2)), sees=False)

    def test_pictures_left_out_by_the_reader_are_counted(self):
        unit = {**self.page(1, 'text', 0), 'pictures_not_shown': 7}
        self.assertEqual(self.collect(self.source(unit)).unseen, 7)

    def test_nothing_left_out_says_nothing(self):
        self.assertEqual(self.collect(self.source(self.page(1, 'text', 0))).unseen_note(), '')


if __name__ == '__main__':
    unittest.main()
