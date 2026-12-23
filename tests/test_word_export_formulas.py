"""A Co-Writer draft exported to Word shows its formulas, not their source."""

from io import BytesIO

import docx

from deeptutor.co_writer.docx_converter import markdown_to_docx


def _paragraphs(markdown: str) -> list[str]:
    document = docx.Document(BytesIO(markdown_to_docx(markdown)))
    return [paragraph.text for paragraph in document.paragraphs]


def test_formulas_are_written_as_characters_and_start_no_italics():
    markdown = (
        "竞争性抑制不改变 $V_{\\max}$，但使 $K_m$ 增大到 $K_m(1+[I]/K_i)$。\n\n"
        "- 反应：$\\ce{E + I <=> EI}$\n\n"
        "价格是 $5 和 $10。"
    )
    document = docx.Document(BytesIO(markdown_to_docx(markdown)))
    assert [paragraph.text for paragraph in document.paragraphs] == [
        "竞争性抑制不改变 Vmax，但使 Km 增大到 Km(1+[I]/Ki)。",
        "反应：E + I ⇌ EI",
        "价格是 $5 和 $10。",
    ]
    assert not any(run.italic for paragraph in document.paragraphs for run in paragraph.runs)


def test_a_formula_of_several_rows_becomes_one_paragraph_for_each():
    markdown = (
        "推导：\n\n$$\n\\begin{aligned}\n"
        "v &= \\frac{V_{\\max}[S]}{K_m+[S]} \\\\\n"
        "\\frac{1}{v} &= \\frac{K_m}{V_{\\max}[S]} + \\frac{1}{V_{\\max}}\n"
        "\\end{aligned}\n$$\n\n完。"
    )
    assert _paragraphs(markdown) == [
        "推导：",
        "v = Vmax[S]/(Km+[S])",
        "1/v = Km/(Vmax[S]) + 1/Vmax",
        "完。",
    ]


def test_rows_keep_what_stands_at_their_beginning():
    markdown = (
        "$$\n\\begin{aligned}\n{K}_{m} &= 5 \\\\[2pt]\n[S] &= 10\n\\end{aligned}\n$$\n\n"
        "$$\\begin{array}{ll} x & y \\\\ z & w \\end{array}$$"
    )
    assert _paragraphs(markdown) == ["Km = 5", "[S] = 10", "x y", "z w"]


def test_the_straight_line_of_a_plot_reads_as_it_is_meant():
    markdown = (
        "$$\n\\frac{1}{v}=\\frac{K_m}{V_{\\max}}\\frac{1}{[S]}+\\frac{1}{V_{\\max}}"
        "\\approx0.30\\frac{1}{[S]}+0.010\n$$\n\n"
        "$$\\boxed{K_m=30\\ \\mathrm{\\mu mol\\,L^{-1}}}$$\n\n"
        "$\\text{葡萄糖} \\xrightarrow{\\text{己糖激酶}} \\text{G6P}$"
    )
    assert _paragraphs(markdown) == [
        "1/v=Km/Vmax·1/[S]+1/Vmax≈0.30·1/[S]+0.010",
        "Km=30 μmol L⁻¹",
        "葡萄糖 —己糖激酶→ G6P",
    ]


def test_a_formula_keeps_its_cell_and_its_bars_and_code_is_left_alone():
    markdown = (
        "| 量 | 值 |\n| --- | --- |\n| $K_m$ | $|x|$ 与 $10^{-3}$ |\n\n"
        "写作 `$K_m$` 即可。\n\n```\n价格 $a_1$ 和 $b_1$\n```"
    )
    document = docx.Document(BytesIO(markdown_to_docx(markdown)))
    assert [cell.text for cell in document.tables[0].rows[1].cells] == ["Km", "|x| 与 10⁻³"]
    assert [paragraph.text for paragraph in document.paragraphs if paragraph.text] == [
        "写作 $K_m$ 即可。",
        "价格 $a_1$ 和 $b_1$",
    ]
