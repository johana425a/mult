"""The text of a web page as Markdown: no word is lost, doubled, or put in another place (ADR 0099)."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "upstream" / "DeepTutor"), str(ROOT)]

from deeptutor.reading.extract import split_markdown_by_headings  # noqa: E402
from deeptutor.services.web_source.html_extractor import extract_headings  # noqa: E402
from deeptutor.services.web_source.markdown import plain_heading  # noqa: E402
from deeptutor.services.web_source.page_text import page_markdown  # noqa: E402

LINE = "细胞膜的主要成分是磷脂和蛋白质，物质转运的方式有单纯扩散、易化扩散和主动转运。"
LONG = LINE * 8


def text(body: str, head: str = "<title>题</title>") -> str:
    """The body of a page as Markdown, without the title that stands above it."""
    title, markdown = page_markdown(f"<html><head>{head}</head><body>{body}</body></html>", "https://x.test/a/")
    return markdown.removeprefix(f"# {title}").strip()


@pytest.mark.parametrize(("page", "markdown"), [
    # Raised and lowered signs.
    ("<p>10<sup>-7</sup>，SO<sub>4</sub><sup>2-</sup>，x<sup>2</sup>+y<sup>2</sup>，<sup>14</sup>C</p>",
     "10⁻⁷，SO₄²⁻，x²+y²，¹⁴C"),
    ("<p>H<sub>2</sub>O，K<sub>m</sub>，Ca<sup>2+</sup>，1<sup>st</sup></p>", "H2O，Km，Ca2+，1st"),
    ("<p>e<sup>-x/RT</sup>，2<sup>2<sup>n</sup></sup>，已有报道<sup>1,2</sup></p>", "e^(-x/RT)，2^(2ⁿ)，已有报道[1,2]"),
    # Words around small elements.
    ('<p><i class="fa"></i><em>酶</em>是<button>复制</button>什么？<b> 生物 </b>催化剂</p>', "*酶*是什么？ **生物** 催化剂"),
    ("<p><strong><span>第一</span></strong><strong>第二</strong>节</p>", "**第一第二**节"),
    ("<p>细胞膜的主要\n    成分是磷脂\n和 proteins\nand lipids。</p>", "细胞膜的主要成分是磷脂和 proteins and lipids。"),
    ("<p>2*3*4=24</p><p># 不是标题</p><p>a &lt; b，&lt;br&gt;</p>", "2\\*3\\*4=24\n\n\\# 不是标题\n\na < b，\\<br>"),
    ("<p><ruby>漢<rt>かん</rt></ruby>字，由<u>　　　　</u>组成</p>", "漢(かん)字，由＿＿＿＿组成"),
    # Paragraphs, lists, quotations.
    (f"<div>　　第一段。{LINE}<br>　　第二段。{LINE}</div>", f"第一段。{LINE}\n\n第二段。{LINE}"),
    ("<ul><li>一<ol><li>甲</li><li>乙</li></ol></li><li><p>二</p><p>第二段</p></li></ul>",
     "- 一\n  1. 甲\n  2. 乙\n- 二\n\n  第二段"),
    ('<p>1. 哪项正确？</p><ol type="A"><li>磷脂</li><li>糖</li></ol>', "1. 哪项正确？\n\n- A. 磷脂\n- B. 糖"),
    ("<blockquote><p>第一段</p><p>第二段</p></blockquote>", "> 第一段\n>\n> 第二段"),
    # Programs.
    ('<pre class="x"><code class="language-python">def f():\n    return 1\n</code></pre>', "```python\ndef f():\n    return 1\n```"),
    ('<figure class="highlight"><table><tr><td class="gutter"><pre>1\n2</pre></td>'
     '<td class="code"><pre><span class="line">a = 1</span><br><span class="line">b = 2</span></pre></td></tr></table></figure>',
     "```\na = 1\nb = 2\n```"),
    # Tables.
    ("<table><tr><th>式</th><th>值</th></tr><tr><td>|x|</td><td>1<br>2</td></tr></table>",
     "| 式 | 值 |\n| --- | --- |\n| \\|x\\| | 1 2 |"),
    ('<table><tr><td colspan="2">被动</td><td>主动</td></tr><tr><td rowspan="2">a</td><td>b</td><td>c</td></tr>'
     "<tr><td>d</td><td>e</td></tr></table>",
     "| 被动 | 被动 | 主动 |\n| --- | --- | --- |\n| a | b | c |\n| a | d | e |"),
    # Formulas are written once.
    ('<p>设<span class="katex"><span class="katex-mathml"><math><semantics><mrow><mi>x</mi></mrow>'
     '<annotation encoding="application/x-tex">x^2</annotation></semantics></math></span>'
     '<span class="katex-html" aria-hidden="true">x2</span></span>。</p>', "设$x^2$。"),
    ('<p>设<span class="MathJax_Preview">x</span><span class="MathJax"><span>x2</span></span>'
     '<script type="math/tex">x^2</script>。</p>', "设$x^2$。"),
    ("<p><math><mfrac><mi>a</mi><mi>b</mi></mfrac></math></p>", "$\\frac{a}{b}$"),
    # Pictures and links.
    ('<p><img src="/loading.gif" data-original="/图(1).png" alt="细胞"></p>', "![细胞](https://x.test/图%281%29.png)"),
    ('<p>看<a href="b.pdf">讲义</a>和<a href="#top">上面</a></p>', "看[讲义](https://x.test/a/b.pdf)和上面"),
])
def test_what_a_page_says_stands_in_its_text(page, markdown):
    assert text(page) == markdown


@pytest.mark.parametrize("page", [
    f'<nav><a href="/">首页</a><a href="/b">导航</a></nav><div class="content"><p>{LONG}</p></div><footer>友情链接</footer>',
    f'<div class="header-menu"><ul><li><a href="/">首页</a></li></ul></div><article><p>{LONG}</p></article>',
    f'<main><p>{LONG}</p><aside class="related"><a href="/1">相关文章</a></aside></main>',
    f"<form><div><p>{LONG}</p></div></form>",
    f"<table><tr><td><a href='/'>首页</a></td><td><p>{LONG}</p></td></tr></table>",
    f"</html><p>{LONG}</p>",
])
def test_the_frame_of_a_website_does_not_hide_its_page(page):
    markdown = text(page)
    assert LONG in markdown
    if "<table>" not in page:
        assert not any(word in markdown for word in ("首页", "导航", "友情链接", "相关文章"))


def test_a_heading_is_named_by_its_words():
    page = (f'<h2>Vec&lt;T&gt; 与 a*b<a class="headerlink" href="#x">¶</a></h2><p>{LINE}</p>'
            f'<h2><a href="/km">K<sub>m</sub></a> 值</h2><p>{LINE}</p>')
    markdown = text(page)
    assert [heading["text"] for heading in extract_headings(markdown)] == ["Vec<T> 与 a*b", "Km 值"]
    units, outline = split_markdown_by_headings(markdown)
    assert [entry.title for entry in outline] == ["Vec<T> 与 a*b", "Km 值"]
    assert len(units) == 2


@pytest.mark.parametrize(("heading", "words"), [
    ("**加粗** 与 *斜体* 与 `code`", "加粗 与 斜体 与 code"),
    ("***又粗又斜*** ~~删去~~ _emphasis_", "又粗又斜 删去 emphasis"),
    ("snake_case_name 与 x_1", "snake_case_name 与 x_1"),
    (r"2\*3 \[注\] \# C\#", "2*3 [注] # C#"),
    ("[第一章](https://x.test/1) 细胞", "第一章 细胞"),
    ("5 * 3 与 注*", "5 * 3 与 注*"),
])
def test_a_heading_loses_its_signs_and_no_others(heading, words):
    assert plain_heading(heading) == words


def test_the_title_comes_from_where_the_page_names_it():
    named = '<title></title><meta property="og:title" content="公众号文章">'
    assert page_markdown(f"<html><head>{named}</head><body><p>{LINE}</p></body></html>")[0] == "公众号文章"


@pytest.mark.parametrize("page", [
    "", " ", "\x00\x01", "<", "<html>", "只有一句话", "<p>" * 3000 + LINE, "<div>" * 1500 + LINE + "</div>" * 1500,
    f'<?xml version="1.0" encoding="gbk"?><html><body><p>{LINE}</p></body></html>',
    f"<html><body><p>{LINE}</p></html><!-- --><table><tr><p>{LINE}", "<table>" * 50 + LINE, "<ul><li>" * 200 + LINE,
], ids=lambda page: page[:12].encode("unicode_escape").decode())
def test_a_broken_page_is_read_as_far_as_it_goes(page):
    _, markdown = page_markdown(page)
    assert (LINE in markdown) == (LINE in page)
