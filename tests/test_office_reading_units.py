"""Word, Excel and PowerPoint files open as sections a person can read."""
from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from integration import shared_document_extraction as shared

NOTE = 'Image content is pending. Use read_document_image with the selected model.'


def paragraph(number, text, **extra):
    return {'kind': 'paragraph', 'text': text, 'locator': {'paragraph': number}, **extra}


def picture(index, name='source-a.png'):
    return {'name': name, 'mime_type': 'image/png', 'data': b'png', 'unit_index': index}


class OfficeUnitTests(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)

    def read(self, name, rows, *, images=(), warnings=(), document=None):
        from deeptutor.reading.extract import extract_material

        path = self.directory / name
        document.save(path) if document is not None else path.write_bytes(b'x')
        result = {'units': rows, 'images': list(images), 'warnings': list(warnings)}
        with patch.object(shared, 'extract_document', return_value=result):
            return extract_material(path)

    def test_paragraphs_become_one_section_without_source_lines(self):
        rows = [paragraph(1, '溶酶体'), paragraph(2, ''), paragraph(3, '含有多种水解酶。'), paragraph(4, '来自高尔基体。')]
        reading = self.read('lys.docx', rows)
        self.assertEqual(reading.units, ('溶酶体\n\n含有多种水解酶。\n\n来自高尔基体。',))
        self.assertEqual([row.title for row in reading.outline], ['溶酶体'])
        self.assertEqual(reading.unit, 'section')

    def test_long_files_are_cut_at_a_reading_length(self):
        rows = [paragraph(n, f'第{n}段。' + '内容' * 200) for n in range(1, 41)]
        reading = self.read('long.docx', rows)
        self.assertLess(len(reading.units), 10)
        self.assertLessEqual(max(map(len, reading.units)), 4300)
        text = '\n\n'.join(reading.units)
        for n in range(1, 41):
            self.assertEqual(text.count(f'第{n}段。'), 1)

    def test_one_very_long_paragraph_loses_nothing_and_each_part_has_a_label(self):
        text = '。'.join(f'第{n}句说明细胞器的功能' for n in range(1200)) + '。'
        reading = self.read('one.docx', [paragraph(1, text)])
        self.assertGreater(len(reading.units), 1)
        self.assertEqual(''.join(reading.units), text)
        self.assertTrue(all(row.title for row in reading.outline))

    def test_word_headings_give_the_outline(self):
        from docx import Document

        document = Document()
        document.add_heading('第一章 细胞膜', level=1)
        document.add_paragraph('膜' * 800)
        document.add_heading('流动性', level=2)
        document.add_paragraph('短。')
        document.add_heading('第二章 细胞核', level=1)
        rows = [paragraph(1, '第一章 细胞膜'), paragraph(2, '膜' * 800), paragraph(3, '流动性'),
                paragraph(4, '短。'), paragraph(5, '第二章 细胞核')]
        reading = self.read('book.docx', rows, document=document)
        self.assertEqual([(row.locator, row.level, row.title) for row in reading.outline],
                         [(1, 1, '第一章 细胞膜'), (2, 2, '流动性'), (2, 1, '第二章 细胞核')])
        self.assertTrue(reading.units[0].startswith('# 第一章 细胞膜\n\n膜'))
        self.assertIn('## 流动性\n\n短。\n\n# 第二章 细胞核', reading.units[1])

    def test_pictures_stay_between_their_paragraphs(self):
        rows = [paragraph(1, '图一如下'), paragraph(2, '', status='partial'), paragraph(3, '图后文字')]
        reading = self.read('fig.docx', rows, images=[picture(1)])
        self.assertEqual(reading.units[0].split('\n\n[Document')[0], '图一如下\n\n[图片 1: source-a.png]\n\n图后文字')
        self.assertEqual([(item.name, item.locator) for item in reading.media], [('source-a.png', 1)])

    def test_a_section_never_holds_more_pictures_than_one_question_carries(self):
        rows = [paragraph(n, f'图{n}') for n in range(1, 11)]
        reading = self.read('many.docx', rows, images=[picture(n, f'source-{n}.png') for n in range(10)])
        counts = [unit.count('[图片 ') for unit in reading.units]
        self.assertEqual(sum(counts), 10)
        self.assertLessEqual(max(counts), 4)
        for item in reading.media:
            self.assertIn(item.name, reading.units[item.locator - 1])

    def test_every_slide_stays_a_unit_also_without_words(self):
        rows = [{'text': '线粒体\n内膜折叠', 'locator': {'slide': 1}},
                {'text': '[Source image pending: use read_document_image with the selected model.]',
                 'text_is_placeholder': True, 'status': 'partial', 'locator': {'slide': 2}},
                {'text': '', 'locator': {'slide': 3}}]
        reading = self.read('s.pptx', rows, images=[picture(1)], warnings=[
            NOTE, '--- Slide 2 --- contains incomplete extraction. Check the original image at this location.'])
        self.assertEqual((reading.unit, len(reading.units)), ('slide', 3))
        self.assertTrue(reading.units[0].startswith('线粒体\n内膜折叠\n\n[Document reading notes]\n- Image content'))
        self.assertIn('Incomplete extraction in unit 2.', reading.units[0])
        self.assertNotIn('--- Slide', ''.join(reading.units))
        self.assertEqual([row.title for row in reading.outline], ['线粒体', '', ''])

    def test_worksheets_are_sections_named_after_the_sheet(self):
        rows = [{'text': f'{sheet}{n}\t1', 'locator': {'sheet': sheet, 'row': n}}
                for sheet in ('甲', '乙') for n in (1, 2)] + [{'text': '\t\t', 'locator': {'sheet': '乙', 'row': 3}}]
        reading = self.read('t.xlsx', rows)
        self.assertEqual(reading.units, ('## 甲\n甲1\t1\n甲2\t1', '## 乙\n乙1\t1\n乙2\t1'))
        self.assertEqual([row.title for row in reading.outline], ['甲', '乙'])

    def test_footnotes_follow_the_body_in_a_section_of_their_own(self):
        rows = [paragraph(1, '正文'), {'text': '脚注', 'locator': {'part': '/word/footnotes.xml', 'section': 'word_supplement'}}]
        self.assertEqual(self.read('n.docx', rows).units, ('正文', '脚注'))

    def test_paragraph_numbers_match_the_shared_reader(self):
        from docx import Document
        from deeptutor.reading.office_units import word_headings

        document = Document()
        document.add_paragraph('前言')
        table = document.add_table(rows=1, cols=1)
        table.cell(0, 0).text = '表格里的段落不计数'
        document.add_heading('结论', level=2)
        stream = io.BytesIO()
        document.save(stream)
        path = self.directory / 'x.docx'
        path.write_bytes(stream.getvalue())
        self.assertEqual(word_headings(path), {2: 2})

    def test_only_the_documents_own_words_are_read_aloud(self):
        from deeptutor.reading.service_lines import spoken_text

        self.assertEqual(spoken_text(
            '--- Slide 1 ---\n线粒体\n- 内膜\n\n[Document reading notes]\n- PPTX returns text.\n- Image content is pending.\n'
            '[Image 1: source-a.png]\n[图片 2: source-b.png]\n[Speaker notes]\n看图'), '线粒体\n- 内膜\n\n看图')
        self.assertEqual(spoken_text('[Source image pending: use read_document_image.]\n[图片 1: a.png]'), '')


if __name__ == '__main__':
    unittest.main()
