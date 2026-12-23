"""What a learner sees in a Word, PowerPoint or Excel file must reach the model and the reading page."""

from __future__ import annotations

import io
from pathlib import Path
import re
import sys
import tempfile
import unittest
import zipfile

from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'upstream' / 'DeepTutor'), str(ROOT)]

from deeptutor.utils.document_extractor import extract_text_from_bytes  # noqa: E402
from scripts import workspace_document_reader as reader  # noqa: E402

NAMES = ' '.join(
    f'xmlns:{prefix}="{uri}"'
    for prefix, uri in {
        'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
        'wp': 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing',
        'wps': 'http://schemas.microsoft.com/office/word/2010/wordprocessingShape',
        'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
        'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
        'a14': 'http://schemas.microsoft.com/office/drawing/2010/main',
        'm': 'http://schemas.openxmlformats.org/officeDocument/2006/math',
        'mc': 'http://schemas.openxmlformats.org/markup-compatibility/2006',
        'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
        'dgm': 'http://schemas.openxmlformats.org/drawingml/2006/diagram',
        'v': 'urn:schemas-microsoft-com:vml',
    }.items()
)
# v = Vmax[S] / (Km + [S]) as the formula editor of Office writes it.
MICHAELIS = (
    '<m:oMath><m:r><m:t>v=</m:t></m:r><m:f><m:num><m:sSub><m:e><m:r><m:t>V</m:t></m:r></m:e>'
    '<m:sub><m:r><m:t>max</m:t></m:r></m:sub></m:sSub><m:r><m:t>[S]</m:t></m:r></m:num>'
    '<m:den><m:sSub><m:e><m:r><m:t>K</m:t></m:r></m:e><m:sub><m:r><m:t>m</m:t></m:r></m:sub></m:sSub>'
    '<m:r><m:t>+[S]</m:t></m:r></m:den></m:f></m:oMath>'
)
IN_LATEX = r'\(v=\frac{{V}_{max}[S]}{{K}_{m}+[S]}\)'


def xml(text: str):
    """One element, with the prefixes that Office uses."""
    return etree.fromstring(re.sub(r'^<([\w:]+)', rf'<\1 {NAMES}', text.strip(), count=1))


def shape(paragraphs: str, number: int = 40) -> str:
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{number}" name="TextBox {number}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>' + paragraphs + '</p:txBody></p:sp>'
    )


def run(text: str, properties: str = '') -> str:
    return f'<a:r><a:rPr lang="zh-CN"{properties if properties.startswith(" ") else ""}>' + (
        properties if properties.startswith('<') else ''
    ) + f'</a:rPr><a:t>{text}</a:t></a:r>'


class OfficeContent(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def read(self, name: str) -> dict:
        result = reader.handle_request({'action': 'read', 'root': str(self.root), 'path': name})
        self.assertTrue(result['ok'], result)
        return result

    def own(self, name: str) -> str:
        """The same file as an attachment of a chat, a preview or the only source of a goal."""
        return extract_text_from_bytes(name, (self.root / name).read_bytes())

    # -- PowerPoint ---------------------------------------------------------

    def slide(self, *elements: str, prepare=None) -> dict:
        """Read a deck of one slide with these elements behind its title."""
        from pptx import Presentation

        deck = Presentation()
        page = deck.slides.add_slide(deck.slide_layouts[5])
        page.shapes.title.text = '第三章 酶'
        for element in elements:
            page.shapes._spTree.append(xml(element))
        if prepare:
            prepare(page)
        deck.save(self.root / 'deck.pptx')
        return self.read('deck.pptx')

    def test_a_text_box_with_a_formula_is_read_whole(self) -> None:
        # PowerPoint keeps such a box twice: as it is, and as a picture for older programs.
        box = (
            '<mc:AlternateContent><mc:Choice Requires="a14">'
            + shape(f'<a:p>{run("米氏方程：")}<a14:m>{MICHAELIS}</a14:m>{run("，其中 Km 是米氏常数。")}</a:p>')
            + '</mc:Choice><mc:Fallback>' + shape(f'<a:p>{run(" ")}</a:p>') + '</mc:Fallback></mc:AlternateContent>'
        )
        result = self.slide(box, shape(f'<a:p>{run("公式后面的文字")}</a:p>', 41))
        self.assertEqual(
            result['text'], f'第三章 酶\n米氏方程：{IN_LATEX}，其中 Km 是米氏常数。\n公式后面的文字'
        )
        self.assertEqual(result['coverage']['formula_count'], 1)
        self.assertEqual(self.own('deck.pptx'), '--- Slide 1 ---\n' + result['text'])

    def test_a_formula_in_a_table_stays_in_its_cell(self) -> None:
        from pptx.util import Inches

        def add_table(page) -> None:
            table = page.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(2)).table
            for row, cells in enumerate((('名称', '公式'), ('米氏方程', ''))):
                for column, text in enumerate(cells):
                    table.cell(row, column).text = text
            table.cell(1, 1)._tc.txBody.findall(f'{{{reader.DRAWING_NS}}}p')[0].append(
                xml(f'<a14:m>{MICHAELIS}</a14:m>')
            )
            table.cell(1, 0).text = '米氏方程\n（稳态）'

        for text in (self.slide(prepare=add_table)['text'], self.own('deck.pptx')):
            self.assertIn(f'名称\t公式\n米氏方程 （稳态）\t{IN_LATEX}', text)

    def test_the_numbers_of_a_chart_are_read(self) -> None:
        from pptx.chart.data import CategoryChartData, XyChartData
        from pptx.enum.chart import XL_CHART_TYPE
        from pptx.util import Inches

        place = Inches(1), Inches(2), Inches(6), Inches(4)

        def add_charts(page) -> None:
            data = CategoryChartData()
            data.categories = ['20℃', '37℃']
            data.add_series('野生型', (35, 100))
            data.add_series('突变体', (12.5, None))
            chart = page.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, *place, data).chart
            chart.has_title = True
            chart.chart_title.text_frame.text = '温度对酶活的影响'
            chart.value_axis.has_title = True
            chart.value_axis.axis_title.text_frame.text = '相对酶活 (%)'
            points = XyChartData()
            series = points.add_series('反应速率')
            series.add_data_point(0.1, 2)
            series.add_data_point(0.5, 6)
            page.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, *place, points)

        text = self.slide(prepare=add_charts)['text']
        self.assertIn(
            '[Chart] 温度对酶活的影响 (相对酶活 (%))\n\t野生型\t突变体\n20℃\t35\t12.5\n37℃\t100\t', text
        )
        self.assertIn('\t反应速率\n0.1\t2\n0.5\t6', text)
        self.assertEqual(self.own('deck.pptx'), '--- Slide 1 ---\n' + text)

    def test_a_smartart_diagram_is_read_as_a_list(self) -> None:
        from pptx.opc.package import Part
        from pptx.opc.packuri import PackURI

        def point(number: int, text: str, kind: str = '') -> str:
            return f'<dgm:pt modelId="{number}"{kind}><dgm:t><a:bodyPr/><a:p>{run(text)}</a:p></dgm:t></dgm:pt>'

        model = etree.tostring(xml(
            '<dgm:dataModel><dgm:ptLst><dgm:pt modelId="1" type="doc"/>' + point(4, '己糖激酶') + point(2, '糖酵解')
            + point(3, '三羧酸循环') + point(9, '', ' type="sibTrans"')
            + '</dgm:ptLst><dgm:cxnLst><dgm:cxn modelId="11" srcId="1" destId="3" srcOrd="1"/>'
            '<dgm:cxn modelId="10" srcId="1" destId="2" srcOrd="0"/><dgm:cxn modelId="12" srcId="2" destId="4" srcOrd="0"/>'
            '<dgm:cxn modelId="13" type="presOf" srcId="4" destId="9" srcOrd="0"/></dgm:cxnLst></dgm:dataModel>'
        ))

        def add_diagram(page) -> None:
            part = Part(PackURI('/ppt/diagrams/data1.xml'),
                        'application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml',
                        page.part.package, model)
            relation = page.part.relate_to(
                part, 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramData')
            page.shapes._spTree.append(xml(
                '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="50" name="图示"/><p:cNvGraphicFramePr/><p:nvPr/>'
                '</p:nvGraphicFramePr><p:xfrm/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/diagram">'
                f'<dgm:relIds r:dm="{relation}"/></a:graphicData></a:graphic></p:graphicFrame>'
            ))

        self.assertIn('[Diagram]\n- 糖酵解\n  - 己糖激酶\n- 三羧酸循环', self.slide(prepare=add_diagram)['text'])

    def test_speaker_notes_reach_the_chat(self) -> None:
        def add_notes(page) -> None:
            page.notes_slide.notes_text_frame.text = '考点：竞争性抑制只改变 Km。'

        self.slide(prepare=add_notes)
        self.assertEqual(self.own('deck.pptx'), '--- Slide 1 ---\n第三章 酶\n[Speaker notes]\n考点：竞争性抑制只改变 Km。')

    def test_a_drawing_that_cannot_be_read_is_named_as_left_out(self) -> None:
        broken = (
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="50" name="图示"/><p:cNvGraphicFramePr/><p:nvPr/>'
            '</p:nvGraphicFramePr><p:xfrm/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/diagram">'
            '<dgm:relIds r:dm="rId99"/></a:graphicData></a:graphic></p:graphicFrame>'
        )
        result = self.slide(broken)
        self.assertEqual(result['text'], '第三章 酶')
        self.assertIn('slide_object_diagram', result['coverage']['unresolved'])
        self.assertEqual(self.own('deck.pptx'), '--- Slide 1 ---\n第三章 酶\n[此处未能读取：SmartArt 图形]')

    def test_automatic_numbers_of_questions_and_choices_are_read(self) -> None:
        def item(text: str, style: str = '', level: str = '') -> str:
            number = f'<a:buFont typeface="+mj-lt"/><a:buAutoNum type="{style}"/>' if style else '<a:buNone/>'
            return f'<a:p><a:pPr{level}>{number}</a:pPr>{run(text)}</a:p>'

        deep = ' lvl="1"'
        text = self.slide(shape(
            item('下列哪种酶催化糖酵解的第一步？', 'arabicPeriod')
            + item('己糖激酶', 'alphaUcPeriod', deep) + item('烯醇化酶', 'alphaUcPeriod', deep)
            + item('Km 的单位是？', 'arabicPeriod')
            + item('mol/L', 'alphaUcPeriod', deep)
            + item('说明') + item('重新编号', 'arabicPeriod')
        ))['text']
        self.assertIn(
            '1. 下列哪种酶催化糖酵解的第一步？\nA. 己糖激酶\nB. 烯醇化酶\n2. Km 的单位是？\nA. mol/L\n说明\n1. 重新编号', text
        )

    def test_signs_of_symbol_fonts_and_exponents_on_a_slide(self) -> None:
        arrow = '<a:sym typeface="Wingdings" pitchFamily="2" charset="2"/>'
        greek = '<a:latin typeface="Symbol" pitchFamily="18" charset="2"/>'
        up = ' baseline="30000"'
        text = self.slide(shape(
            f'<a:p>{run("葡萄糖")}{run("à", arrow)}{run("丙酮酸，加入 5 µM", arrow)}</a:p>'
            f'<a:p>{run("A")}{run(chr(0xF0E0), arrow)}{run("B")}</a:p>'
            f'<a:p>{run("a", greek)}{run("-螺旋，5 ")}{run("m", greek)}{run("M")}</a:p>'
            f'<a:p>{run("每毫升 10")}{run("6", up)}{run(" 个细胞，Kd=10")}{run("-", up)}{run("8", up)}{run(" mol/L")}</a:p>'
            f'<a:p>{run("37")}{run("o", up)}{run("C 时 Ca")}{run("2+", up)}{run(" 与 H")}{run("2", " baseline=" + chr(34) + "-25000" + chr(34))}{run("O")}</a:p>'
        ))['text']
        self.assertIn(
            '葡萄糖→丙酮酸，加入 5 µM\nA→B\nα-螺旋，5 μM\n每毫升 10⁶ 个细胞，Kd=10⁻⁸ mol/L\n37°C 时 Ca2+ 与 H2O', text
        )

    # -- Word ---------------------------------------------------------------

    def document(self, *paragraphs: str) -> dict:
        from docx import Document

        document = Document()
        for paragraph in paragraphs:
            document.element.body.insert(len(document.element.body) - 1, xml(paragraph))
        document.save(self.root / 'notes.docx')
        return self.read('notes.docx')

    def test_the_text_of_a_word_text_box_is_read_once(self) -> None:
        inside = '<w:txbxContent><w:p><w:r><w:t>酶降低活化能</w:t></w:r></w:p></w:txbxContent>'
        result = self.document(
            '<w:p><w:r><w:t>重点：</w:t></w:r><w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wp:anchor>'
            '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
            f'<wps:wsp><wps:txbx>{inside}</wps:txbx></wps:wsp></a:graphicData></a:graphic></wp:anchor></w:drawing></mc:Choice>'
            f'<mc:Fallback><w:pict><v:shape><v:textbox>{inside}</v:textbox></v:shape></w:pict></mc:Fallback>'
            '</mc:AlternateContent></w:r></w:p>'
        )
        self.assertEqual(result['text'], '重点：酶降低活化能')
        self.assertEqual(self.own('notes.docx'), '重点：酶降低活化能')

    def test_signs_and_exponents_in_word(self) -> None:
        def raised(text: str) -> str:
            return f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>{text}</w:t></w:r>'

        def plain(text: str) -> str:
            return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'

        result = self.document(
            '<w:p><w:r><w:sym w:font="Symbol" w:char="F061"/></w:r>' + plain('-螺旋 ')
            + '<w:r><w:sym w:font="Wingdings" w:char="F0E0"/></w:r>' + plain(' ')
            + f'<w:r><w:rPr><w:rFonts w:ascii="Symbol" w:hAnsi="Symbol"/></w:rPr><w:t>{chr(0xF062)}</w:t></w:r>'
            + plain('-折叠') + '<w:r><w:noBreakHyphen/><w:t>结束</w:t></w:r></w:p>',
            '<w:p>' + plain('[H') + raised('+') + plain(']=10') + raised('-7') + plain(' mol/L，2')
            + raised('n') + plain(' 个细胞；[A-]/[HA]=10') + raised('pH-pKa') + plain('；见文献') + raised('[3]')
            + plain('，10') + '<w:r><w:rPr><w:position w:val="8"/><w:sz w:val="19"/></w:rPr><w:t>5</w:t></w:r></w:p>',
        )
        self.assertEqual(
            result['text'], 'α-螺旋 → β-折叠-结束\n\n[H+]=10⁻⁷ mol/L，2ⁿ 个细胞；[A-]/[HA]=10^(pH-pKa)；见文献[3]，10⁵'
        )
        self.assertEqual(result['coverage']['unresolved'], [])
        self.assertEqual(self.own('notes.docx'), result['text'])

    def test_a_question_sheet_in_the_chat_keeps_numbers_rows_and_footnotes(self) -> None:
        from docx import Document
        from docx.opc.constants import CONTENT_TYPE, RELATIONSHIP_TYPE
        from docx.opc.packuri import PackURI
        from docx.opc.part import Part
        from docx.shared import Inches
        from PIL import Image

        picture = io.BytesIO()
        Image.effect_noise((160, 120), 60).save(picture, 'PNG')
        document = Document()
        document.add_paragraph('什么是 Km？', style='List Number')
        question = document.add_paragraph('看图回答。', style='List Number')
        question.add_run().add_picture(picture, Inches(1))
        # Tab stops of the options; they are no tabs in the text.
        question.paragraph_format.tab_stops.add_tab_stop(Inches(2))
        table = document.add_table(2, 2)
        for row, cells in enumerate((('底物', '速率'), ('0.5', '12'))):
            for column, words in enumerate(cells):
                table.cell(row, column).text = words
        note = f'<w:footnotes {NAMES}><w:footnote w:id="2"><w:p><w:r><w:t>见朱圣庚第四版</w:t></w:r></w:p></w:footnote></w:footnotes>'
        part = Part(PackURI('/word/footnotes.xml'), CONTENT_TYPE.WML_FOOTNOTES, note.encode(), document.part.package)
        document.part.relate_to(part, RELATIONSHIP_TYPE.FOOTNOTES)
        document.save(self.root / 'sheet.docx')

        self.assertEqual(
            self.own('sheet.docx'),
            '1. 什么是 Km？\n\n2. 看图回答。\n[图片 1: image-01.png]\n\n底物\t速率\n0.5\t12\n\n[Footnotes]\n见朱圣庚第四版',
        )

    # -- Excel --------------------------------------------------------------

    def workbook(self, change=lambda sheet: sheet) -> dict:
        """A sheet as Excel saves it: a formula together with its result."""
        from openpyxl import Workbook

        book = Workbook()
        sheet = book.active
        sheet.title = '酶活'
        for row in (['底物', '速率1', '速率2', '平均'], [1, 0.1, 0.2, '=AVERAGE(B2:C2)'], [], [2, 0.5, 0.7, None]):
            sheet.append(row)
        raw = io.BytesIO()
        book.save(raw)
        with zipfile.ZipFile(raw) as source, zipfile.ZipFile(self.root / 'table.xlsx', 'w') as target:
            for item in source.infolist():
                content = source.read(item)
                if item.filename == 'xl/worksheets/sheet1.xml':
                    text = re.sub(r'(<f>AVERAGE\(B2:C2\)</f>)<v ?/?>(?:</v>)?', r'\1<v>0.15000000000000002</v>', content.decode())
                    self.assertIn('0.15000000000000002', text)
                    content = change(text).encode()
                target.writestr(item, content)
        return self.read('table.xlsx')

    def test_a_computed_cell_gives_its_result_and_its_formula(self) -> None:
        result = self.workbook()
        self.assertEqual(
            [(unit['locator']['row'], unit['text']) for unit in result['units']],
            [(1, '底物\t速率1\t速率2\t平均'), (2, '1\t0.1\t0.2\t0.15 (=AVERAGE(B2:C2))'), (4, '2\t0.5\t0.7')],
        )
        self.assertEqual(self.own('table.xlsx'), '--- Sheet: 酶活 ---\n' + result['text'].replace('\n\n', '\n'))

    def test_a_sheet_whose_size_is_missing_or_wrong_is_read_whole(self) -> None:
        for name, size in (('missing', ''), ('wrong', '<dimension ref="A1"/>')):
            with self.subTest(name):
                text = self.workbook(lambda sheet: re.sub(r'<dimension [^>]*>', size, sheet))['text']
                self.assertIn('0.15 (=AVERAGE(B2:C2))', text)

    def test_the_result_of_an_array_formula(self) -> None:
        text = self.workbook(
            lambda sheet: sheet.replace('<f>AVERAGE(B2:C2)</f>', '<f t="array" ref="D2">SUM(B2:C2*A2)</f>')
        )['text']
        self.assertIn('0.15 (=SUM(B2:C2*A2))', text)


if __name__ == '__main__':
    unittest.main()
