"""Markdown <-> DOCX conversion for Co-Writer interchange.

``python-docx`` is imported lazily so importing the API surface does not pull
the OOXML stack into memory; see
``tests/runtime/test_api_import_memory_boundary.py``.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Iterator
from io import BytesIO
import logging
import re
from typing import Any, NamedTuple
import zipfile

from deeptutor.utils.plain_math import plain_math, written_formula

logger = logging.getLogger(__name__)

_OOXML_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0"
_DOCX_MAX_MEMBERS = 4096
_DOCX_MAX_MEMBER_BYTES = 20 * 1024 * 1024
_DOCX_MAX_TOTAL_UNCOMPRESSED = 200 * 1024 * 1024
_DOCX_MAX_COMPRESSION_RATIO = 200.0
_MAX_MARKDOWN_CHARS = 600_000

_HYPERLINK_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
_CODE_FONTS = {"consolas", "courier new", "courier", "menlo", "monaco", "cascadia mono"}
_CODE_FONT = "Consolas"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

_QUOTE_STYLES = {"quote", "intense quote", "blockquote"}
#: Lines of a table of contents.
_CONTENTS_RE = re.compile(r"toc (?:\d|heading)")
#: An item that belongs to the one before it, and one that begins a list. A number
#: other than 1 right below a paragraph would be read as a part of it.
_LIST_KINDS = ("item", "first item")
_LIST_DEPTH_RE = re.compile(r"list (?:bullet|number) ([2-5])$")
#: The numbers that Markdown has too. "（1）", "A." and "一、" stay in the text.
_MARKER_RE = re.compile(r"- |\d{1,9}[.)] ")
_CJK_RE = re.compile("[\u3400-\u9fff]")
#: What Markdown takes for a mark in ordinary text.
_MARKS_RE = re.compile(r"[\\`*]|~~|(?<![^\W_])_|_(?![^\W_])|\](?=[(:\[])")

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_UL_RE = re.compile(r"^([-*+])\s+(.*)$")
_MD_OL_RE = re.compile(r"^(\d{1,9})[.)]\s+(.*)$")
_MD_QUOTE_RE = re.compile(r"^>\s?(.*)$")
_MD_HR_RE = re.compile(r"^(-{3,}|\*{3,}|_{3,})$")
_MD_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
_MD_FENCE_RE = re.compile(r"^```")
#: A code block up to its closing fence, or code within a line.
_MD_CODE_RE = re.compile(
    r"(^[ \t]*```.*?(?:^[ \t]*```[ \t]*$|\Z)|`[^`\n]+`)", re.DOTALL | re.MULTILINE
)
#: What only arranges the rows of a formula.
_TEX_LAYOUT_RE = re.compile(r"\\(?:begin|end)\s*\{[^{}]*\}(?:\{[^{}]*\})?|(?<!\\)&")
_TEX_ROW_RE = re.compile(r"\\\\(?:\[[^\]]*\])?")

_UNPARSEABLE_ROW_CELL = "(unparseable row)"
# Marks as the preview reads them: "2 * 3 * 4" and "K_m, V_max" hold none.
_INLINE_RE = re.compile(
    r"!?\[(?P<link_text>[^\]\n]*)\]\((?P<link_href>[^)\s]*)\)"
    r"|`(?P<code>[^`\n]+)`"
    r"|\*\*\*(?=\S)(?P<bi>[^\n]+?)(?<=\S)\*\*\*"
    r"|\*\*(?=\S)(?P<b1>[^\n]+?)(?<=\S)\*\*(?!\*)"
    r"|(?<![^\W_])__(?=\S)(?P<b2>[^\n]+?)(?<=\S)__(?![^\W_])"
    r"|~~(?=\S)(?P<strike>[^\n]+?)(?<=\S)~~"
    r"|\*(?![\s*])(?P<i1>[^\n]+?)(?<![\s*])\*(?!\*)"
    r"|(?<![^\W_])_(?=\S)(?P<i2>[^\n]+?)(?<=\S)_(?![^\W_])"
    r"|<(?P<level>su[bp])>(?P<small>[^\n]*?)</(?P=level)>"
    r"|(?P<line_break><br\s*/?>)"
)
_LOOKS = {
    "bi": {"bold": True, "italic": True},
    "b1": {"bold": True},
    "b2": {"bold": True},
    "strike": {"strike": True},
    "i1": {"italic": True},
    "i2": {"italic": True},
}
# Characters that a backslash stands in front of, and those of a formula that need it.
_ESCAPABLE = set("\\`*_[]~|<>#+-.!()")
_ESCAPE_RE = re.compile(r"([\\`*_\[\]~|])")
# A "|" not preceded by an odd number of backslashes.
_UNESCAPED_PIPE_RE = re.compile(r"(?<!\\)(?:\\\\)*\|")
_MASK = "\x00"


class DocxConversionError(Exception):
    pass


def _docx_module() -> Any:
    """Import ``docx`` on demand, translating a missing dependency."""
    try:
        import docx
        import docx.oxml
        import docx.oxml.ns
        import docx.table
        import docx.text.paragraph
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise DocxConversionError(
            "Word support is unavailable because python-docx is not installed."
        ) from exc
    return docx


# --------------------------------------------------------------------------
# DOCX -> Markdown
# --------------------------------------------------------------------------


def docx_to_markdown(data: bytes, filename: str = "document.docx") -> str:
    if not data:
        raise DocxConversionError(f"{filename} is empty.")
    if data.startswith(_OLE_MAGIC):
        raise DocxConversionError(
            "Legacy .doc files are not supported yet. "
            "Please save the document as .docx and try again."
        )
    if not data.startswith(_OOXML_MAGIC):
        raise DocxConversionError(
            f"{filename} is not a valid Word document. "
            "Please open it in Word and save it as a new .docx file."
        )
    _validate_docx_archive(data, filename)
    try:
        docx = _docx_module()
        markdown = _WordDraft(docx.Document(BytesIO(data))).markdown()
    except DocxConversionError:
        raise
    except Exception as exc:
        logger.warning("%s could not be converted with its layout: %s", filename, exc)
        markdown = _plain_ooxml_fallback(data, filename, exc)
    cleaned = markdown.strip()
    if not cleaned:
        raise DocxConversionError(f"{filename} has no extractable text.")
    if len(cleaned) > _MAX_MARKDOWN_CHARS:
        raise DocxConversionError(
            f"{filename} exceeds the Co-Writer character limit "
            f"({_MAX_MARKDOWN_CHARS:,} characters)."
        )
    return cleaned


def _validate_docx_archive(data: bytes, filename: str) -> None:
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise DocxConversionError(
            f"{filename} is not a valid Word document. "
            "Please open it in Word and save it as a new .docx file."
        ) from exc
    with archive:
        members = [info for info in archive.infolist() if not info.is_dir()]
        if len(members) > _DOCX_MAX_MEMBERS:
            raise DocxConversionError(f"{filename} has too many archive members ({len(members)}).")
        total = 0
        for info in members:
            if info.file_size > _DOCX_MAX_MEMBER_BYTES:
                raise DocxConversionError(
                    f"{filename}: archive member {info.filename} is too large."
                )
            total += info.file_size
            if total > _DOCX_MAX_TOTAL_UNCOMPRESSED:
                raise DocxConversionError(f"{filename}: uncompressed contents are too large.")
            if (
                info.compress_size
                and info.file_size / info.compress_size > _DOCX_MAX_COMPRESSION_RATIO
            ):
                raise DocxConversionError(
                    f"{filename}: archive member {info.filename} "
                    "has a suspicious compression ratio."
                )


def _plain_ooxml_fallback(data: bytes, filename: str, cause: Exception) -> str:
    from deeptutor.utils.document_extractor import extract_text_from_bytes

    try:
        return extract_text_from_bytes(filename, data, max_bytes=None, max_chars=None)
    except Exception as exc:
        raise DocxConversionError(
            f"{filename} could not be read. Please open it in Word and save it as a new .docx file."
        ) from (exc or cause)


class _Piece(NamedTuple):
    """Neighbouring text of one look: its Markdown, or its characters when it is code."""

    text: str
    #: Any of ``b`` bold, ``i`` italic, ``s`` crossed out, ``c`` code.
    look: str = ""
    link: str = ""
    formula: bool = False


class _WordDraft:
    """A Word document on its way into a draft.

    The text is walked as Word wrote it. ``paragraph.text`` of python-docx leaves out
    equations, tracked insertions, content controls and smart tags without a word, and
    a raised "-6" becomes an ordinary one. Equations, the numbers of lists and the signs
    of symbol fonts come from DeepSteam's document reader, so that a draft says the same
    as the file read in a chat.
    """

    def __init__(self, document: Any) -> None:
        from scripts import workspace_document_reader as reader

        self._docx = _docx_module()
        self._reader = reader
        unseen = ("sectPr", "del", "moveFrom", "sdtPr", "sdtEndPr", "pPr", "rPr")
        self._unseen = {self._w(name) for name in unseen}
        self._document = document
        self._body = document.element.body
        reader.keep_one_version(self._body)
        self._outline = reader.WordOutline(document)
        paragraphs = self._body.iter(self._w("p"))
        self._labels = {node: self._outline.list_label(node) for node in paragraphs}
        self._chinese = any(
            _CJK_RE.search(node.text or "") for node in self._body.iter(self._w("t"))
        )
        #: Level and marker of the list items around the next one.
        self._items: list[tuple[int, str]] = []
        self._notes: list[tuple[str, str]] = []

    def _w(self, name: str) -> str:
        return f"{{{self._reader.WORD_NS}}}{name}"

    def _value(self, node: Any, path: str) -> str:
        found = node.find("/".join(map(self._w, path.split("/")))) if node is not None else None
        return "" if found is None else found.get(self._w("val")) or ""

    # -- blocks ------------------------------------------------------------

    def markdown(self) -> str:
        blocks: list[tuple[str, str]] = []
        for element in self._blocks(self._body):
            kind, text = (
                ("table", self._table(element))
                if element.tag == self._w("tbl")
                else self._paragraph(element)
            )
            if kind not in _LIST_KINDS:
                self._items.clear()
            blocks.append((kind if text or kind == "code" else "empty", text))
        blocks += [("body", f"[{at}] {text}") for at, text in enumerate(self._note_texts(), 1)]
        return _joined_blocks(blocks)

    def _blocks(self, container: Any) -> Iterator[Any]:
        """Paragraphs and tables in reading order, a text box behind its paragraph."""
        for child in container:
            if child.tag in {self._w("p"), self._w("tbl")}:
                yield child
                if child.tag == self._w("p"):
                    for box in _outermost(child, self._w("txbxContent")):
                        yield from self._blocks(box)
            elif child.tag == self._w("sdt") and "table of contents" in (
                self._value(child, "sdtPr/docPartObj/docPartGallery").lower()
            ):
                # Made from the headings, with the pages of the Word file.
                continue
            elif isinstance(child.tag, str) and child.tag not in self._unseen:
                yield from self._blocks(child)

    def _paragraph(self, element: Any) -> tuple[str, str]:
        style = self._outline.styles.get(self._value(element, "pPr/pStyle"))
        name = self._value(style, "name").lower()
        pieces = _merged(self._pieces(element))
        if _CONTENTS_RE.fullmatch(name) or not any(piece.text.strip() for piece in pieces):
            return "code" if any("c" in piece.look for piece in pieces) else "empty", ""
        if all(piece.look == "c" for piece in pieces):
            return "code", "".join(piece.text for piece in pieces)
        if all(piece.formula or not piece.text.strip() for piece in pieces):
            formulas = (piece.text for piece in pieces if piece.formula)
            return "body", "\n\n".join(f"$$\n{tex}\n$$" for tex in formulas)
        text = _inline(pieces)
        label = self._labels.get(element, "")
        level = self._outline.heading_level(element, text) or (2 if name == "subtitle" else 0)
        if level:
            title = text.replace("\n", " ")
            return "heading", f"{'#' * min(level, 6)} {'' if label == '- ' else label}{title}"
        marker = label if _MARKER_RE.fullmatch(label) else ""
        if not label and name.startswith("list "):
            # A list whose numbers cannot be read.
            marker = "1. " if "number" in name else "- " if "bullet" in name else ""
        if marker:
            return self._item(element, name, marker, text)
        if name in _QUOTE_STYLES:
            return "quote", "> " + text.replace("\n", "  \n> ")
        text = text if label else re.sub(r"^(#{1,6}(?=\s|$)|>)", r"\\\1", text)
        return "body", label + text.replace("\n", "  \n")

    def _item(self, element: Any, style: str, marker: str, text: str) -> tuple[str, str]:
        depth = _LIST_DEPTH_RE.search(style)
        level = self._outline.list_level(element) or (int(depth[1]) - 1 if depth else 0)
        beside = ""
        while self._items and self._items[-1][0] >= level:
            of, other = self._items.pop()
            beside = other if of == level else ""
        bullet = marker == "- "
        goes_on = (beside == "- ") == bullet if beside else bullet and bool(self._items)
        indent = " " * sum(len(other) for _, other in self._items)
        self._items.append((level, marker))
        if bullet:
            text = re.sub(r"^[☑☒✓✔]\s*", "[x] ", re.sub(r"^[☐□]\s*", "[ ] ", text))
        text = indent + marker + text.replace("\n", "  \n" + indent + " " * len(marker))
        return _LIST_KINDS[not goes_on], text

    def _table(self, element: Any) -> str:
        table = self._docx.table.Table(element, self._document)
        seen: dict[Any, str] = {}
        rows: list[list[str]] = []
        for number, row in enumerate(table.rows, 1):
            try:
                nodes = [cell._tc for cell in row.cells]
            except Exception as exc:
                logger.warning("DOCX table row %d could not be parsed (%s)", number, exc)
                rows.append([_UNPARSEABLE_ROW_CELL])
                continue
            for node in nodes:
                if node not in seen:
                    seen[node] = self._cell(node)
            cells = [seen[node] for node in nodes]
            if any(cells):
                rows.append(cells)
        if not rows:
            return ""
        width = max(map(len, rows))
        lines = ["| " + " | ".join(row + [""] * (width - len(row))) + " |" for row in rows]
        return "\n".join([lines[0], "| " + " | ".join(["---"] * width) + " |", *lines[1:]])

    def _cell(self, node: Any) -> str:
        lines = []
        for paragraph in node.iter(self._w("p")):
            pieces = _merged(self._pieces(paragraph))
            # A bar would end the cell, in a formula too.
            text = _inline(
                piece._replace(text=piece.text.replace(r"\|", r"\Vert ").replace("|", r"\vert "))
                if piece.formula
                else piece
                for piece in pieces
            )
            if text:
                lines.append(self._labels.get(paragraph, "") + text.replace("\n", "<br>"))
        return _UNESCAPED_PIPE_RE.sub(lambda bar: bar[0][:-1] + r"\|", "<br>".join(lines))

    # -- text --------------------------------------------------------------

    def _pieces(self, node: Any, link: str = "") -> Iterator[_Piece]:
        for child in node:
            if child.tag == f"{{{self._reader.MATH_NS}}}oMath":
                tex = self._reader.omml_equation(child)["text"].strip()
                if tex:
                    yield _Piece(tex, formula=True)
            elif child.tag == self._w("r"):
                yield from self._run(child, link)
            elif child.tag == self._w("hyperlink"):
                yield from self._pieces(child, self._address(child) or link)
            elif isinstance(child.tag, str) and child.tag not in self._unseen:
                yield from self._pieces(child, link)

    def _address(self, node: Any) -> str:
        relation = self._document.part.rels.get(node.get(self._docx.oxml.ns.qn("r:id")) or "")
        address = str(relation.target_ref).strip() if relation and relation.is_external else ""
        return re.sub(r"[\s()]", lambda sign: f"%{ord(sign[0]):02X}", address)

    def _run(self, node: Any, link: str) -> Iterator[_Piece]:
        font = self._docx.text.run.Run(node, None).font
        code = (font.name or "").lower() in _CODE_FONTS
        look = (
            "c"
            if code
            else "".join(
                sign
                for sign, on in (("b", font.bold), ("i", font.italic), ("s", font.strike))
                if on
            )
        )
        raised = "sup" if font.superscript else "sub" if font.subscript else ""
        text = ""

        def written() -> str:
            if code:
                return text
            shown = _as_written(text)
            return f"<{raised}>{shown}</{raised}>" if raised and text.strip() else shown

        for child in node:
            name = child.tag.rsplit("}", 1)[-1] if isinstance(child.tag, str) else ""
            if name == "t":
                text += self._reader.shown_signs(child.text or "", font.name)
            elif name == "sym":
                text += self._reader.word_sign(child)
            elif name in {"tab", "ptab"}:
                text += "\t"
            elif name == "noBreakHyphen":
                text += "-"
            elif name in {"br", "cr"} and child.get(self._w("type")) not in {"page", "column"}:
                text += "\n"
            elif name in {"footnoteReference", "endnoteReference"}:
                yield _Piece(written(), look, link)
                text = ""
                self._notes.append((name[: -len("Reference")], child.get(self._w("id")) or ""))
                yield _Piece(f"<sup>[{len(self._notes)}]</sup>")
            elif name in {"drawing", "pict", "object"} and (left_out := self._left_out(child)):
                yield _Piece(written(), look, link)
                text = ""
                yield _Piece(left_out)
        if text:
            yield _Piece(written(), look, link)

    def _left_out(self, node: Any) -> str:
        """What the learner is told where a draft cannot hold what stands in the Word file."""
        names = {str(child.tag).rsplit("}", 1)[-1]: child for child in node.iter()}
        program = names["OLEObject"].get("ProgID") if "OLEObject" in names else ""
        if (program or "").startswith("Equation"):
            return (
                "【此处的公式没有导入】" if self._chinese else "(A formula was not imported here.)"
            )
        if names.keys() & {"blip", "imagedata", "chart", "relIds"}:
            return (
                "【此处的图片没有导入】" if self._chinese else "(A picture was not imported here.)"
            )
        return ""

    def _note_texts(self) -> Iterator[str]:
        """The footnotes and endnotes in the order in which the text names them."""
        parts: dict[str, dict[str, Any]] = {}
        for kind, number in self._notes:
            if kind not in parts:
                parts[kind] = {
                    node.get(self._w("id")): node
                    for relation in self._document.part.rels.values()
                    if not relation.is_external and relation.reltype.endswith(f"/{kind}s")
                    for node in self._docx.oxml.parse_xml(relation.target_part.blob)
                }
            note = parts[kind].get(number)
            lines = () if note is None else note.iter(self._w("p"))
            texts = (_inline(_merged(self._pieces(line))).replace("\n", " ") for line in lines)
            yield " ".join(text for text in texts if text)


def _outermost(node: Any, tag: str) -> Iterator[Any]:
    for child in node:
        if child.tag == tag:
            yield child
        else:
            yield from _outermost(child, tag)


def _merged(pieces: Iterable[_Piece]) -> list[_Piece]:
    """Word splits text wherever a font or a revision changes; join what looks the same.

    Marks around every single run gave ``**米氏常数（****K****m**``.
    """
    merged: list[_Piece] = []
    for piece in pieces:
        last = merged[-1] if merged else None
        if last and not (last.formula or piece.formula) and last[1:3] == piece[1:3]:
            merged[-1] = last._replace(text=last.text + piece.text)
        elif piece.text:
            merged.append(piece)
    return merged


def _inline(pieces: Iterable[_Piece]) -> str:
    text = "".join(map(_marked, pieces)).strip(" \t\n")
    # An exponent of two runs is one: "-" and "6".
    text = re.sub(r"</(su[bp])><\1>", "", text)
    return re.sub(r"[ \t]*\n\s*", "\n", text)


def _marked(piece: _Piece) -> str:
    if piece.formula:
        return f"${piece.text}$"
    if not piece.look and not piece.link:
        return piece.text

    def marked(line: str) -> str:
        words = line.strip()
        if not words:
            return line
        at = line.index(words)
        if "c" in piece.look:
            shown = f"`{words}`" if "`" not in words else _as_written(words)
        else:
            stars = "*" * (2 * ("b" in piece.look) + ("i" in piece.look))
            shown = f"~~{words}~~" if "s" in piece.look else words
            shown = f"{stars}{shown}{stars}"
        # Marks next to a space are shown as they are.
        shown = f"[{shown}]({piece.link})" if piece.link else shown
        return line[:at] + shown + line[at + len(words) :]

    return "\n".join(map(marked, piece.text.split("\n")))


def _as_written(text: str) -> str:
    """Escape only what Markdown would take for a mark: "[S]" and "K_m" are none."""
    return _MARKS_RE.sub(lambda mark: "".join("\\" + sign for sign in mark[0]), text)


def _joined_blocks(blocks: list[tuple[str, str]]) -> str:
    """Put the blocks together; code of several lines goes into one fence."""
    out: list[str] = []
    before = ""
    at = 0
    while at < len(blocks):
        kind, text = blocks[at]
        end = at + 1
        if kind == "code":
            while end < len(blocks) and blocks[end][0] in {"code", "empty"}:
                end += 1
            while blocks[end - 1][0] == "empty" or not blocks[end - 1][1].strip():
                if end - 1 == at:
                    break
                end -= 1
            lines = [line for _, line in blocks[at:end]]
            if len(lines) > 1:
                text = "```\n" + "\n".join(lines) + "\n```"
            else:
                text = _marked(_Piece(text, "c")).strip()
        if text.strip():
            if out:
                closely = kind == _LIST_KINDS[0]
                quoted = kind == before == "quote"
                out.append("\n" if closely else "\n>\n" if quoted else "\n\n")
            out.append(text)
            before = kind
        at = end
    return "".join(out)


# --------------------------------------------------------------------------
# Markdown -> DOCX
# --------------------------------------------------------------------------


def _formula_rows(tex: str) -> str:
    rows = (written_formula(row) for row in _TEX_ROW_RE.split(_TEX_LAYOUT_RE.sub(" ", tex)))
    return "\n\n".join(_ESCAPE_RE.sub(r"\\\1", row) for row in rows if row)


def _formulas_as_text(markdown: str) -> str:
    """Formulas as characters: Word shows their source, and its ``_`` would start italics."""
    parts = _MD_CODE_RE.split(markdown)
    return "".join(
        part if place % 2 else plain_math(part, _formula_rows) for place, part in enumerate(parts)
    )


def markdown_to_docx(content: str, title: str = "") -> bytes:
    del title  # any heading already lives in the markdown body
    docx = _docx_module()
    document = docx.Document()
    text = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = _formulas_as_text(text).split("\n")
    lists = _Lists(document)
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            index += 1
            continue
        unordered = _MD_UL_RE.match(stripped)
        ordered = _MD_OL_RE.match(stripped)
        if not (unordered or ordered or _leading_indent(line)):
            lists.end()
        if _MD_FENCE_RE.match(stripped):
            index = _append_code_block(document, lines, index)
            continue
        if (
            stripped.startswith("|")
            and index + 1 < len(lines)
            and _MD_TABLE_SEP_RE.match(lines[index + 1].strip())
        ):
            index = _append_markdown_table(document, lines, index)
            continue
        heading = _MD_HEADING_RE.match(stripped)
        if heading:
            level = min(len(heading.group(1)), 6)
            text = heading.group(2).strip()
            if text:
                _append_styled_paragraph(document, text, f"Heading {level}", heading_level=level)
            index += 1
            continue
        if _MD_HR_RE.match(stripped):
            index += 1
            continue
        quote = _MD_QUOTE_RE.match(stripped)
        if quote:
            _append_styled_paragraph(document, quote.group(1), "Quote")
            index += 1
            continue
        if unordered or ordered:
            lists.add(_leading_indent(line), (unordered or ordered)[2], ordered and int(ordered[1]))
            index += 1
            continue
        paragraph = document.add_paragraph()
        _add_inline_runs(paragraph, stripped)
        index += 1
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _leading_indent(line: str) -> int:
    expanded = line.replace("\t", "    ")
    return len(expanded) - len(expanded.lstrip(" "))


class _Lists:
    """The lists of a draft: how deep an item stands, and where the numbers begin.

    With its style alone Word counts every numbered list on from the one before, and
    the answers 1 to 5 became 6 to 10.
    """

    def __init__(self, document: Any) -> None:
        self._document = document
        #: Indentation and number definition of the items around the next one.
        self._around: list[tuple[int, int | None]] = []

    def end(self) -> None:
        self._around.clear()

    def add(self, indent: int, text: str, number: int | None) -> None:
        # Two spaces are one level, whatever stands in front of the item above.
        while self._around and indent < self._around[-1][0] - 1:
            self._around.pop()
        beside = self._around.pop() if self._around and indent < self._around[-1][0] + 2 else None
        depth = min(len(self._around), 2)
        base = "List Bullet" if number is None else "List Number"
        style = f"{base} {depth + 1}" if depth else base
        if number is None:
            text = re.sub(r"^\[[xX]\]\s+", "☑ ", re.sub(r"^\[ \]\s+", "☐ ", text))
        paragraph = _append_styled_paragraph(self._document, text, style)
        definition = None
        if number is not None:
            definition = beside[1] if beside else None
            if definition is None:
                definition = self._numbers_from(number, paragraph)
            if definition is not None:
                numbering = paragraph._p.get_or_add_pPr().get_or_add_numPr()
                numbering.get_or_add_ilvl().val = 0
                numbering.get_or_add_numId().val = definition
        self._around.append((indent, definition))

    def _numbers_from(self, number: int, paragraph: Any) -> int | None:
        try:
            numbering = self._document.part.numbering_part.element
            of_style = paragraph.style.element.pPr.numPr.numId.val
            own = numbering.add_num(numbering.num_having_numId(of_style).abstractNumId.val)
            own.add_lvlOverride(ilvl=0).add_startOverride(number)
            return own.numId
        except (AttributeError, KeyError, NotImplementedError):
            return None


def _append_styled_paragraph(
    document: Any, text: str, style: str, *, heading_level: int | None = None
) -> Any:
    try:
        paragraph = document.add_paragraph(style=style)
    except (KeyError, ValueError):
        if heading_level is not None:
            paragraph = document.add_heading("", level=heading_level)
        else:
            paragraph = document.add_paragraph()
    _add_inline_runs(paragraph, text)
    return paragraph


def _append_code_block(document: Any, lines: list[str], index: int) -> int:
    index += 1
    collected: list[str] = []
    while index < len(lines):
        if _MD_FENCE_RE.match(lines[index].strip()):
            index += 1
            break
        collected.append(lines[index])
        index += 1
    for line in collected or [""]:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(line)
        run.font.name = _CODE_FONT
    return index


def _append_markdown_table(document: Any, lines: list[str], index: int) -> int:
    rows: list[list[str]] = [_split_table_row(lines[index])]
    index += 2
    while index < len(lines) and lines[index].strip().startswith("|"):
        rows.append(_split_table_row(lines[index]))
        index += 1
    cols = max((len(row) for row in rows), default=0)
    if cols == 0:
        return index
    table = document.add_table(rows=len(rows), cols=cols)
    try:
        table.style = "Table Grid"
    except (KeyError, ValueError):
        pass
    for shown, row in zip(table.rows, rows, strict=True):
        for cell, text in zip(shown.cells, row, strict=False):
            _add_inline_runs(cell.paragraphs[0], text)
    return index


def _split_table_row(line: str) -> list[str]:
    r"""Split on unescaped ``|`` so that ``\|`` stays inside a cell."""
    stripped = line.strip()
    cells: list[str] = []
    start = 0
    for match in _UNESCAPED_PIPE_RE.finditer(stripped):
        pos = match.end() - 1
        cells.append(stripped[start:pos])
        start = pos + 1
    cells.append(stripped[start:])
    if cells and not cells[0].strip():
        cells.pop(0)
    if cells and not cells[-1].strip():
        cells.pop()
    return [cell.strip().replace("\\|", "|") for cell in cells]


def _mask_escapes(text: str) -> tuple[str, deque[str]]:
    r"""Replace ``\X`` escapes with a sentinel so markers cannot match them."""
    out: list[str] = []
    saved: deque[str] = deque()
    i = 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text) and text[i + 1] in _ESCAPABLE:
            saved.append(text[i + 1])
            out.append(_MASK)
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out), saved


def _unmask(fragment: str, saved: deque[str]) -> str:
    if _MASK not in fragment:
        return fragment
    return "".join(saved.popleft() if ch == _MASK else ch for ch in fragment)


def _add_inline_runs(paragraph: Any, text: str) -> None:
    masked, saved = _mask_escapes(text)
    _add_marked(paragraph, masked, saved, {})


def _add_marked(paragraph: Any, masked: str, saved: deque[str], look: dict[str, bool]) -> None:
    """Add runs for text whose surroundings already gave it *look*."""

    def add(text: str) -> None:
        run = paragraph.add_run(_unmask(text, saved))
        for name, value in look.items():
            setattr(run.font, name, value)

    cursor = 0
    for match in _INLINE_RE.finditer(masked):
        if match.start() > cursor:
            add(masked[cursor : match.start()])
        groups = match.groupdict()
        if groups["link_text"] is not None:
            _add_hyperlink(
                paragraph,
                _unmask(groups["link_text"], saved),
                _unmask(groups["link_href"] or "", saved),
            )
        elif groups["code"] is not None:
            run = paragraph.add_run(_unmask(groups["code"], saved))
            run.font.name = _CODE_FONT
        elif groups["level"] is not None:
            level = "superscript" if groups["level"] == "sup" else "subscript"
            _add_marked(paragraph, groups["small"], saved, {**look, level: True})
        elif groups["line_break"] is not None:
            paragraph.add_run("\n")
        else:
            name = next(name for name in _LOOKS if groups[name] is not None)
            _add_marked(paragraph, groups[name], saved, {**look, **_LOOKS[name]})
        cursor = match.end()
    if cursor < len(masked):
        add(masked[cursor:])


def _add_hyperlink(paragraph: Any, text: str, url: str) -> None:
    if not text:
        return
    if not url:
        paragraph.add_run(text)
        return
    docx = _docx_module()
    qn = docx.oxml.ns.qn
    try:
        r_id = paragraph.part.relate_to(url, _HYPERLINK_REL, is_external=True)
        link = docx.oxml.OxmlElement("w:hyperlink")
        link.set(qn("r:id"), r_id)
        run = docx.oxml.OxmlElement("w:r")
        r_pr = docx.oxml.OxmlElement("w:rPr")
        style = docx.oxml.OxmlElement("w:rStyle")
        style.set(qn("w:val"), "Hyperlink")
        r_pr.append(style)
        run.append(r_pr)
        node = docx.oxml.OxmlElement("w:t")
        node.text = text
        node.set(_XML_SPACE, "preserve")
        run.append(node)
        link.append(run)
        paragraph._p.append(link)
    except Exception:
        paragraph.add_run(text)


__all__ = [
    "DocxConversionError",
    "docx_to_markdown",
    "markdown_to_docx",
]
