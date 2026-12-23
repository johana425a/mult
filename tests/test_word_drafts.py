"""A Word file taken into a draft, and a draft exported to Word, say the same as before."""

from io import BytesIO
import json
from pathlib import Path
import zipfile

import docx
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import parse_xml
import pytest

from deeptutor.co_writer import docx_converter
from deeptutor.co_writer.docx_converter import (
    DocxConversionError,
    docx_to_markdown,
    markdown_to_docx,
)
from deeptutor.co_writer.storage import _build_preview
from deeptutor.utils.document_extractor import extract_text_from_bytes

#: What the page shows in place of the sentences of the import.
CHINESE = json.loads(
    (Path(__file__).parents[1] / "upstream/DeepTutor/web/locales/zh/standalone.json").read_text("utf-8")
)
NAMESPACES = " ".join(
    f'xmlns:{name}="{address}"'
    for name, address in {
        "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
        "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
        "v": "urn:schemas-microsoft-com:vml",
        "o": "urn:schemas-microsoft-com:office:office",
        "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    }.items()
)
FRACTION = (
    "<m:oMath><m:r><m:t>v=</m:t></m:r><m:f><m:num><m:r><m:t>V[S]</m:t></m:r></m:num>"
    "<m:den><m:r><m:t>K+|S|</m:t></m:r></m:den></m:f></m:oMath>"
)


def run(text: str, look: str = "") -> str:
    return f'<w:r><w:rPr>{look}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def word(*blocks: str, change=lambda document: None) -> bytes:
    """A Word file with *blocks*, each the inside of a paragraph or a block of its own."""
    document = docx.Document()
    end = document.element.body.sectPr
    for block in blocks:
        whole = block if block.startswith(("<w:p>", "<w:tbl>", "<w:sdt>")) else f"<w:p>{block}</w:p>"
        name, rest = whole[1:].split(">", 1)
        end.addprevious(parse_xml(f"<{name} {NAMESPACES}>{rest}"))
    change(document)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def styled(style: str, text: str) -> str:
    return f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>{run(text)}'


def test_equations_and_raised_signs_come_along():
    draft = docx_to_markdown(
        word(
            run("米氏方程 ") + FRACTION + run("，[S] 是底物浓度。"),
            f"<m:oMathPara>{FRACTION}</m:oMathPara>",
            run("K") + run("m", '<w:vertAlign w:val="subscript"/>') + run(" = 2.0×10")
            + run("-", '<w:vertAlign w:val="superscript"/>')
            + run("6", '<w:vertAlign w:val="superscript"/>') + run(" mol/L"),
            run("a", '<w:rFonts w:ascii="Symbol" w:hAnsi="Symbol"/>') + run("-螺旋"),
        )
    )
    assert draft.split("\n\n") == [
        r"米氏方程 $v=\frac{V[S]}{K+|S|}$，[S] 是底物浓度。",
        "$$\n" + r"v=\frac{V[S]}{K+|S|}" + "\n$$",
        "K<sub>m</sub> = 2.0×10<sup>-6</sup> mol/L",
        "α-螺旋",
    ]


def test_a_formula_from_word_can_be_read_after_it_went_back():
    def letter(base: str, below: str) -> str:
        return (
            f"<m:sSub><m:e><m:r><m:t>{base}</m:t></m:r></m:e>"
            f"<m:sub><m:r><m:t>{below}</m:t></m:r></m:sub></m:sSub>"
        )

    equation = (
        "<m:oMath><m:r><m:t>v=</m:t></m:r><m:f><m:num>" + letter("V", "max")
        + "<m:r><m:t>[S]</m:t></m:r></m:num><m:den>" + letter("K", "m")
        + "<m:r><m:t>+[S]</m:t></m:r></m:den></m:f></m:oMath>"
    )
    draft = docx_to_markdown(word(run("米氏方程 ") + equation))
    assert draft == r"米氏方程 $v=\frac{{V}_{max}[S]}{{K}_{m}+[S]}$"
    (paragraph,) = docx.Document(BytesIO(markdown_to_docx(draft))).paragraphs
    assert paragraph.text == "米氏方程 v=Vmax[S]/(Km+[S])"


def test_what_word_keeps_in_pieces_gets_its_marks_once_and_beside_no_space():
    bold, italic = "<w:b/>", "<w:i/>"
    draft = docx_to_markdown(
        word(
            run("重点：", bold) + run("米氏常数（", bold) + run("K", bold)
            + run("m", bold + '<w:vertAlign w:val="subscript"/>') + run("） ", bold) + run("越大越弱"),
            run("注意") + run(" 竞争性抑制 ", bold) + run("与") + run("in vivo", italic),
            run("不加粗", '<w:b w:val="0"/>') + run("  ", bold) + run("5*3，K_m，[1](a)，~~x~~"),
            "    " + run("    开头空了四格"),
            run("> 37 ℃ 时失活"),
        )
    )
    assert draft.split("\n\n") == [
        "**重点：米氏常数（K<sub>m</sub>）** 越大越弱",
        "注意 **竞争性抑制** 与*in vivo*",
        r"不加粗  5\*3，K_m，[1\](a)，\~\~x\~\~",
        "开头空了四格",
        r"\> 37 ℃ 时失活",
    ]


def test_text_in_a_revision_a_field_or_a_control_is_not_left_out():
    draft = docx_to_markdown(
        word(
            run("保留") + f"<w:ins>{run('补上的')}</w:ins>"
            + "<w:del><w:r><w:delText>删掉的</w:delText></w:r></w:del>"
            + f'<w:smartTag w:uri="x" w:element="place">{run("中国")}</w:smartTag>'
            + f"<w:sdt><w:sdtContent>{run('控件')}</w:sdtContent></w:sdt>"
            + f'<w:fldSimple w:instr="DATE">{run("2026")}</w:fldSimple>',
            f"<w:sdt><w:sdtContent><w:p>{run('整段的控件')}</w:p></w:sdtContent></w:sdt>",
            '<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/></w:docPartObj>'
            f"</w:sdtPr><w:sdtContent><w:p>{run('第一章 酶 1')}</w:p></w:sdtContent></w:sdt>",
            run("正文") + "<w:r><mc:AlternateContent><mc:Choice Requires=\"wps\"><w:drawing>"
            f"<w:txbxContent><w:p>{run('框里的话')}</w:p></w:txbxContent></w:drawing></mc:Choice>"
            f"<mc:Fallback><w:pict><w:txbxContent><w:p>{run('框里的话')}</w:p></w:txbxContent></w:pict>"
            "</mc:Fallback></mc:AlternateContent></w:r>",
        )
    )
    assert draft.split("\n\n") == ["保留补上的中国控件2026", "整段的控件", "正文", "框里的话"]


@pytest.mark.parametrize(
    ("text", "picture", "formula"),
    [
        ("见图", "【此处的图片没有导入】", "【此处的公式没有导入】"),
        ("See", "(A picture was not imported here.)", "(A formula was not imported here.)"),
    ],
)
def test_the_draft_says_where_something_was_left_out(text, picture, formula):
    draft = docx_to_markdown(
        word(
            run(text) + '<w:r><w:drawing><a:blip r:embed="rId99"/></w:drawing></w:r>',
            '<w:r><w:object><v:shape><v:imagedata r:id="rId98"/></v:shape>'
            '<o:OLEObject ProgID="Equation.DSMT4"/></w:object></w:r>',
        )
    )
    assert draft == f"{text}{picture}\n\n{formula}"


def test_footnotes_follow_the_text():
    def with_note(document) -> None:
        note = (
            f"<w:footnotes {NAMESPACES}><w:footnote w:id=\"2\"><w:p><w:r><w:footnoteRef/></w:r>"
            f"{run(' 朱圣庚，第四版')}</w:p></w:footnote></w:footnotes>"
        )
        part = Part(
            PackURI("/word/footnotes.xml"),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
            note.encode(),
            document.part.package,
        )
        document.part.relate_to(part, RELATIONSHIP_TYPE.FOOTNOTES)

    text = run("酶是催化剂") + '<w:r><w:footnoteReference w:id="2"/></w:r>' + run("。")
    assert docx_to_markdown(word(text, change=with_note)) == (
        "酶是催化剂<sup>[1]</sup>。\n\n[1] 朱圣庚，第四版"
    )


def test_a_table_keeps_the_signs_and_formulas_of_its_cells():
    def cell(*lines: str) -> str:
        return "<w:tc>" + "".join(f"<w:p>{line}</w:p>" for line in lines) + "</w:tc>"

    rows = [
        cell(run("量")) + cell(run("值")),
        cell(run("a|b")) + cell(run("10") + run("-3", '<w:vertAlign w:val="superscript"/>'), FRACTION),
    ]
    table = "<w:tbl>" + "".join(f"<w:tr>{row}</w:tr>" for row in rows) + "</w:tbl>"
    assert docx_to_markdown(word(table)).split("\n")[2:] == [
        r"| a\|b | 10<sup>-3</sup><br>$v=\frac{V[S]}{K+\vert S\vert }$ |"
    ]


def test_a_list_goes_on_with_the_number_that_word_shows():
    draft = docx_to_markdown(
        word(
            styled("ListNumber", "先列提纲"), styled("ListNumber", "再补例子"),
            styled("ListBullet", "一个要点"), styled("ListBullet2", "下一级"),
            run("插一句。"), styled("ListNumber", "通读一遍"),
        )
    )
    assert draft == "1. 先列提纲\n2. 再补例子\n\n- 一个要点\n  - 下一级\n\n插一句。\n\n3. 通读一遍"


def test_every_numbered_list_of_a_draft_begins_with_its_own_number_in_word():
    draft = "## 题目\n\n1. 甲\n2. 乙\n   - 提示\n3. 丙\n\n## 答案\n\n1. 子\n2. 丑\n\n说明\n\n5. 寅"
    shown = extract_text_from_bytes("a.docx", markdown_to_docx(draft))
    assert shown.split("\n\n") == [
        "题目", "1. 甲", "2. 乙", "- 提示", "3. 丙", "答案", "1. 子", "2. 丑", "说明", "5. 寅",
    ]


def test_word_shows_raised_signs_and_marks_and_not_their_source():
    draft = (
        "Ca<sup>2+</sup> 与 **K<sub>m</sub> 的*变化***：2 * 3 * 4 = 24，unit_1_notes，~~旧~~<br>换行\n\n"
        "| **量** | 值 |\n| --- | --- |\n| V<sub>max</sub> | a\\|b |\n\n- [x] 做完\n- [ ] 没做"
    )
    document = docx.Document(BytesIO(markdown_to_docx(draft)))
    first, *others = document.paragraphs
    assert first.text == "Ca2+ 与 Km 的变化：2 * 3 * 4 = 24，unit_1_notes，旧\n换行"
    assert [run.text for run in first.runs if run.font.superscript] == ["2+"]
    assert [(run.text, run.bold, run.italic) for run in first.runs if run.bold] == [
        ("K", True, None), ("m", True, None), (" 的", True, None), ("变化", True, True),
    ]
    assert [run.text for run in first.runs if run.font.strike] == ["旧"]
    assert [[cell.text for cell in row.cells] for row in document.tables[0].rows] == [
        ["量", "值"], ["Vmax", "a|b"],
    ]
    assert document.tables[0].cell(1, 0).paragraphs[0].runs[1].font.subscript
    assert [paragraph.text for paragraph in others] == ["☑ 做完", "☐ 没做"]


def test_a_draft_comes_back_from_word_as_it_was():
    draft = (
        "# 笔记\n\n> 第一句\n>\n> 第二句\n\n当 [S] 很大时，**v** 接近 V<sub>max</sub>，见[讲义](https://example.com/a)。\n\n"
        "- [x] 做完\n- 要点\n  - 下一级\n\n1. 一\n2. 二\n\n```\ndef f(s):\n    return s\n\nprint(f(1))\n```\n\n"
        "| 类型 | K<sub>m</sub> |\n| --- | --- |\n| 竞争性 | 增大<br>10<sup>-3</sup> |\n\n写作 `K_m` 即可。"
    )
    assert docx_to_markdown(markdown_to_docx(draft)) == draft


def with_part(data: bytes, name: str, content: bytes) -> bytes:
    """The Word file with one part added or replaced."""
    out = BytesIO()
    with zipfile.ZipFile(BytesIO(data)) as old, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
        for info in old.infolist():
            if info.filename != name:
                new.writestr(info.filename, old.read(info))
        new.writestr(name, content)
    return out.getvalue()


@pytest.mark.parametrize(
    ("data", "limits", "sentence"),
    [
        (b"not a Word file", {}, "{{title}} is not a valid Word document. Please open it"),
        (b"PK\x03\x04 broken off", {}, "{{title}} is not a valid Word document. Please open it"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", {}, "Legacy .doc files are not supported yet."),
        (word(), {}, "{{title}} has no extractable text."),
        (with_part(word(), "word/document.xml", b"<w:"), {}, "{{title}} could not be read."),
        (word(run("text")), {"_MAX_MARKDOWN_CHARS": 3}, "{{title}} exceeds the Co-Writer character"),
        (word(run("text")), {"_DOCX_MAX_TEXT_BYTES": 9}, "{{title}} is too large to unpack here."),
        (word(run("text")), {"_DOCX_MAX_UNPACKED_BYTES": 9}, "{{title}} is too large to unpack here."),
    ],
    # Without names pytest writes the whole file into the name of the test, which it keeps in an
    # environment variable, and Windows allows 32,767 characters there.
    ids=["text", "broken-zip", "old-doc", "empty", "broken-xml", "long-draft", "large-part", "large-file"],
)
def test_a_refused_file_gets_a_sentence_that_the_page_translates(
    data, limits, sentence, monkeypatch
):
    for name, value in limits.items():
        monkeypatch.setattr(docx_converter, name, value)
    with pytest.raises(DocxConversionError) as refused:
        docx_to_markdown(data, "第 7 章.docx")
    said = str(refused.value).replace("第 7 章.docx", "{{title}}").replace("(3 ", "({{detail}} ")
    assert said.startswith(sentence)
    assert said in CHINESE


def test_a_large_picture_does_not_keep_the_text_out():
    data = with_part(word(run("Km 越小，亲和力越大")), "word/media/image1.bmp", bytes(21 << 20))
    assert docx_to_markdown(data) == "Km 越小，亲和力越大"


def test_the_card_of_a_draft_gets_its_lines():
    assert _build_preview("# 第七章\n\n- 要点\n") == "# 第七章\n- 要点"
    assert _build_preview("") == ""
