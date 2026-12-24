"""A web page as Markdown: every word of it once, in the order in which it is read (ADR 0099).

Pages come from everywhere: a blog, a lecture note laid out in nested tables, a page saved from
the browser, a notebook exported as HTML. The reading library, the websites of a knowledge base
and the look-ups of a quiz read all of them through this file.

Two decisions can lose words, and both are made with the whole page in view: which part of it is
the article, and what is only its surroundings. A part is the article when it holds most of the
page, and nothing that holds a good part of the page is a surrounding, whatever its name.
"""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
import re
from urllib.parse import urljoin, urlsplit

from lxml import etree
from lxml import html as lxml_html  # nosec B410 - HTML parser, not XML

from deeptutor.services.web_source.page_formulas import formula_of

_HEADINGS = {f"h{level}": level for level in range(1, 7)}
#: What no reader would call text of the page.
_UNREAD = frozenset(
    "applet audio canvas datalist embed head iframe mjx-math noscript object script select style"
    " svg template textarea video xml".split()
)
#: Each of these begins on a line of its own.
_BLOCKS = frozenset(
    "address article aside blockquote body caption center dd details dialog dir div dl dt fieldset"
    " figcaption figure footer form frameset header hgroup hr html legend li main menu nav ol p"
    " pre section summary table tbody td tfoot th thead tr ul".split()
) | set(_HEADINGS)

#: Whoever goes into one of these comes out without its form.
_KEPT_WHOLE = frozenset(
    {"a", "blockquote", "details", "dl", "ol", "p", "pre", "ul", *_HEADINGS}
)

#: Where an article stands, and how much of the page it has to hold to be one.
_ARTICLES = (
    (
        0.7,
        "//*[@itemprop='articleBody' or @role='main' or @id='main-content' or @id='js_content']"
        " | //article | //main | //div[contains(@class, 'sl-markdown')"
        " or contains(@class, 'theme-doc-markdown') or contains(@class, 'markdown-body')"
        " or contains(@class, 'md-content')]",
    ),
    (0.9, "//div[contains(@class, 'content')]"),
)

# Parts of a class or an id. They are compared as a whole: "toc" also stands in "protocol".
_AROUND = frozenset(
    "backtotop breadcrumb breadcrumbs editsection editthispage footer lastupdated leftsidebar menu"
    " mobileheader navbar navbox navigation pagination printfooter rightsidebar search share"
    " sharing sidebar siteheader skiptocontent skiplink social socialicons sronly tableofcontents"
    " themetoggle toc toolbar".split()
)
_AROUND_ROLES = frozenset({"banner", "complementary", "contentinfo", "navigation", "search"})
#: So many letters that are no links are words of the page, whatever their part of it is called.
_REAL_TEXT = 200
_A_SENTENCE = 20
#: A picture that leads nowhere belongs to the page as much as a paragraph.
_A_PICTURE = 200

_BLANKS = " \t\r\n\f\u00a0\u3000"
_NOT_SEEN = str.maketrans("\x0b\x85\u2028\u2029", "    ", "\u00ad\u200b\ufeff")
_CHINESE = "\u2e80-\u303f\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef“”‘’—…"
#: A line of the source that ends in the middle of a Chinese sentence says nothing.
_MID_SENTENCE = re.compile(f"(?<=[{_CHINESE}])[ \\t]*[\\r\\n]\\s*(?=[{_CHINESE}])")
_INDENTED = re.compile("[ \u00a0\u3000]*(?:[\u00a0\u3000] ?){2}")
_RULE = re.compile(r"[-=_]{3,}")

# These never stand in a page. They carry the form of a word until its paragraph is complete.
_BREAK, _RAISED, _LOWERED, _LEVEL, _STAR = "\ufdd0\ufdd1\ufdd2\ufdd3\ufdd4"
_ANY_FORM = "[\ufdd0-\ufddf]"
_MARKS = {
    "**": ("\ufdd5", "\ufdd6"),
    "*": ("\ufdd7", "\ufdd8"),
    "~~": ("\ufdd9", "\ufdda"),
}
_EMPHASIS = {"b": "**", "strong": "**", "em": "*", "i": "*", "del": "~~", "s": "~~", "strike": "~~"}

_SMALL = str.maketrans("0123456789+-−–()nixy", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁻⁽⁾ⁿⁱˣʸ")
_LOW = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
_LEVELS = re.compile(f"([{_RAISED}{_LOWERED}])([^{_RAISED}{_LOWERED}{_LEVEL}]*){_LEVEL}")
_LEVEL_GOES_ON = re.compile(f"([{_RAISED}{_LOWERED}])([^{_RAISED}{_LOWERED}{_LEVEL}]*){_LEVEL}\\1")
_CHARGE = re.compile(r"\d?[-−–+]")
_NOTES = re.compile(r"\d{1,3}(?:\s*[,，;、–-]\s*\d{1,3})+")
_TERM = r"[\wΑ-Ωα-ω.()⁰¹²³⁴-⁹⁺⁻ⁿⁱˣʸ]+"
_CALCULATED = re.compile(rf"[-−–]?{_TERM}(?:\s*[-−–+/·×]\s*{_TERM})*", re.ASCII)
# Markdown would take these for a tag, for a sign and for emphasis, but not inside a formula.
_WITH_A_MEANING = re.compile(
    r"(\$\$.+?\$\$|\$[^$]+\$|\\\((?:(?!\\\().)+?\\\)|\\\[(?:(?!\\\[).)+?\\\])"
    r"|<(?=[A-Za-z/!?])|&(?=#?\w{2,30};)|\*",
    re.DOTALL,
)

_LATER_ADDRESSES = (
    "data-src data-original data-actualsrc data-lazy-src data-lazyload data-original-src data-echo"
    " real_src zoomfile file _src".split()
)
_NO_PICTURE = re.compile(
    r"/(?:1x1|blank|loading|none|pixel|placeholder|spacer|spinner|transparent)\.\w+$", re.I
)

_LINES = frozenset("cm-line code-line ec-line line token-line view-line".split())
_LINE_NUMBERS = frozenset(
    "gutter hljs-ln-numbers line-number line-numbers-rows lineno linenos linenumber ln lnt"
    " pre-numbering rouge-gutter".split()
)


def page_markdown(raw_html: str, base_url: str = "") -> tuple[str, str]:
    """The title of a page and its text. The text is empty when the page came without one."""
    try:
        tree = parse_page(raw_html)
    except (etree.LxmlError, ValueError):
        return "", ""
    page = _Page(tree, base_url)
    title, article = page.title(), page.article()
    menus = page.menus_above(article)
    page.around.update(menus)
    text = _Writer(page).write(article)
    if title and text and not text.startswith("#"):
        text = f"# {title}\n\n{text}"
    page.around.difference_update(menus)
    written = [_Writer(page).write(menu) for menu in menus]
    return title, "\n\n".join(filter(None, [text, *(["---", *written] if menus else [])]))


def parse_page(raw_html: str):
    """The document of a page, however old or broken its markup is."""
    # Old pages leave hundreds of fonts open, each one inside the one before, and below a depth
    # of 2048 the parser keeps nothing. What follows the end of a page still belongs to it.
    text = re.sub(r"</?(?:font|o:p)\b[^<>]*>|</(?:body|html)\s*>", "", raw_html, flags=re.I)
    # lxml refuses a text that names its encoding.
    text = re.sub(r"^[\ufeff\s]*<\?xml[^<>]*\?>", "", text)
    return lxml_html.document_fromstring(text, parser=lxml_html.HTMLParser(huge_tree=True))


def _length(text: str | None) -> int:
    return len("".join(text.split())) if text else 0


def _classes(el) -> set[str]:
    return set((el.get("class") or "").lower().split())


@lru_cache(maxsize=4096)
def _names_a_surrounding(names: str) -> bool:
    parts = set(re.findall(r"[a-z0-9]+", names))
    # "docs-sidebar" by its part, "back-to-top" as one word.
    parts.update(re.sub(r"[^a-z0-9]", "", name) for name in names.split())
    return bool(parts & _AROUND)


class _Page:
    """What has to be known of a whole page before a part of it is written down."""

    def __init__(self, tree, base_url: str) -> None:
        self.tree = tree
        # The list keeps lxml's elements alive, so that they can be the keys of a dict.
        self.elements = list(tree.iter(etree.Element))
        self.body = next(tree.iter("body"), tree)
        self.base_url = urljoin(base_url, tree.xpath("string(//base/@href)").strip())
        self.holds_block: set = set()
        for el in reversed(self.elements):
            if (el.tag in _BLOCKS or el in self.holds_block) and el.getparent() is not None:
                self.holds_block.add(el.getparent())
        self.around: set = set()
        self._measure()
        self.has_prose = self.prose[self.body] >= _REAL_TEXT
        self.around = self._surroundings()
        self._measure()

    def _measure(self) -> None:
        """Count what every part holds: letters, links and those letters that are sentences."""
        self.words, self.linked, self.links, self.prose, inline = (
            dict.fromkeys(self.elements, 0) for _ in range(5)
        )
        self.sentences: set = set()
        for el in reversed(self.elements):
            if el.tag == "img":
                self.words[el] = _A_PICTURE
            elif el.tag not in _UNREAD and el not in self.around:
                letters = _length(el.text)
                self.words[el] += letters
                inline[el] += letters
                if el.tag == "a":
                    self.linked[el], self.links[el], inline[el] = self.words[el], 1, 0
                elif el.tag in _BLOCKS:
                    # What a menu says beside its links is short.
                    if inline[el] >= _A_SENTENCE:
                        self.prose[el] += inline[el]
                        self.sentences.add(el)
                    inline[el] = 0
            else:
                for count in (self.words, self.linked, self.links, self.prose, inline):
                    count[el] = 0
            parent = el.getparent()
            if parent is not None:
                letters = _length(el.tail)
                self.words[parent] += self.words[el] + letters
                inline[parent] += inline[el] + letters
                for count in (self.linked, self.links, self.prose):
                    count[parent] += count[el]

    def weight(self, el) -> int:
        """How much of the text of the page stands in a part of it."""
        return self.prose[el] if self.has_prose else self.words[el]

    def title(self) -> str:
        """Without the name of the site, as in "Cells | Biology"."""
        tree = self.tree
        said = tree.xpath("string(//title[not(ancestor::svg)])")
        title = re.sub(r"\s*[|\uff5c]\s*[^|\uff5c]+$", "", " ".join(said.split()))
        said = title or tree.xpath("string(//meta[@property='og:title']/@content)")
        return " ".join((said or tree.xpath("string(//h1)")).translate(_NOT_SEEN).split())

    def article(self):
        """The part of the page that is its text."""
        whole = self.weight(self.body)
        if not whole:
            return self.body
        articles = [el for el in self.tree.iter("article") if self.weight(el) * 10 >= whole]
        fitting = []
        for share, path in _ARTICLES:
            for part in self.tree.xpath(path):
                if self.weight(part) < share * whole:
                    continue
                near = {part, *part.iterancestors()}
                # One of several answers to a question is not the page.
                if all(one in near or part in one.iterancestors() for one in articles):
                    fitting.append(part)
        if fitting:
            return min(fitting, key=self.words.__getitem__)
        return self._below_the_menus(whole)

    def _below_the_menus(self, whole: int):
        """Where the text stands on a page that does not name its article.

        Only what holds no sentence of its own is left behind: menus, dates, "All rights reserved".
        """
        part, a_sentence = self.body, min(_REAL_TEXT, whole // 10)
        while True:
            children = list(part.iterchildren(etree.Element))
            largest = max(children, key=self.weight, default=None)
            if largest is None or self.weight(largest) * 10 < whole * 9:
                return part
            left = [self.words[child] - self.linked[child] for child in children]
            between = self.words[part] - self.linked[part] - sum(left)
            left[children.index(largest)] = between
            if max(left) >= a_sentence or largest.tag in _KEPT_WHOLE:
                return part
            if largest.tag == "table" and not self.is_layout(largest, self.rows(largest)):
                return part
            part = largest

    def menus_above(self, article) -> list:
        """Lists of links before the first sentence. They are read after the text, not before."""
        menus: list = []
        for el in article.iterdescendants(etree.Element) if self.has_prose else ():
            if el in self.sentences:
                break
            if menus and menus[-1] in el.iterancestors():
                continue
            if el.tag in _BLOCKS and self.links[el] > 3 and not self.prose[el]:
                menus.append(el)
        return menus

    def _surroundings(self) -> set:
        whole = self.weight(self.body)
        around, inside = set(), set()
        for el in self.elements:
            if (
                el.tag in {"article", "main"}
                or el.get("role") == "main"
                or el.getparent() in inside
            ):
                inside.add(el)
            if self.weight(el) * 5 < whole * 2 and self._is_around(el, el in inside):
                around.add(el)
        return around

    def _is_around(self, el, inside: bool) -> bool:
        tag, words, weight = el.tag, self.words[el], self.weight(el)
        if tag in {"html", "body"}:
            return False
        if tag == "nav":
            return True
        if tag == "header":
            return not inside
        if tag == "footer":
            quotes = el.getparent() is not None and el.getparent().tag in {"blockquote", "figure"}
            return not quotes and (not inside or weight < _REAL_TEXT)
        if tag == "form":
            questions = len(el.xpath(".//input[@type='radio']")) > 1
            return words < _REAL_TEXT and not questions
        if tag == "button":
            return not self._is_question(el, words)
        if tag == "dialog":
            return el.get("open") is None
        if tag == "aside" and (not inside or self.linked[el] * 2 > words):
            return True
        if (el.get("aria-hidden") or "").lower() == "true" and words <= 20:
            return True
        return words - self.linked[el] < _REAL_TEXT and self._is_labelled(el)

    @staticmethod
    def _is_question(button, words: int) -> bool:
        """A button that opens an answer carries the question."""
        parent = button.getparent()
        if parent is not None and (parent.tag in _HEADINGS or parent.tag in {"dt", "summary"}):
            return True
        named = re.search(r"accordion|collaps|faq|question", button.get("class") or "", re.I)
        return bool(named) and words > 5

    @staticmethod
    def _is_labelled(el) -> bool:
        if (el.get("role") or "").strip().lower() in _AROUND_ROLES:
            return True
        names = (el.get("class") or "").lower()
        # A heading and its section are named after their words: "Search", "Menu".
        if el.tag not in _HEADINGS and el.tag != "section" and "section" not in names.split():
            names += " " + (el.get("id") or "").lower()
        return _names_a_surrounding(names)

    def address(self, value: str | None) -> str:
        """An address that works outside of its page, or nothing."""
        value = urljoin(self.base_url, re.sub(r"[\t\r\n]", "", (value or "").strip()))
        parts = urlsplit(value)
        if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
            return ""
        for sign in " ()<>\"'":
            value = value.replace(sign, f"%{ord(sign):02X}")
        return value

    def picture(self, img) -> str:
        """The address of a picture; many pages name it only for their script."""
        named = [img.get(name) for name in _LATER_ADDRESSES] + [img.get("src")]
        choices = (img.get("srcset") or img.get("data-srcset") or "").split(",")
        named += [choices[-1].strip().split(" ")[0]]
        for value in named:
            if value and re.search(r"[./]", value) and not value.lstrip().startswith("{"):
                address = self.address(value)
                if address and not _NO_PICTURE.search(urlsplit(address).path):
                    return address
        return ""

    def rows(self, table) -> list[list]:
        """The cells of a table, row by row, without those of the tables inside it."""
        rows = []
        for row in table.iter("tr"):
            if next(row.iterancestors("table")) is table:
                rows.append([cell for cell in row if cell.tag in {"td", "th"}])
        return [row for row in rows if row]

    def is_layout(self, table, rows: list[list]) -> bool:
        """Whether a table only arranges the page, as in many older ones."""
        return (
            (table.get("role") or "").lower() in {"none", "presentation"}
            or len(rows) < 2
            or max(map(len, rows)) < 2
            or any(self.words[cell] > 1500 for row in rows for cell in row)
            or next(table.iterdescendants("table", "pre", *_HEADINGS), None) is not None
        )


class _Place:
    """An open list item or quotation: what stands before its first line and before the others."""

    def __init__(self, first: str, rest: str, *, item: bool = False) -> None:
        self.first, self.rest, self.item, self.used = first, rest, item, False


class _Writer:
    """Writes one part of a page. It never calls itself for what lies inside, however deep."""

    def __init__(self, page: _Page, *, one_line: bool = False) -> None:
        self.page = page
        self.one_line = one_line  # a cell of a table
        self.said: list[str] = []
        self.line: list[str] = []  # the words of the open paragraph
        self.places: list[_Place] = []
        self.lists: list[list] = []  # the letters that an open list counts with, and its number
        self.links: list[tuple[int, str]] = []
        self.blanks: list[int] = []
        self.marks: Counter[str] = Counter()
        self.heading = 0
        self.card = ""  # the address of a link around whole paragraphs
        self.after_item = False

    def write(self, root) -> str:
        walk = etree.iterwalk(root, events=("start", "end", "comment", "pi"))
        whole = None
        for event, el in walk:
            if event == "start":
                if self._is_written_whole(el):
                    whole = el
                    walk.skip_subtree()
                else:
                    self._open(el)
                    self._say(el.text)
                continue
            if event == "end" and el is not whole:
                self._close(el)
            if el is not root:
                self._say(el.tail)
        self._end_paragraph()
        return "".join(self.said)

    def _say(self, words: str | None) -> None:
        if words:
            self.line.append(_WITH_A_MEANING.sub(_plain_sign, words.translate(_NOT_SEEN)))

    def _is_written_whole(self, el) -> bool:
        tag, page = el.tag, self.page
        if el in page.around:
            return True
        formula = formula_of(el)
        if formula:
            self._formula(*formula)
        elif tag == "img":
            self._picture(el)
        elif tag in {"pre", "td"} and _classes(el) & _LINE_NUMBERS:
            return not "".join(el.itertext()).strip(" \t\r\n0123456789")
        elif tag == "pre" or tag == "code":
            self._code(el, tag == "pre" or next(el.iterdescendants("br"), None) is not None)
        elif tag == "table":
            rows = page.rows(el)
            if page.is_layout(el, rows):
                return False
            self._table(el, rows)
        else:
            return tag in _UNREAD
        return True

    def _open(self, el) -> None:
        tag = el.tag
        if tag in _BLOCKS:
            self._end_paragraph()
        if tag in _HEADINGS:
            self.heading = _HEADINGS[tag]
        elif tag in _EMPHASIS or tag == "dt":
            self._mark(el, 1)
        elif tag in {"sup", "sub"}:
            self.line.append(_RAISED if tag == "sup" else _LOWERED)
        elif tag == "a":
            href = (el.get("href") or "").strip()
            address = "" if href[:1] in {"", "#"} else self.page.address(href)
            if el in self.page.holds_block:
                self.card = address
            else:
                self.links.append((len(self.line), address))
        elif tag == "br" or tag == "input" and el.get("type") in {"checkbox", "radio"}:
            self.line.append(_BREAK)
        elif tag in {"u", "ins"} and el not in self.page.holds_block:
            self.blanks.append(len(self.line))
        elif tag in {"ol", "ul", "menu", "dir"}:
            start = (el.get("start") or "").strip()
            kind = (el.get("type") or "1") if tag == "ol" else ""
            self.lists.append([kind, int(start) if re.fullmatch(r"\d{1,8}", start) else 1])
        elif tag == "li":
            self.places.append(self._item(el))
        elif tag == "blockquote":
            self.places.append(_Place("> ", "> "))
        elif tag == "q":
            self.line.append("“")
        elif tag == "rt" and el.getparent().find("rp") is None:
            self.line.append("(")

    def _close(self, el) -> None:
        tag = el.tag
        if tag in _BLOCKS:
            self._end_paragraph()
        if tag in _HEADINGS:
            self.heading = 0
        elif tag in _EMPHASIS or tag == "dt":
            self._mark(el, -1)
        elif tag in {"sup", "sub"}:
            self.line.append(_LEVEL)
        elif tag == "a":
            if el in self.page.holds_block:
                self.card = ""
            elif self.links:
                self._link(*self.links.pop())
        elif tag in {"u", "ins"} and el not in self.page.holds_block:
            begin = self.blanks.pop()
            if re.fullmatch("[ \u00a0\u3000]{2,}", "".join(self.line[begin:])):
                self.line[begin:] = ["＿＿＿＿"]  # to be filled in
        elif tag in {"ol", "ul", "menu", "dir"} and self.lists:
            self.lists.pop()
        elif tag in {"li", "blockquote"} and self.places:
            self.places.pop()
        elif tag == "hr":
            self._put("---")
        elif tag == "q":
            self.line.append("”")
        elif tag == "rt" and el.getparent().find("rp") is None:
            self.line.append(")")

    def _mark(self, el, step: int) -> None:
        """Bold and the like, for words; not for whole parts of a page."""
        sign = _EMPHASIS.get(el.tag, "**")
        if el in self.page.holds_block or self.heading:
            return
        self.marks[sign] += step
        if self.marks[sign] == (step + 1) // 2:
            self.line.append(_MARKS[sign][0 if step > 0 else 1])

    def _item(self, li) -> _Place:
        kind, number = self.lists[-1] if self.lists else ("", 1)
        given = (li.get("value") or "").strip()
        if kind and re.fullmatch(r"\d{1,8}", given):
            number = int(given)
        if self.lists:
            self.lists[-1][1] = number + 1
        mark = "• " if self.one_line else "- "
        if kind in {"a", "A"} and number <= 26:
            # The letters of an answer: Markdown counts only with numbers.
            return _Place(f"{mark}{chr(ord(kind) + number - 1)}. ", "  ", item=True)
        mark = f"{number}. " if kind else mark
        return _Place(mark, " " * len(mark), item=True)

    def _link(self, begin: int, address: str) -> None:
        words = "".join(self.line[begin:])
        shown = words.replace(_BREAK, " ").strip(_BLANKS)
        if not address and shown in {"¶", "#", "§", "🔗"}:
            # A sign beside a heading that leads to the heading itself.
            words = ""
        elif shown and address and "![" not in shown and shown != address and not self.heading:
            before, after = words[:1], words[-1:]
            words = f"[{shown}]({address})"
            words = (" " if before in _BLANKS else "") + words + (" " if after in _BLANKS else "")
        self.line[begin:] = [words]

    def _picture(self, img) -> None:
        alt = re.sub(r"[\[\]\s]+", " ", img.get("alt") or "").strip()
        if _classes(img) & {"emoji", "emojione", "wp-smiley"} and len(alt) < 5:
            self.line.append(alt)
            return
        size = [img.get(side) or "" for side in ("width", "height")]
        if self.heading or any(re.fullmatch(r"[0-3](?:px)?", side.strip()) for side in size):
            return
        address = self.page.picture(img)
        if address:
            self.line.append(f"![{alt}]({address})")
        elif alt:
            # The picture itself lies inside the page or on another computer.
            self.line.append(f"[{alt}]")

    def _formula(self, tex: str, alone: bool) -> None:
        if not tex:
            return
        if alone and not (self.one_line or self.heading or self.links):
            self._end_paragraph()
            self._put(f"$$\n{tex}\n$$")
        else:
            self.line.append(f"${tex}$")

    def _code(self, el, alone: bool) -> None:
        program = _program(el)
        if alone and not (self.one_line or self.heading or self.links):
            self._end_paragraph()
            if program.strip():
                fence = max(["``", *re.findall(r"`{3,}", program)], key=len) + "`"
                self._put(f"{fence}{_language(el)}\n{program}\n{fence}")
        elif words := " ".join(program.split()):
            self.line.append(f"`` {words} ``" if "`" in words else f"`{words}`")

    def _table(self, table, rows: list[list]) -> None:
        self._end_paragraph()
        caption = table.find("caption")
        if caption is not None:
            self._put(_Writer(self.page, one_line=True).write(caption) or "---")
        said = {}
        for cell in (cell for row in rows for cell in row):
            said[cell] = _Writer(self.page, one_line=True).write(cell).replace("|", "\\|")
        lines, grid = [], _grid(rows)
        for cells in grid:
            # A cell across the whole table is said once, any other merged one in every place.
            across = len(cells) > 1 and len(set(cells)) == 1
            words = [said.get(cell, "") for cell in cells]
            if any(words):
                words[1:] = [""] * (len(words) - 1) if across else words[1:]
                lines.append(f"| {' | '.join(words)} |")
        if lines:
            lines.insert(1, f"|{' --- |' * len(grid[0])}")
            self._put("\n".join(lines))

    def _end_paragraph(self) -> None:
        said = "".join(self.line)
        self.line = [_MARKS[sign][0] for sign, depth in self.marks.items() if depth > 0]
        if not said.strip(_BLANKS):
            return
        said = re.sub(r"[ \t\r\n\f]+", " ", _MID_SENTENCE.sub("", said))
        paragraphs: list[list[str]] = [[]]
        for line in _emphasised(_levelled(said).split(_BREAK)):
            shown = re.sub(" {2,}", " ", line.strip(_BLANKS))
            if not shown or _INDENTED.match(line) or _RULE.fullmatch(shown):
                paragraphs.append([])
            if _RULE.fullmatch(shown):
                paragraphs[-1:] = [["---"], []]
            elif shown:
                paragraphs[-1].append(shown)
        for lines in filter(None, paragraphs):
            self._paragraph(lines)

    def _paragraph(self, lines: list[str]) -> None:
        if self.heading or self.one_line:
            text = " ".join(lines)
        else:
            # Two blanks at the end of a line are a new line in Markdown.
            text = "  \n".join(re.sub(r"^(?=#{1,6}(?:\s|$)|>)", r"\\", line) for line in lines)
        text = text.replace(_STAR, r"\*" if text.count(_STAR) > 1 else "*")
        if self.heading and not self.one_line:
            text = re.sub(r"\s*Section titled.*$", "", text)
            text = f"{'#' * self.heading} {text}" if text else ""
        elif self.card and "](" not in text and "\n" not in text:
            text, self.card = f"[{text}]({self.card})", ""
        if text:
            self._put(text)

    def _put(self, text: str) -> None:
        """Add a finished paragraph, behind the marks of the list or quotation it stands in."""
        places = self.places
        begin = "".join(place.rest if place.used else place.first for place in places)
        if self.one_line:
            self.said += [" " if self.said else "", begin.replace("> ", ""), text]
        else:
            rest = "".join(place.rest for place in places)
            first, *others = text.split("\n")
            new_item = bool(places) and places[-1].item and not places[-1].used
            open_places = "".join(place.rest for place in places if place.used).rstrip()
            gap = "\n" if new_item and self.after_item else f"\n{open_places}\n"
            self.said += [gap if self.said else "", begin, first]
            self.said += ["\n" + (rest + line if line else rest.rstrip()) for line in others]
        self.after_item = any(place.item for place in places)
        for place in places:
            place.used = True


def _plain_sign(match: re.Match[str]) -> str:
    return match[0] if match[1] else _STAR if match[0] == "*" else "\\" + match[0]


def _emphasised(lines: list[str]) -> list[str]:
    """Write bold and the like for every line by itself, close to its words."""
    for sign, (on, off) in _MARKS.items():
        is_open = False
        for at, line in enumerate(lines):
            line = on + line if is_open else line
            is_open = line.rfind(on) > line.rfind(off)
            line += off if is_open else ""
            # Two such runs side by side are one, and an empty one says nothing.
            line = re.sub(f"{off}([{_BLANKS}]*){on}", r"\1", line)
            line = re.sub(f"{on}([{_BLANKS}]*){off}", r"\1", line)
            lines[at] = re.sub(
                f"{on}([{_BLANKS}]*)(.*?)([{_BLANKS}]*){off}", rf"\1{sign}\2{sign}\3", line
            )
    return lines


def _levelled(text: str) -> str:
    """Raised and lowered signs, so that "10⁻⁷" is not "10-7" and "SO₄²⁻" not "SO42-".

    What everybody types on one line stays that way: H2O, Km, Na+ and Ca2+.
    """
    for _ in range(5):
        if _LEVEL not in text:
            break
        while (joined := _LEVEL_GOES_ON.sub(r"\1\2", text)) != text:
            text = joined
        text = _LEVELS.sub(_shown_level, text)
    return re.sub(f"[{_RAISED}{_LOWERED}{_LEVEL}]", "", text)


def _shown_level(match: re.Match[str]) -> str:
    said, value = match[2], match[2].strip()
    before = re.sub(_ANY_FORM, "", match.string[max(0, match.start() - 6) : match.start()])[-1:]
    after = re.sub(_ANY_FORM, "", match.string[match.end() : match.end() + 6])[:1]
    if match[1] == _LOWERED:
        if value.isdecimal() and (before.isdecimal() or after.isdecimal()):
            return value.translate(_LOW)
        return f"_({value})" if re.search(r"\w[-−+]\w", value) else said
    if _NOTES.fullmatch(value) and not before.isdecimal():
        return f"[{value}]"
    if _CHARGE.fullmatch(value) and not before.isdecimal():
        return said
    if re.fullmatch(r"[-−–+]?\d{1,4}[-−–+]?|[-−–]?[nixy]|[-−–+]", value):
        return value.translate(_SMALL)
    if re.fullmatch(r"[\w)\]]", before, re.ASCII) and _CALCULATED.fullmatch(value):
        is_power = r"[\w)] ?[-−–+/·×] ?[\w(]|^[-−–]|\d\.\d"
        if before.isdecimal() and not value.isalpha() or re.search(is_power, value):
            return f"^{value}" if re.fullmatch(r"\([^()]*\)", value) else f"^({value})"
    return said


def _grid(rows: list[list]) -> list[list]:
    """The cells of a table by row and column; a merged cell stands in all of its places."""
    grid, held = [], {}  # a cell that reaches down, by its column, and for how many rows more
    for row in rows:
        cells, line = iter(row), []
        while len(line) < 200:
            column = len(line)
            if column in held:
                cell, left = held.pop(column)
                if left > 1:
                    held[column] = (cell, left - 1)
                line.append(cell)
                continue
            cell = next(cells, None)
            if cell is None:
                if not any(other > column for other in held):
                    break
                line.append(None)
                continue
            wide, high = _span(cell, "colspan", 50), _span(cell, "rowspan", 1000)
            for place in range(column, column + wide):
                line.append(cell)
                if high > 1:
                    held[place] = (cell, high - 1)
        grid.append(line)
    columns = max(map(len, grid), default=0)
    return [line + [None] * (columns - len(line)) for line in grid]


def _span(cell, name: str, most: int) -> int:
    value = (cell.get(name) or "").strip()
    return min(max(int(value), 1), most) if re.fullmatch(r"\d{1,6}", value) else 1


def _program(pre) -> str:
    """The lines of a program. Many pages put each into an element and no line end between them."""
    said, since_line, depth, skipped = [], "", 0, None
    walk = etree.iterwalk(pre, events=("start", "end", "comment", "pi"))
    for event, el in walk:
        if event in {"start", "end"} and el is not skipped:
            is_line = el.tag in {"div", "li", "p", "tr"} or bool(_classes(el) & _LINES)
            is_line = is_line and el is not pre
            if event == "start":
                if el.tag in _UNREAD or el.tag == "button" or _classes(el) & _LINE_NUMBERS:
                    skipped = el
                    walk.skip_subtree()
                    continue
                if is_line and not depth and said and "\n" not in since_line:
                    said.append("\n")
                if is_line:
                    since_line = "" if not depth else since_line
                    depth += 1
                piece = "\n" if el.tag == "br" else el.text or ""
                said.append(piece)
                since_line += piece
                continue
            depth -= is_line
        if el is not pre and el.tail:
            said.append(el.tail)
            since_line += el.tail
    program = "".join(said).replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    return program.translate(_NOT_SEEN).strip("\n")


def _language(pre) -> str:
    for el in (pre, *pre.iterchildren(etree.Element), *pre.iterancestors("div", "figure")):
        named = el.get("data-language") or el.get("data-lang") or ""
        found = re.search(r"(?:^|\s)(?:language|lang|highlight-source)-([\w+#-]+)", _class(el))
        named = named or (found[1] if found else "")
        if re.fullmatch(r"[\w+#-]{1,20}", named):
            return "" if named in {"none", "plain", "plaintext", "text"} else named
    return ""


def _class(el) -> str:
    return el.get("class") or ""


__all__ = ["page_markdown", "parse_page"]
