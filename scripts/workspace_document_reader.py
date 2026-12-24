"""DeepSteam bounded local document reader (our integration, not upstream code).

One JSON request on stdin, one JSON response on stdout. The caller authorizes
``root`` before spawning this helper; this module independently confines the
relative ``path`` to that root. No shell commands, network, original-file writes,
or user-content logging. Run in the packaged Python with ``-I``. The only thing it
keeps on disk is what was recognized on scanned pages, in the folder that the
dispatcher names (``RecognizedPages``).

read: {action, root, path, cursor?, max_chars?, max_units?, ocr?: off (default)|auto}
asset: {action, root, path, asset_id, document_sha256, max_dimension?}
Pagination cursors and image reads are bound to the original document SHA256.
PDF page numbers are physical PDF pages, never asserted printed-book pages.
Office positions are paragraphs/tables/slides, not fictitious paper pages.
"""

from __future__ import annotations

import base64
import codecs
from collections import Counter
from collections.abc import Iterator
import contextlib
import datetime
import functools
import hashlib
import importlib.metadata
import io
import json
import logging
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import posixpath
import re
import stat
import statistics
import sys
import time
from typing import Any, NamedTuple
import unicodedata
import warnings
import zipfile
from urllib.parse import unquote, urlsplit
from unittest import mock

SCHEMA_VERSION = 1
try:
    MAX_FILE_BYTES = min(512 * 1024 * 1024, max(1024 * 1024, int(os.environ.get("EDUAGENT_DOCUMENT_MAX_BYTES", str(512 * 1024 * 1024)))))
except ValueError:
    MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_TEXT_BYTES = 32 * 1024 * 1024
MAX_ZIP_MEMBERS = 10000
MAX_ZIP_EXPANDED = 256 * 1024 * 1024
MAX_ZIP_MEMBER = 32 * 1024 * 1024
MAX_ZIP_RATIO = 200
MAX_UNITS = 100000
MAX_UNIT_CHARS = 2_000_000
MAX_ASSET_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGES_PER_UNIT = 32


def _bounded_env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(os.environ.get(name, "") or default)))
    except (TypeError, ValueError):
        return default


# Bundled offline scan OCR. Several pages are read per request, bounded by both a
# page count and a wall-clock budget, so one read stays responsive and the next
# pages are simply picked up from the cursor. Threads follow the machine: OCR is
# CPU-bound and the bundled detector/recognizer models are small.
MAX_OCR_PAGES = _bounded_env_int("EDUAGENT_DOCUMENT_OCR_PAGES", 40, 1, 500)
MAX_OCR_SECONDS = _bounded_env_int("EDUAGENT_DOCUMENT_OCR_SECONDS", 90, 5, 600)
OCR_MODELS = {"Det.model_path": "PP-OCRv6_det_small.onnx", "Rec.model_path": "PP-OCRv6_rec_small.onnx",
              "Cls.model_path": "ch_ppocr_mobile_v2.0_cls_mobile.onnx"}
OCR_RENDER_PIXELS = _bounded_env_int("EDUAGENT_DOCUMENT_OCR_PIXELS", 2000, 512, 4096)
OCR_THREADS = _bounded_env_int("EDUAGENT_DOCUMENT_OCR_THREADS", min(8, max(2, (os.cpu_count() or 4) // 2)), 1, 16)
# A scanned page carries almost no text layer underneath an image that fills the
# page. A digital page with a figure does carry its text, and must not be OCR'd
# wholesale on top of it.
SCAN_NATIVE_TEXT_LIMIT = _bounded_env_int("EDUAGENT_DOCUMENT_SCAN_TEXT_LIMIT", 120, 0, 5000)
SCAN_IMAGE_COVERAGE = 0.5
# So many pages tell how much of a PDF is a scan.
SCAN_SAMPLE_PAGES = 12
# Screen captures carry the viewer's own furniture: a clock, a document title
# bar, a page counter and a deep link. Recognition keeps them as ordinary lines,
# but no lesson can ever teach a timestamp or a URL, so they are dropped from
# recognized scan text only. Original page images remain untouched.
_OCR_URL_LINE = re.compile(r"(?:https?://|www\.|[\w-]+\.(?:com|cn|net|org|edu|gov|io)(?:[/?#]|$))", re.IGNORECASE)
_OCR_CLOCK_LINE = re.compile(r"^\d{2,4}\s*[/\-.]\s*\d{1,2}\s*[/\-.]\s*\d{1,2}[\s:：\d]*$")
_OCR_COUNTER_LINE = re.compile(r"^\d{1,4}\s*/\s*\d{1,4}$")
_OCR_BARE_NUMBER_LINE = re.compile(r"^\d{1,4}$")
_OCR_LABEL_LINES = frozenset(("文档", "分享", "收藏", "评论", "点赞", "下载", "全屏", "目录", "笔记",
                              "上一页", "下一页", "返回", "更多", "帮助", "设置", "搜索",
                              "严禁网上传播", "严禁盗版", "版权所有", "未经许可不得转载"))
# A slide-deck watermark is recognized in fragments. A short line drawn only from
# these characters is that watermark, never lesson content.
_OCR_WATERMARK_CHARS = frozenset("严禁网上传播盗版版权所有未经许可不得转载")
# A line of its own can also be a cell of a table. Only the place tells a page
# number from the 100 of a data row: at the edge of the page, not beside other numbers.
_OCR_NUMERIC_CELL = re.compile(r"^[<>≤≥≈~±+\-−]?\s*\d[\d.,:%×^±\-−\s]*$")
_OCR_SIGN_CELL = re.compile(r"^[+\-−±]{1,4}$")
_OCR_LINK = re.compile(r"\S*(?:https?://|www\.|\.(?:com|cn|net|org|edu|gov|io)(?:[/?#]|\b))\S*", re.IGNORECASE)
OCR_SURE = 0.9
# Upright print reaches 0.97 and more, the same print upside down 0.7 and less.
OCR_READS_WELL = 0.8
TEXT_FORMATS = {".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".rst", ".log"}
OFFICE_FORMATS = {".docx": "word/document.xml", ".pptx": "ppt/presentation.xml", ".xlsx": "xl/workbook.xml"}
IMAGE_FORMATS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
# These have no pages. Their units are lines, paragraphs and table rows, so a
# budget of ten pages used to end a read after ten lines.
FLOWING_FORMATS = TEXT_FORMATS | {".docx", ".xlsx"}
MAX_FLOWING_UNITS = 1000
SUPPORTED_FORMATS = TEXT_FORMATS | set(OFFICE_FORMATS) | IMAGE_FORMATS | {".pdf"}
MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
DRAWING_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
DIAGRAM_NS = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
COMPATIBILITY_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
RELATION_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MAX_EQUATION_CHARS = 16000
MAX_CHART_ROWS = 500
MAX_SHEET_COLUMNS = 256


class ScanLine(NamedTuple):
    """One recognized line: its text, its box as shares of the page, and how sure the recognizer was."""
    text: str
    left: float = 0.0
    top: float = 0.0
    right: float = 1.0
    bottom: float = 0.0
    score: float = 1.0

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def height(self) -> float:
        return self.bottom - self.top


def scan_columns(lines: list[ScanLine], shape: float) -> list[list[ScanLine]]:
    """The parts of a page in reading order; ``shape`` is its width over its height.

    Two columns, or two book pages on one scan, are read one after the other. A
    line across the gutter (a title, a wide caption) belongs to neither. A table
    has several cells beside each other on one side, so it is not split.
    """
    ordered = sorted(lines, key=lambda line: (line.middle, line.left))
    wide = {line for line in ordered if line.right - line.left >= 0.2}
    best: tuple[int, list[list[ScanLine]]] = (0, [ordered])
    for gutter in sorted({round(line.left, 3) - 0.005 for line in wide if 0.35 <= line.left <= 0.65}):
        parts: list[list[ScanLine]] = [[]]
        found, run = 0, []
        for line in [*ordered, None]:
            if line is not None and not line.left < gutter - 0.02 < gutter + 0.02 < line.right:
                run.append(line)
                continue
            sides = [[item for item in run if (item.left + item.right < 2 * gutter) is left] for left in (True, False)]
            texts = [[item for item in side if item in wide] for side in sides]
            single = [sum(len(row) == 1 for row in scan_rows(side) if wide & set(row)) for side in sides]
            enough = 3 if shape > 1.15 else max(5, 0.35 * len(run) / 2)
            if all(len(text) >= enough and alone >= 0.7 * len(text) for text, alone in zip(texts, single)):
                found += len(texts[0]) + len(texts[1])
                parts += [*sides, []]
            else:
                parts[-1] += run
            if line is not None:
                parts[-1].append(line)
            run = []
        if found > best[0]:
            best = (found, [part for part in parts if part])
    return best[1]


def scan_rows(lines: list[ScanLine]) -> list[list[ScanLine]]:
    """Lines that stand side by side at one height, such as the cells of a table row."""
    rows: list[list[ScanLine]] = []
    for line in sorted(lines, key=lambda item: (item.middle, item.left)):
        for row in reversed(rows[-3:]):
            near = min(row, key=lambda cell: abs((cell.left + cell.right) - (line.left + line.right)))
            shared = min(near.bottom, line.bottom) - max(near.top, line.top)
            apart = all(cell.right <= line.left + 0.004 or cell.left >= line.right - 0.004 for cell in row)
            if apart and shared >= 0.6 * min(near.height, line.height) > 0:
                row.append(line)
                break
        else:
            rows.append([line])
    return [sorted(row, key=lambda cell: cell.left) for row in rows]


def scan_fractions(lines: list[ScanLine], shape: float) -> list[ScanLine]:
    """Write a fraction after an equals sign on one line: v = (Vmax[S]) / (Km + [S]).

    The recognizer returns its two halves as separate lines, and read from top
    to bottom they no longer say which one divides the other.
    """
    lines = list(lines)
    for sign in [line for line in lines if re.search(r"[=＝]\s*$", line.text)]:
        beside = [line for line in lines if 0 <= (line.left - sign.right) * shape + 0.3 * sign.height <= 2.5 * sign.height
                  and abs(line.middle - sign.middle) < 1.8 * sign.height]
        above = [line for line in beside if line.middle < sign.middle and line.bottom < sign.bottom]
        below = [line for line in beside if line.middle > sign.middle and line.top > sign.top]
        if len(above) != 1 or len(below) != 1:
            continue
        over, under = above[0], below[0]
        shared = min(over.right, under.right) - max(over.left, under.left)
        if shared < 0.7 * min(over.right - over.left, under.right - under.left) or over.bottom > under.top + 0.3 * sign.height:
            continue
        whole = ScanLine(f"{sign.text} ({over.text}) / ({under.text})", sign.left, sign.top, max(over.right, under.right), sign.bottom,
                         min(sign.score, over.score, under.score))
        lines = [whole if line is sign else line for line in lines if line is not over and line is not under]
    return lines


def scan_text(lines: list[ScanLine], shape: float) -> str:
    """The text of a scanned page: columns in order, the cells of a row on one line.

    ``shape`` is the width of the page over its height.
    """
    written: list[str] = []
    for part in scan_columns(scan_fractions(lines, shape), shape):
        for row in scan_rows(part):
            text = row[0].text
            for before, cell in zip(row, row[1:]):
                # The recognizer also cuts one printed line at a wide space.
                narrow = (cell.left - before.right) * shape < 0.5 * before.height
                text += (" " if narrow else " | ") + cell.text
            written.append(text)
    return "\n".join(written)


def scan_content(lines: list[ScanLine], shape: float) -> list[ScanLine]:
    """The lines of one page without the furniture of its viewer or its book.

    Screen captures carry a clock, a page counter and a deep link, book pages a
    page number: text at the edge that no lesson can teach. The same characters
    inside the page are its data. Every original page image stays viewable.
    """
    kept: list[ScanLine] = []
    for part in scan_columns(lines, shape):
        rows = scan_rows(part)
        for number, row in enumerate(rows):
            middle = row[0].middle
            outer = number in (0, len(rows) - 1) and not 0.12 < middle < 0.88
            numbers = sum(bool(_OCR_NUMERIC_CELL.match(line.text.strip())) for line in row)
            edge = (outer or not 0.05 < middle < 0.95) and numbers < 2
            kept += [line._replace(text=line.text.strip()) for line in row if teachable(line, len(row) > 1, edge)]
    return kept


def teachable(line: ScanLine, beside: bool, edge: bool) -> bool:
    """Whether a recognized line is content: ``beside`` other cells, or at the ``edge`` of the page."""
    value = line.text.strip()
    cell = beside and line.score >= OCR_SURE
    if not re.search(r"[\w\u3400-\u9fff]", value):
        return cell and bool(_OCR_SIGN_CELL.match(value))
    if len(value) == 1 and not re.match(r"[\u3400-\u9fff]", value) and line.score < OCR_SURE:
        return False
    if value in _OCR_LABEL_LINES:
        return False
    if len(value) <= 6 and all(character in _OCR_WATERMARK_CHARS for character in value if not character.isspace()):
        return cell and len(value) <= 2
    if edge and (_OCR_COUNTER_LINE.match(value) or _OCR_BARE_NUMBER_LINE.match(value) or _OCR_CLOCK_LINE.match(value)):
        return False
    if _OCR_URL_LINE.search(value):
        return not edge and len(re.sub(r"\W", "", _OCR_LINK.sub("", value))) >= 4
    return True


def omml_equation(element: Any) -> dict[str, Any]:
    """Readable structural conversion, not a Word layout renderer.

    Unsupported OMML constructs are retained as linear text and marked partial.
    Never execute or insert input TeX commands: m:t is escaped as literal math.
    """
    unresolved: set[str] = set()
    symbols = {"α": r"\alpha ", "β": r"\beta ", "γ": r"\gamma ", "δ": r"\delta ",
               "θ": r"\theta ", "λ": r"\lambda ", "μ": r"\mu ", "π": r"\pi ",
               "σ": r"\sigma ", "φ": r"\phi ", "ω": r"\omega ", "Δ": r"\Delta ",
               "∞": r"\infty ", "×": r"\times ", "÷": r"\div ", "≤": r"\leq ",
               "≥": r"\geq ", "≠": r"\neq ", "→": r"\to ", "−": "-"}

    def literal(value: str) -> str:
        special = {"\\": r"\backslash ", "{": r"\{", "}": r"\}", "#": r"\#", "%": r"\%", "&": r"\&", "_": r"\_", "$": r"\$", "^": r"\hat{}", "~": r"\sim "}
        return "".join(symbols.get(char, special.get(char, char)) for char in value)

    def prop(node: Any, group: str, name: str, default: str = "") -> str:
        item = node.find(f"{{{MATH_NS}}}{group}/{{{MATH_NS}}}{name}")
        return item.get(f"{{{MATH_NS}}}val", default) if item is not None else default

    def render(node: Any, depth: int = 0) -> str:
        if depth > 64:
            unresolved.add("equation_depth_limit")
            return r"\text{[nested equation]}"
        name = str(node.tag).rsplit("}", 1)[-1]
        if name.endswith("Pr"):
            return ""
        if name == "t":
            return literal(node.text or "")
        def child(tag: str) -> str:
            value = node.find(f"{{{MATH_NS}}}{tag}")
            return render(value, depth + 1) if value is not None else ""
        def joined() -> str:
            return "".join(render(item, depth + 1) for item in node)
        if name == "f":
            if prop(node, "fPr", "type") == "noBar":
                return r"\genfrac{}{}{0pt}{}{" + child("num") + "}{" + child("den") + "}"
            return r"\frac{" + child("num") + "}{" + child("den") + "}"
        if name in {"sSup", "sSub", "sSubSup"}:
            value = "{" + child("e") + "}"
            if name in {"sSub", "sSubSup"}:
                value += "_{" + child("sub") + "}"
            if name in {"sSup", "sSubSup"}:
                value += "^{" + child("sup") + "}"
            return value
        if name == "rad":
            degree = child("deg")
            return r"\sqrt" + ("[" + degree + "]" if degree else "") + "{" + child("e") + "}"
        if name == "nary":
            operators = {"∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∬": r"\iint", "∭": r"\iiint", "∮": r"\oint", "⋃": r"\bigcup", "⋂": r"\bigcap"}
            char = prop(node, "naryPr", "chr", "∫")
            value = operators.get(char, literal(char))
            if child("sub"):
                value += "_{" + child("sub") + "}"
            if child("sup"):
                value += "^{" + child("sup") + "}"
            return value + " {" + child("e") + "}"
        if name == "d":
            delimiters = {"{": r"\{", "}": r"\}", "": ".", "⌊": r"\lfloor", "⌋": r"\rfloor", "⌈": r"\lceil", "⌉": r"\rceil", "⟨": r"\langle", "⟩": r"\rangle", "|": "|", "‖": r"\|", "(": "(", ")": ")", "[": "[", "]": "]"}
            begin, end = prop(node, "dPr", "begChr", "("), prop(node, "dPr", "endChr", ")")
            if begin not in delimiters or end not in delimiters:
                unresolved.add("unhandled_math_delimiter")
                return literal(begin) + joined() + literal(end)
            separator = literal(prop(node, "dPr", "sepChr", "|"))
            values = [render(item, depth + 1) for item in node if str(item.tag) == f"{{{MATH_NS}}}e"]
            return r"\left" + delimiters[begin] + separator.join(values) + r"\right" + delimiters[end]
        if name == "m":
            rows = [render(item, depth + 1) for item in node if str(item.tag) == f"{{{MATH_NS}}}mr"]
            return r"\begin{matrix}" + r" \\ ".join(rows) + r"\end{matrix}"
        if name == "mr":
            return " & ".join(render(item, depth + 1) for item in node if str(item.tag) == f"{{{MATH_NS}}}e")
        if name == "eqArr":
            return r"\begin{gathered}" + r" \\ ".join(render(item, depth + 1) for item in node if str(item.tag) == f"{{{MATH_NS}}}e") + r"\end{gathered}"
        if name == "func":
            return r"\operatorname{" + child("fName") + "} {" + child("e") + "}"
        if name in {"limLow", "limUpp"}:
            command = r"\underset" if name == "limLow" else r"\overset"
            return command + "{" + child("lim") + "}{" + child("e") + "}"
        if name == "bar":
            command = r"\underline" if prop(node, "barPr", "pos", "bot") == "bot" else r"\overline"
            return command + "{" + child("e") + "}"
        if name == "acc":
            accents = {"̂": r"\hat", "̅": r"\bar", "⃗": r"\vec", "̃": r"\tilde", "̇": r"\dot", "̈": r"\ddot"}
            accent = prop(node, "accPr", "chr", "̂")
            if accent not in accents:
                unresolved.add("unhandled_math_accent")
                return r"\overset{" + literal(accent) + "}{" + child("e") + "}"
            return accents[accent] + "{" + child("e") + "}"
        if name not in {"oMath", "oMathPara", "r", "e", "num", "den", "deg", "sub", "sup", "lim", "fName"}:
            unresolved.add("unhandled_omml_" + re.sub(r"[^A-Za-z0-9]", "", name)[:40])
        return joined()

    rendered = render(element)
    if len(rendered) > MAX_EQUATION_CHARS:
        fail("DOCUMENT_LIMIT", "The formula structure is too large. Split the document.")
    return {"format": "latex", "text": rendered, "source_format": "omml", "status": "partial" if unresolved else "complete", "unresolved": sorted(unresolved)}


_CHINESE_DIGITS = "零一二三四五六七八九"
_ROMAN = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"))
_CHINESE_FORMATS = {"chineseCounting", "chineseCountingThousand", "chineseLegalSimplified", "ideographTraditional", "taiwaneseCounting", "taiwaneseCountingThousand", "japaneseCounting", "ideographDigital"}
_CIRCLED_FORMATS = {"decimalEnclosedCircle", "decimalEnclosedCircleChinese"}


def list_number(value: int, style: str) -> str:
    """One counter of a Word list in the notation its level asks for."""
    if style in {"lowerLetter", "upperLetter"} and value > 0:
        text = chr(ord("a") + (value - 1) % 26) * ((value - 1) // 26 + 1)
        return text.upper() if style == "upperLetter" else text
    if style in {"lowerRoman", "upperRoman"} and 0 < value < 4000:
        text = ""
        for size, letters in _ROMAN:
            text += letters * (value // size)
            value %= size
        return text.upper() if style == "upperRoman" else text
    if style in _CHINESE_FORMATS and 0 < value < 100:
        tens, ones = divmod(value, 10)
        head = "" if not tens else "十" if tens == 1 else _CHINESE_DIGITS[tens] + "十"
        return head + (_CHINESE_DIGITS[ones] if ones else "")
    if style in _CIRCLED_FORMATS and 0 < value <= 20:
        return chr(ord("①") + value - 1)
    return f"{value:02d}" if style == "decimalZero" else str(value)


class WordOutline:
    """Heading levels and list numbers, which Word keeps outside the text.

    A handout says "3." or "第一章" only through its numbering definitions. Without
    them neither the learner nor the model can find question 3.
    """

    def __init__(self, doc: Any):
        self.styles = {
            style.get(f"{{{WORD_NS}}}styleId"): style
            for style in doc.styles.element.iter(f"{{{WORD_NS}}}style")
        }
        self.numbers: dict[str, tuple[str, dict[int, dict[str, Any]], dict[int, int]]] = {}
        self.counters: dict[str, dict[int, int]] = {}
        self.started: set[str] = set()
        part = next((rel.target_part for rel in doc.part.rels.values() if not rel.is_external and rel.reltype.endswith("/numbering")), None)
        if part is not None:
            from lxml import etree
            self._read_numbering(etree.fromstring(part.blob, parser=etree.XMLParser(resolve_entities=False, no_network=True)))

    @staticmethod
    def _value(node: Any, path: str) -> str | None:
        found = node.find("/".join(f"{{{WORD_NS}}}{step}" for step in path.split("/"))) if node is not None else None
        return None if found is None else found.get(f"{{{WORD_NS}}}val")

    def _read_numbering(self, root: Any) -> None:
        abstract = {}
        for item in root.iter(f"{{{WORD_NS}}}abstractNum"):
            levels = {}
            for level in item.iter(f"{{{WORD_NS}}}lvl"):
                levels[int(level.get(f"{{{WORD_NS}}}ilvl") or 0)] = {
                    "start": int(self._value(level, "start") or 1),
                    "format": self._value(level, "numFmt") or "decimal",
                    "text": self._value(level, "lvlText") or "",
                }
            abstract[item.get(f"{{{WORD_NS}}}abstractNumId")] = levels
        for item in root.iter(f"{{{WORD_NS}}}num"):
            abstract_id = self._value(item, "abstractNumId")
            restarts = {
                int(row.get(f"{{{WORD_NS}}}ilvl") or 0): int(value)
                for row in item.iter(f"{{{WORD_NS}}}lvlOverride")
                if (value := self._value(row, "startOverride")) is not None
            }
            self.numbers[item.get(f"{{{WORD_NS}}}numId")] = (abstract_id, abstract.get(abstract_id, {}), restarts)

    def _property(self, paragraph: Any, path: str) -> str | None:
        """A paragraph property, from the paragraph or the styles behind it."""
        value = self._value(paragraph, "pPr/" + path)
        style_id = self._value(paragraph, "pPr/pStyle")
        seen = set()
        while value is None and style_id in self.styles and style_id not in seen:
            seen.add(style_id)
            value = self._value(self.styles[style_id], "pPr/" + path)
            style_id = self._value(self.styles[style_id], "basedOn")
        return value

    def heading_level(self, paragraph: Any, text: str) -> int:
        """1 to 9 for a heading, 0 for body text."""
        if not text.strip() or len(text) > 200:
            return 0
        name = (self._value(self.styles.get(self._value(paragraph, "pPr/pStyle")), "name") or "").strip()
        match = re.fullmatch(r"(?:heading|标题)\s*([1-9])", name, re.IGNORECASE)
        if match:
            return int(match.group(1))
        if name.casefold() in {"title", "标题"}:
            return 1
        level = self._property(paragraph, "outlineLvl")
        return int(level) + 1 if level and level.isdigit() and int(level) < 9 else 0

    def list_level(self, paragraph: Any) -> int:
        """How deep this paragraph stands in its list, from 0."""
        level = self._property(paragraph, "numPr/ilvl")
        return int(level) if level and level.isdigit() else 0

    def list_label(self, paragraph: Any) -> str:
        """Count this paragraph in its list and return the number Word shows."""
        number_id = self._property(paragraph, "numPr/numId")
        abstract_id, levels, restarts = self.numbers.get(number_id or "", ("", {}, {}))
        level = self.list_level(paragraph)
        if level not in levels:
            return ""
        counters = self.counters.setdefault(abstract_id, {})
        if number_id not in self.started:
            self.started.add(number_id)
            for index, start in restarts.items():
                counters[index] = start - 1
        counters[level] = counters.get(level, levels[level]["start"] - 1) + 1
        for deeper in [index for index in counters if index > level]:
            del counters[deeper]
        if levels[level]["format"] == "bullet":
            return "- "
        if levels[level]["format"] == "none":
            return ""

        def shown(match: re.Match[str]) -> str:
            index = int(match.group(1)) - 1
            row = levels.get(index, {"start": 1, "format": "decimal"})
            return list_number(counters.get(index, row["start"]), row["format"])

        label = re.sub(r"%([1-9])", shown, levels[level]["text"]).strip()
        return label + " " if label and label[-1].isascii() else label


# The signs of the fonts Symbol and Wingdings by their code. A file keeps the code
# or a private character made of it, which says nothing without the font: "α" is
# read as "a", "→" as an empty box, "®" or "à".
_SYMBOL_FROM_20 = (
    " !∀#∃%&∋()∗+,−./0123456789:;<=>?≅ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ[∴]⊥_‾"
    "αβχδεφγηιϕκλμνοπθρστυϖωξψζ{|}∼"
)
_SYMBOL_FROM_A0 = (
    "€ϒ′≤⁄∞ƒ♣♦♥♠↔←↑→↓°±″≥×∝∂•÷≠≡≈…⏐⎯↵ℵℑℜ℘⊗⊕∅∩∪⊃⊇⊄⊂⊆∈∉∠∇®©™∏√⋅¬∧∨⇔⇐⇑⇒⇓"
    "◊⟨®©™∑⎛⎜⎝⎡⎢⎣⎧⎨⎩⎪ ⟩∫⌠⎮⌡⎞⎟⎠⎤⎥⎦⎫⎬⎭"
)
SYMBOL_SIGNS = {
    **{0x20 + index: sign for index, sign in enumerate(_SYMBOL_FROM_20)},
    **{0xA0 + index: sign for index, sign in enumerate(_SYMBOL_FROM_A0)},
}
WINGDINGS_SIGNS = {
    0x46: "☞", 0x4A: "☺", 0x4B: "😐", 0x4C: "☹", 0x6C: "●", 0x6D: "❍", 0x6E: "■", 0x6F: "□",
    0x71: "❑", 0x72: "❒", 0x73: "⬧", 0x74: "⧫", 0x75: "◆", 0x76: "❖", 0x77: "⬥", 0x78: "☒",
    **{0x80 + number: "⓪①②③④⑤⑥⑦⑧⑨⑩"[number] for number in range(11)},
    **{0x8B + number: "⓿❶❷❸❹❺❻❼❽❾❿"[number] for number in range(11)},
    0x9E: "·", 0x9F: "•", 0xA1: "○", 0xA4: "◉", 0xA5: "◎", 0xA7: "▪", 0xA8: "□", 0xAB: "★",
    0xD8: "➢", **dict(zip(range(0xDF, 0xEF), "←→↑↓↖↗↙↘" * 2)), 0xEF: "⇦", 0xF0: "⇨", 0xF1: "⇧",
    0xF2: "⇩", 0xF3: "⇔", 0xFB: "✗", 0xFC: "✓", 0xFD: "☒", 0xFE: "☑",
}


# Publishers set Greek letters and signs with fonts of their own, and the text of their
# PDFs says something else than the page: "10 mg/mL" for "10 μg/mL", "10e20 mM" for
# "10–20 mM", "p Z 0:05" for "p = 0.05", or nothing at all. Such a font follows one of a
# few layouts. Which one, and what single letters of it show, was found by comparing 1,150
# papers with the full text of their publishers; a letter without a proof stays as it is.
def _pairs(text: str) -> dict[str, str]:
    return dict(zip(text[::2], text[1::2]))


_GREEK = _pairs("aαbβgγdδeεzζhηiιkκlλmμnνpπrρsσtτfφDΔGΓLΛPΠSΣFΦ")
_GREEK_IN_ORDER = dict(zip("abcdefghijklmnopqrstuvwx", "αβγδεζηθικλμνξοπρστυφχψω"))
_MATH_PI = _GREEK | _pairs("uθjξoοyυxχcψvωUΘJΞCΨVΩYΥ1+2−3×5=6±8°9′0″,<.>#≤$≥;∼?·‘∞")
_MATH_PI_NUMBERS = {
    **{9001 + index: sign for index, sign in enumerate("ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ")},
    **{9251 + index: sign for index, sign in enumerate("αβγδεζηθικλμνξοπρσςτυφχψω")}, 9278: "φ", 9280: "ε",
    **dict(zip(range(11001, 11008), "+−×÷=±∓")), 11009: "∞", 11011: "∼", 11021: "<", 11022: ">",
    11032: "′", 11033: "″", 11034: "°", 11349: "≤", 11350: "≥", 11541: "′", 11601: "∼",
    **dict(zip(range(11545, 11551), "+−×÷=±")), 20648: "‖", 20841: "|", **dict(zip(range(20849, 20857), "()[]{}⟨⟩")), 20888: "∑",
    1127: "…", 11623: "□", 17003: "⋄", 17004: "⧫", 17005: "▵", 17006: "▿", 17009: "▴", 17010: "▾",
    17033: "●", 17034: "○", 17039: "■", 17040: "□", 18528: "·", 18554: "□", 23041: "®",
}
# The layouts of TeX: text, signs, letters in formulas and tall brackets.
_TEX_TEXT = dict(enumerate((*"ΓΔΘΛΞΠΣΥΦΨΩ", "ff", "fi", "fl", "ffi", "ffl", *"ıȷ`´ˇ˘¯˚¸ßæœøÆŒØ")))
_TEX_SIGNS = dict(enumerate(
    "−·×*÷⋄±∓⊕⊖⊗⊘⊙○°•≍≡⊆⊇≤≥⪯⪰∼≈⊂⊃≪≫≺≻←→↑↓↔↗↘≃⇐⇒⇑⇓⇔↖↙∝′∞∈∋△▽\u0338↦∀∃¬∅ℜℑ⊤⊥ℵ"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ∪∩⊎∧∨⊢⊣⌊⌋⌈⌉{}⟨⟩|‖↕⇕\\≀√⨿∇∫⊔⊓⊑⊒§†‡¶♣♦♥♠"
)) | {0x8A: "]", 0xBC: "=", 0xBD: "[", 0xDE: ")", 0xF0: "(", 0xFE: "+"}
_TEX_LETTERS = dict(enumerate("ΓΔΘΛΞΠΣΥΦΨΩαβγδεζηθικλμνξπρστυφχψωεϑϖϱςφ")) | {0x3A: ".", 0x3B: ",", 0x3D: "/", 0x40: "∂", 0x60: "ℓ"}
_TEX_BRACKETS = dict(enumerate(
    "()[]⌊⌋⌈⌉{}⟨⟩|‖/\\()()[]⌊⌋⌈⌉{}⟨⟩/\\()[]⌊⌋⌈⌉{}⟨⟩/\\/\\⎛⎞⎡⎤⎣⎦⎢⎥⎧⎫⎩⎭⎨⎬⎪⏐⎝⎠⎜⎟⟨⟩"
    "⨆⨆∮∮⨀⨀⨁⨁⨂⨂∑∏∫⋃⋂⨄⋀⋁∑∏∫⋃⋂⨄⋀⋁⨿⨿"
)) | {0x68 + index: sign for index, sign in enumerate("[]⌊⌋⌈⌉{}√√√√√")}
_TEX_CAPITALS = {name + "1": sign for name, sign in zip(
    ("Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Phi", "Psi", "Omega"), "ΓΔΘΛΞΠΣΦΨΩ")}


def _by_code(layout: dict[int, str]) -> dict[str, str]:
    """A layout by the characters, and by the names "C0", "C1" that a PDF gives to unknown glyphs."""
    return {chr(code): sign for code, sign in layout.items() if code != 0x20} | {f"C{code}": sign for code, sign in layout.items()}


# Names of glyphs that are not in the standard list: those of Mathematical Pi, and of tall signs.
_GLYPHS = {f"H{number}": sign for number, sign in _MATH_PI_NUMBERS.items()} | {
    "equals": "=", "bardbl": "‖", "parenleft": "(", "parenright": ")", "bracketleft": "[", "bracketright": "]", "braceleft": "{",
    "braceright": "}", "summation": "∑", "product": "∏", "integral": "∫", "radical": "√",
}
# Above the letters these two fonts of Symbol name the glyphs after the standard encoding of PostScript.
_SYMBOL_BY_NAME = {key: sign for key, sign in _by_code(SYMBOL_SIGNS).items() if len(key) > 1 or key < "\x7f"} | _pairs(
    "¢′£≤¥∞§♣«↔‹←›↑ﬁ→ﬂ↓–±†″‡≥·×¶∂‚÷„≠”≡»≈´ℜ—∠Æ⟨ª©º⎣æ⟩")
_PUBLISHERS_FONTS: dict[str, dict[str, str]] = {
    **dict.fromkeys(("AdvP3F4C13", "AdvOT3f84ef53", "AdvGreek", "AdvGreekB", "AdvGreekM", "AdvOT2f02755f", "AdvOT94be8fa4",
                     "AdvP3E2F88", "AdvP49A570", "AdvP4A5FDB", "AdvP43B38B", "AdvP4BCB5F", "AdvPS3D85E2", "AdvPS4BD310",
                     "AdvPSGRTB", "AdvPSGRTI", "AdvPSGRTU", "AdvPSMP11", "AdvPi2"), _GREEK),
    "AdvPS3F4C13": _GREEK | _pairs("UΩJΨ"), "AdvPS4721B4": _GREEK | _pairs("qθ"), "AdvPi1": _GREEK | _pairs("*∼+±4>8°OΩ"),
    "AdvP3EAA99": _pairs("DΔVΩWΦaαbβcγmμ"),
    **dict.fromkeys(("AdvPSMP10", "AdvPSMP12", "AdvPSMP13"), _GREEK_IN_ORDER),
    **dict.fromkeys(("AdvP414BFB", "AdvP488DBB", "AdvP80675", "AdvP586B", "AdvPS586B", "AdvP7DA6", "AdvPS7DA6", "AdvP7DED",
                     "AdvPS7DED", "AdvPSUnvGMP", "AdvOT463cc31e", "AdvPS3D56D5", "AdvOT8817665d", "AdvMathPi1"), _MATH_PI),
    **dict.fromkeys(("MathematicalPiOne", "MathematicalPiFour", "UniversalGreekwithMathP"),
                    _MATH_PI | {chr(0xE000 + ord(key)): sign for key, sign in _MATH_PI.items() if key < "\x7f"}
                    | {"\ue0ab": "ε"}),
    "MathematicalPiFive": _pairs("z∼\ue07a∼"),
    **dict.fromkeys(("AdvP4C4E74", "AdvMacMthSy", "AdvMacMthSyN", "AdvMTSY", "AdvMathSymb"), _by_code(_TEX_SIGNS)),
    "TeXCMMathsSymbols": _by_code(_TEX_SIGNS) | _pairs("’≃(())++=="),
    **dict.fromkeys(("AdvP4C4E51", "TeXCMMathsItalic"), _by_code(_TEX_LETTERS)),
    **dict.fromkeys(("AdvP4C4E59", "AdvP4C4E5E", "AdvMTRM"), _by_code(_TEX_TEXT)),
    **dict.fromkeys(("AdvP4C4E46", "CMEX", "MTEX", "BLEX", "Pxex", "TeXCMMathsExtensio"), _by_code(_TEX_BRACKETS) | {"ﬃ": ""}),
    "MTMI": _TEX_CAPITALS, **dict.fromkeys(("RMTMI", "RMTMIB", "RBLMI"), _TEX_CAPITALS | _pairs("ŴΓ2Θ6Σ8Φ9Ψ\x7fΩ")),
    **dict.fromkeys(("AdvPSSym", "AdvP697C", "AdvSymbol"), _SYMBOL_BY_NAME),
    "AdvT001": {"C213": "®", "C223": "©"}, "AdvPSMP1": {f"C{208 + index}": sign for index, sign in enumerate("–—“”‘’")},
    "AdvP4C9543": _by_code(_TEX_SIGNS) | _pairs("0′C+D=£×§±»∼"),
    "AdvPS44A44B": _pairs("$·G±d—e–"), "AdvPS3FDD77": _pairs("Z=w∼z≈"), "AdvPS4731B1": _pairs("%≤N∞R≥"), "AdvP7DB7": _pairs(",∼<≈"),
    "AdvElsent2": _pairs("w†y§"), "AdvElsent3": _pairs("s®t™"), "AdvElsent4": _pairs("o<p≤"), "AdvElsent5": _pairs("1°X≥Z≥b≫"),
    "AdvElsent7": _pairs("B∼E≈"), "AdvElsent8": _pairs("7±"), "AdvP0004": _pairs("B“"), "AdvP0005": _pairs("^”"),
    "AdvP44E6F4": _pairs("u°"), "AdvPS586D": _pairs("w®"), "AdvPSMP4": _pairs("\\<"), "AdvPSMPi6": _pairs("d•m▴"),
    "AdvPSZap": _pairs("4✓"), "AdvPED0017": _pairs("3✓"), "AdvZapDing": _pairs("\x13✓"), "AdvUNVNC": _pairs("U✓"),
    "AdvPi3": _pairs("#©"), "AdvTA42": _pairs("&©"), "AdvTirsymb": _pairs("-−9×B≤"), "AdvOTae9706ee": _pairs("\x0f•"),
    "PIchars3": _pairs("1®"), "TapSymbol": _pairs("0−=′"), "OurOwnCJS": _pairs("Œ▴‚▵E○F●f■"), "wasy10": _pairs("#○"),
    "MinionMathSymbols": _pairs("\x88="), "LucidaSansUnicode22": {"223c": "∼", "221e": "∞", "2264": "≤", "2265": "≥"},
    "STIXNonUnicodeRegular": {"uniE0C8": "=", "uniE0D5": "—"}, "e0": _pairs("\ue0d5—") | {"\ue09d": "ft"},
    "e1": {"\ue103": "fi", "\ue104": "fl"},
    "MathPackEleven": {"afii9825": "α", "afii9826": "β", "afii9839": "μ", "afii9797": "Δ"},
    # The numbers of the glyphs in Calibri, also taken for characters: "acƟvity", "wriƩen", "aŌer".
    "Calibri": {key: letters for number, letters in zip(
        (415, 425, 332, 302, 327, 299, 312, 427), ("ti", "tt", "ft", "fi", "fl", "ff", "ffi", "tti")) for key in (chr(number), f"g{number}")},
}


def font_signs(font: str | None) -> dict[int, str]:
    name = (font or "").rsplit("+", 1)[-1].replace(" ", "").replace("-", "").casefold()
    if name in {"symbol", "symbolmt", "euclidsymbol", "symbolgreek", "symbolgreekbold"}:
        return SYMBOL_SIGNS
    return WINGDINGS_SIGNS if name in {"wingdings", "wingdingsregular"} else {}


def shown_signs(text: str, font: str | None, codes: Any = range(0x20, 0x100)) -> str:
    """What the reader of the page sees for *text* in *font*.

    A private character always stands for its sign; an ordinary one only when its
    code is in *codes*.
    """
    signs = font_signs(font)
    if not signs:
        return text

    def shown(character: str) -> str:
        code = ord(character)
        if 0xF020 <= code <= 0xF0FF:
            return signs.get(code - 0xF000, character)
        return signs.get(code, character) if code in codes else character

    return "".join(map(shown, text))


# "10" with a raised "6" is a million and not 106. A raised piece is marked while the
# text is put together, because it can come in several runs ("-", "7").
_RAISED, _LEVEL = "\ufdd0", "\ufdd1"
_RAISED_PIECE = re.compile(f"([0-9]?)((?:{_RAISED}[^{_RAISED}{_LEVEL}]*{_LEVEL})+)(C?)")
_EXPONENT = re.compile(r"[-−–+]?(?:[0-9]{1,3}(?:\.[0-9]+)?|[A-Za-z]|[0-9A-Za-zΑ-Ωα-ω.()Δ]+(?:\s*[-−–+/·×]\s*[0-9A-Za-zΑ-Ωα-ω.()Δ]+)+)")
_SMALL = str.maketrans("0123456789+-−–()nixy", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁻⁽⁾ⁿⁱˣʸ")
# The pieces of tall brackets have no other place than these private characters.
_BRACKET_PIECES = {0xF8E5 + index: sign for index, sign in enumerate("‾⏐⎯®©™⎛⎜⎝⎡⎢⎣⎧⎨⎩⎪⎮⎞⎟⎠⎤⎥⎦⎫⎬⎭")}


def raised(text: str) -> str:
    return _RAISED + text + _LEVEL if text.strip() else text


def with_exponents(text: str) -> str:
    """Write an exponent as one; a charge, a unit or a note mark stays as it is."""

    def shown(match: re.Match[str]) -> str:
        base, piece, after = match[1], re.sub(f"[{_RAISED}{_LEVEL}]", "", match[2]), match[3]
        value = piece.strip()
        if base and after and value in {"o", "O", "0", "○", "。"}:
            return f"{base}°C"
        if not base or not _EXPONENT.fullmatch(value):
            return base + piece + after
        small = value.translate(_SMALL)
        if any(character.isascii() or character in "−–" for character in small):
            small = f"^({value})"
        return base + small + after

    return _RAISED_PIECE.sub(shown, text) if _RAISED in text else text


# What one character of a PDF is in plain words: a ligature is its letters, "𝑉" is a V in
# italics, "µ" is the Greek letter; a control character is one of the marks that a program
# for page layout leaves for itself.
_PLAIN_SIGNS = {
    **{0xFB00 + index: letters for index, letters in enumerate(("ff", "fi", "fl", "ffi", "ffl", "st", "st"))},
    **{code: unicodedata.normalize("NFKC", chr(code)) for code in (0xB5, 0x210E, 0x2126, 0x212B, *range(0x1D400, 0x1D800))},
    **{code: None for code in (*range(0x20), *range(0x7F, 0xA0)) if code not in {0x09, 0x0A, 0x0D}}, **_BRACKET_PIECES,
}
# Small rings that stand for degrees: "37 ◦C", "60˚", "(ºC)"; but "2 ˚A" is an Å.
_DEGREES = re.compile(r"(?:(?<=\d)|(?<=\d ))[◦˚](?! ?A)|(?<![^\W\d_])[◦˚º](?= ?[CF]\b)")
# The line above a square root is a row of pieces, and each of them says "ffi".
_ROOF = re.compile("(?:ffi|ﬃ){2,}")
# There is no Latin letter in the font Symbol, whatever the text of a PDF says.
_SYMBOL_LETTERS = frozenset(map(ord, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")) | frozenset(range(0xC0, 0x100)) - {0xD7, 0xF7}


def _glyph_names(page: Any, font: str) -> dict[str, str]:
    """The names of the glyphs of a font, by the characters that the text of the page gives for them."""
    names: dict[str, set[str]] = {}
    for xref, _, _, name, *_ in page.get_fonts(full=True):
        # A font that is written into the page itself has no number, so its names cannot be asked
        # for. The library knows no more than 31 characters of the name of a font.
        if not xref or name[:31].rsplit("+", 1)[-1] != font:
            continue
        kind, listed = page.parent.xref_get_key(xref, "Encoding/Differences")
        if kind == "xref":
            listed = page.parent.xref_object(int(listed.split()[0]))
        code = 0
        for glyph, number in re.findall(r"/([^\s/\[\]<>()]+)|(\d{1,9})", listed):
            if number:
                code = int(number)
            elif code < 0x100:
                names.setdefault(chr(code), set()).add(glyph)
                code += 1
    return {character: glyphs.pop() for character, glyphs in names.items() if len(glyphs) == 1}


def _sign_of_glyph(glyph: str, layout: dict[str, str], symbols: dict[int, str]) -> str:
    """What a glyph shows by a name that no other program knows: "H9262" is a μ, "C109" is the letter m."""
    if len(glyph) < 2:
        return ""
    number = re.fullmatch(r"([Cg])(\d{1,3})", glyph)
    if glyph in layout or not number:
        return layout.get(glyph) or _GLYPHS.get(re.sub(r"(?i:big+|text|display)$", "", glyph), "")
    code = int(number[2])
    if number[1] == "g":  # The place of the glyph in the file of the font.
        return symbols.get(code + 29 if code < 97 else code + 63, "")
    return layout.get(chr(code), chr(code)) if 0x20 < code < 0x7F else ""


def _layout_of(font: str) -> dict[str, str]:
    """What the characters and the names of the glyphs stand for in the font of a publisher."""
    family = re.sub(r"^[A-Z][a-z]{5}(?=Adv|TeX)", "", font.rsplit("+", 1)[-1])
    family = re.sub(r"[-_ ]", "", family.split(".", 1)[0].split(",", 1)[0])
    known = re.match(r"Calibri|CMEX|MTEX|TeXCMMathsExtensio|MathematicalPi(?:One|Four|Five)", family)
    return _PUBLISHERS_FONTS.get(known[0] if known else family, {})


@functools.lru_cache(maxsize=1)
def copied_signs() -> dict[str, frozenset[str]]:
    """What a page can show for a character that a browser copies from it: "m" is an m or a μ."""
    signs: dict[str, set[str]] = {ring: {"°"} for ring in "◦˚º"}
    for layout in (*_PUBLISHERS_FONTS.values(), _by_code(SYMBOL_SIGNS), _by_code(WINGDINGS_SIGNS)):
        for character, sign in layout.items():
            if len(character) == 1 and sign:
                signs.setdefault(character, set()).add(sign)
    return {character: frozenset(shown - {character}) for character, shown in signs.items()}


def _signs_of_font(page: Any, font: str, characters: set[str]) -> dict[str, str]:
    """What the reader of a page sees for these characters of a font, where it is something else."""
    import pymupdf

    layout, symbols = _layout_of(font), font_signs(font)
    codes = _SYMBOL_LETTERS if symbols is SYMBOL_SIGNS else range(0x20, 0x100)
    signs = {character: layout[character] if character in layout else shown_signs(character, font, codes) for character in characters}
    if "Math" in font:  # Only half of the number of a letter in a formula: U+D6FC for U+1D6FC, an italic α.
        signs |= {character: unicodedata.normalize("NFKC", chr(0x10000 + ord(character)))
                  for character in characters if "\ud400" <= character < "\ud800"}
    unknown = {character for character in characters if character < " " or "\x7f" <= character < "\xa0" or character == "\ufffd"}
    if symbols or layout or unknown:
        names = _glyph_names(page, font)
        # Where the numbering of the glyphs begins with 1, no character is what it seems to be.
        for character in characters if symbols or layout or "\x01" in names else unknown:
            sign = _sign_of_glyph(names.get(character, ""), layout, symbols)
            if not sign and character in unknown:
                sign = chr(pymupdf.glyph_name_to_unicode(names.get(character, "")) or 0)
            if sign and sign.isprintable() and sign != "\ufffd":
                signs[character] = sign
    return {character: sign for character, sign in signs.items() if sign != character}


def signs_of_page(page: Any, spans: list[dict[str, Any]]) -> tuple[dict[int, Any], bool]:
    """Write the signs of special fonts into the spans of a page.

    Returns what stands for a character wherever it is on the page, and whether
    that is not enough: an "m" is a μ in one font only.
    """
    everywhere: dict[int, Any] = dict(_PLAIN_SIGNS)
    fonts: dict[str, set[str]] = {}
    for span in spans:
        fonts.setdefault(span["font"], set()).update(span["text"])
    own = {font: _signs_of_font(page, font, characters) for font, characters in fonts.items()}
    in_one_font = False
    for font, signs in own.items():
        for character, sign in signs.items():
            private = 0xE000 <= ord(character) < 0xF900 and all(other.get(character, sign) == sign for other in own.values())
            if private:
                everywhere[ord(character)] = sign
            in_one_font = in_one_font or not private
    for span in spans:
        signs = own[span["font"]]
        text = "".join(signs.get(character, character) for character in _ROOF.sub("", span["text"])).translate(everywhere)
        span["text"] = text.replace("\t", " ").replace("\n", "").replace("\r", "")
    return everywhere, in_one_font


def _exponents(spans: list[dict[str, Any]]) -> list[tuple[str, str, str, str]]:
    """The raised pieces behind a number: the words before, as written, the words after, as seen."""
    import pymupdf

    result = []
    for index in range(1, len(spans)):
        base, piece = spans[index - 1], spans[index]
        if not (piece["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT and base["text"][-1:].isdigit()
                and piece["size"] < 0.9 * base["size"] and piece["bbox"][0] - base["bbox"][2] < 0.3 * base["size"]):
            continue
        written, end = piece["text"], index + 1
        # The minus of 10⁻⁶ often comes from another font than the 6.
        if written.strip() in {"-", "−", "–"} and end < len(spans) and spans[end]["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT:
            written, end = written + spans[end]["text"], end + 1
        before, after = ("".join(span["text"] for span in part) for part in (spans[:index], spans[end:]))
        shown = with_exponents(before[-1] + raised(written) + after[:1])[1:]
        shown = shown[:-1] if after else shown
        # A longer form would no longer be the words that a learner copies from the page.
        if shown != written and len(shown) == len(written):
            result.append((before[-32:], written, after[:16], shown))
    return result


class PageLine(NamedTuple):
    """One line of a PDF page: its place when it is held upright, and its box on the page."""
    text: str
    left: float
    top: float
    right: float
    bottom: float
    size: float
    turn: int
    box: tuple[float, float, float, float]


class PageRow(NamedTuple):
    """Lines that stand beside each other: the cells of a table, or the words of a justified line."""
    left: float
    top: float
    right: float
    bottom: float
    cells: list[PageLine]

    @property
    def phrases(self) -> list[str]:
        """What stands together in the row; only a wide space parts two cells of a table."""
        found = [self.cells[0].text]
        for before, cell in zip(self.cells, self.cells[1:]):
            if cell.left - before.right < 1.5 * before.size:
                found[-1] += " " + cell.text
            else:
                found.append(cell.text)
        return found

    @property
    def says_something(self) -> bool:
        """Four words, or eight Chinese characters: part of a sentence rather than a label or a number."""
        return any(len(re.findall(r"[^\W\d_]{2,}", text)) >= 4
                   or len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", text)) >= 8 for text in self.phrases)


_LIST_NUMBER = re.compile(r"\W*(?:\d{1,3}(?:\.\d{1,3})*)?\W*")


def held_upright(box: Any, turn: int) -> tuple[float, float, float, float]:
    """The box of a text that runs ``turn`` quarters to the left, after its page was turned back."""
    left, top, right, bottom = box
    return ((left, top, right, bottom), (-bottom, left, -top, right),
            (-right, -bottom, -left, -top), (top, -right, bottom, -left))[turn]


def _page_row(cells: list[PageLine]) -> PageRow:
    return PageRow(min(cell.left for cell in cells), min(cell.top for cell in cells),
                   max(cell.right for cell in cells), max(cell.bottom for cell in cells), cells)


def _at_one_height(one: PageLine, other: PageLine) -> bool:
    shared = min(one.bottom, other.bottom) - max(one.top, other.top)
    return shared >= 0.5 * min(one.bottom - one.top, other.bottom - other.top) > 0


def page_runs(blocks: list[dict[str, Any]]) -> tuple[list[list[PageRow]], int]:
    """The rows of a page as they were written, cut where the writing goes back up, and how the page is turned.

    A column is one run, and so is a cell of a table over several lines.
    """
    written = [("".join(span["text"] for span in line["spans"]).strip(), line)
               for block in blocks for line in block.get("lines", ())]
    lines = [(text, line["bbox"], max(span["size"] for span in line["spans"]),
              round(math.atan2(-line["dir"][1], line["dir"][0]) / (math.pi / 2)) % 4) for text, line in written if text]
    letters: Counter[int] = Counter()
    for text, _, _, turn in lines:
        letters[turn] += len(text)
    most = max(letters, key=lambda turn: letters[turn], default=0)
    rows: list[list[PageLine]] = []
    for text, box, size, turn in lines:
        line = PageLine(text, *held_upright(box, turn), size, turn, held_upright(box, most))
        before = rows[-1][-1] if rows else None
        if before and before.turn == turn and _at_one_height(before, line) and line.left >= before.right - 0.3 * size:
            rows[-1].append(line)
        else:
            rows.append([line])
    runs: list[list[PageRow]] = []
    for row in map(_page_row, rows):
        last = runs[-1][-3:] if runs else []
        if (last and last[-1].cells[0].turn == row.cells[0].turn
                and row.top > last[-1].top and row.top + row.bottom > last[-1].top + last[-1].bottom
                and row.left < max(item.right for item in last) and row.right > min(item.left for item in last)):
            runs[-1].append(row)
        else:
            runs.append([row])
    return runs, most


def _cells_over_lines(runs: list[list[PageRow]]) -> set[int]:
    """The runs that go on with a table whose cells take several lines each.

    Its rows show the same places again and again; the columns of a text are
    passed only once, or they are long.
    """
    bands: list[list[int]] = []
    for number, run in enumerate(runs):
        before = runs[number - 1] if bands else None
        if (before and run[0].cells[0].turn == before[0].cells[0].turn and run[0].left >= max(row.right for row in before) - 1
                and _at_one_height(before[0].cells[0], run[0].cells[0])):
            bands[-1].append(number)
        else:
            bands.append([number])
    found: set[int] = set()
    for upper, lower in zip(bands, bands[1:]):
        if (len(upper) == len(lower) >= 2 and runs[lower[0]][0].top > runs[upper[0]][0].top
                and all(len(runs[number]) <= 8 for number in upper + lower)
                and all(abs(runs[one][0].left - runs[other][0].left) < 3 for one, other in zip(upper, lower))):
            found.update(range(upper[0] + 1, lower[-1] + 1))
    return found


def _goes_on(rows: list[PageRow], first: PageRow) -> bool:
    """Whether a run begins beside a row of the table that was written just before it."""
    def cells(row: PageRow) -> int:
        phrases = row.phrases
        return len(phrases) - (len(phrases) > 1 and bool(_LIST_NUMBER.fullmatch(phrases[0])))

    return any(row.right <= first.left + 1 and _at_one_height(row.cells[-1], first.cells[0])
               and cells(row) + cells(first) > 2 for row in rows)


def page_parts(runs: list[list[PageRow]]) -> list[list[list[PageRow]]]:
    """The runs of a page that belong together, in the order in which they were written.

    The cells of a table are one part, to be laid out in rows again, and so are
    the labels of a drawing. The columns of a text stay apart.
    """
    table_cells = _cells_over_lines(runs)
    parts: list[list[list[PageRow]]] = []
    table = labels = False
    for number, run in enumerate(runs):
        only_labels = not any(row.says_something for row in run)
        if parts and parts[-1][-1][0].cells[0].turn == run[0].cells[0].turn:
            near = [row for part in parts[-1][-3:] for row in part[-8:]]
            goes_on = number in table_cells or _goes_on(near, run[0])
            next_row = table and run[0].top > max(row.top for row in near) and len(run[0].phrases) > 1
            if goes_on or next_row or labels and only_labels:
                parts[-1].append(run)
                table, labels = table or goes_on, labels and only_labels
                continue
        parts.append([run])
        table, labels = False, only_labels
    return parts


def _torn(run: list[PageRow], other: list[PageRow]) -> bool:
    """Whether reading the page row by row would put ``other`` between the lines of a text."""
    boxes = [(cell.box, row.says_something) for row in other for cell in row.cells]
    if (max(box[3] for box, _ in boxes) - min(box[1] for box, _ in boxes) < 1.5 * (run[0].bottom - run[0].top)
            or all(re.fullmatch(r"\d+", cell.text) for row in other for cell in row.cells)):
        return False  # a single line, or the numbers beside the lines of a manuscript
    found = texts = 0
    for row in run:
        if not row.says_something:
            continue
        left, top, right, bottom = (pick(cell.box[side] for cell in row.cells) for side, pick in enumerate((min, min, max, max)))
        beside = [text for box, text in boxes if (right <= box[0] + 1 or box[2] <= left + 1)
                  and min(bottom, box[3]) - max(top, box[1]) >= 0.2 * min(bottom - top, box[3] - box[1])]
        found += bool(beside)
        texts += any(beside)
    return found >= 3 or texts >= 2


def _by_place(runs: list[list[PageRow]]) -> list[PageRow]:
    """The rows of several runs together, as they stand on the page."""
    return _visual_rows([cell for run in runs for row in run for cell in row.cells])


def _visual_rows(cells: list[PageLine]) -> list[PageRow]:
    rows: list[list[PageLine]] = []
    for line in sorted(cells, key=lambda cell: cell.top + cell.bottom):
        for row in reversed(rows[-3:]):
            if _at_one_height(row[0], line) and all(line.left >= cell.right - 1 or line.right <= cell.left + 1 for cell in row):
                row.append(line)
                break
        else:
            rows.append([line])
    return [_page_row(sorted(row, key=lambda cell: cell.left)) for row in rows]


def _visual_parts(runs: list[list[PageRow]], turn: int) -> list[list[list[PageRow]]] | None:
    """Recover the layout when the order of PDF drawing commands is unreliable."""
    cells = [cell for run in runs for row in run for cell in row.cells]
    if not cells or any(cell.turn != turn for cell in cells):
        return None
    # Run boundaries cut through the first and last column of some sideways
    # tables. Require repeated, aligned cells before joining across those cuts.
    if turn:
        rows = _visual_rows(cells)
        grid = [row for row in rows if len(row.phrases) >= 3 and not row.says_something]
        if len(grid) >= 3 and len(grid) * 2 >= len(rows):
            return [[rows]]

    # Two sustained left margins of prose on opposite sides of a clear gutter.
    # Short numeric cells, line numbers and equation labels cannot start a column.
    prose = [cell for cell in cells if cell.right - cell.left >= 7 * cell.size
             and _page_row([cell]).says_something]
    if len(prose) < 6:
        return None
    # A short label and two long cells look like two columns of prose.
    # Leave repeated bands of multi-line cells to the table reader.
    if _cells_over_lines(runs):
        return None
    em = statistics.median(cell.size for cell in prose)
    margins: list[list[PageLine]] = []
    for cell in sorted(prose, key=lambda c: c.left):
        if not margins or cell.left - margins[-1][0].left > 1.5 * em:
            margins.append([])
        margins[-1].append(cell)
    columns = [[c for c in group if c.size <= 1.35 * em] for group in margins]
    columns = [group for group in columns if len(group) >= 3]
    if len(columns) != 2:
        return None
    left, right = columns
    start = min(c.left for c in right)
    left = [c for c in left if c.right < start - 0.5 * em]
    if len(left) < 3 or start - min(c.left for c in left) < 9 * em:
        return None
    top = max(min(c.top for c in group) for group in (left, right))
    bottom = min(max(c.bottom for c in group) for group in (left, right))
    if any(sum(c.bottom >= top and c.top <= bottom for c in group) < 3 for group in (left, right)):
        return None
    gutter = (max(c.right for c in left) + start) / 2
    # Include a heading and short final lines. Keep full-width material above
    # and below the body (abstract, table, footnotes) in its own visual rows.
    first = min(c.top for c in left + right if c.bottom >= top - 2 * em) - 2 * em
    last = max(c.bottom for c in left + right if c.top <= bottom + 2 * em) + 2 * em
    regions: list[list[PageLine]] = [[], [], [], []]
    for cell in cells:
        middle = (cell.top + cell.bottom) / 2
        if middle < first:
            region = 0
        elif middle > last:
            region = 3
        elif cell.right <= gutter:
            region = 1
        elif cell.left >= gutter:
            region = 2
        else:
            return None
        regions[region].append(cell)
    body = [_visual_rows(region) for region in regions[1:3]]
    if any(sum(len(row.phrases) >= 2 and not _LIST_NUMBER.fullmatch(row.phrases[0])
               for row in side) >= 3 for side in body):
        return None
    return [[part] for part in (_visual_rows(regions[0]), *body, _visual_rows(regions[3])) if part]


def _laid_out(rows: list[PageRow]) -> str:
    """The rows of one part as text; the cells of a table stand below each other."""
    edge = min(row.left for row in rows)
    letter = statistics.median(sum(cell.right - cell.left for cell in row.cells) / sum(len(cell.text) for cell in row.cells)
                               for row in rows) or 1.0
    written: list[str] = []
    for before, row in zip([None, *rows], rows):
        text = ""
        for last, cell in zip([None, *row.cells], row.cells):
            if last and cell.left - last.right < 1.5 * last.size:
                text += " " * max(1, round((cell.left - last.right) / letter))
            else:
                text = text.ljust(max(round((cell.left - edge) / letter), len(text) + 2 if last else 0))
            text += cell.text
        if before and row.top - before.bottom > 0.5 * (row.bottom - row.top):
            written.append("")
        written.append(text)
    return "\n".join(written)


def _as_written(parts: list[list[list[PageRow]]]) -> str:
    """The parts of a page one after the other; the order of a paper goes down one column, then down the next."""
    text = ""
    for part in parts:
        if text:
            # A sentence often goes on in the next column.
            text += "\n" if re.search(r"[\w,\-\u00ad，、]$", text) else "\n\n"
        text += _laid_out(part[0] if len(part) == 1 else _by_place(part))
    return text


def words_of_page(page: Any) -> str:
    """The words and signs of a page for a search through a whole book; only a font for signs makes it slower."""
    if any(_layout_of(font[3][:31]) or font_signs(font[3]) for font in page.get_fonts()):
        return page_text(page, sort=False)
    return (page.get_text("text") or "").translate(_PLAIN_SIGNS)


def page_text(page: Any, *, sort: bool = True) -> str:
    """The text of a PDF page as it is seen, with its exponents and signs.

    The plain text layer says "106" for 10⁶ and gives the letters of the font
    Symbol as private characters. ``sort`` asks for the page row by row, so that
    a table keeps its rows. Where the page has two clear text columns, read
    down each one. Retain the written order as a fallback for ambiguous layouts.
    """
    import pymupdf

    layer = page.get_textpage(flags=pymupdf.TEXTFLAGS_TEXT)
    text = page.get_text("text", textpage=layer) or ""
    if not text.strip():
        return text
    blocks = page.get_text("dict", textpage=layer)["blocks"]
    signs, in_one_font = signs_of_page(page, [span for block in blocks for line in block.get("lines", ()) for span in line["spans"]])
    if not sort:
        text = text.translate(signs) if not in_one_font else "".join(
            "".join(span["text"] for span in line["spans"]) + "\n" for block in blocks for line in block.get("lines", ()))
    else:
        runs, turn = page_runs(blocks)
        visual = _visual_parts(runs, turn)
        parts = visual or page_parts(runs)
        apart = visual is not None or in_one_font or turn or any(
            _torn(run, other) for part in parts for beside in parts if beside is not part
            for run in part if any(row.says_something for row in run) for other in beside)
        if not apart:
            text = (page.get_text("text", sort=True, textpage=layer) or "").translate(signs)
            whole = "".join(text.split())
            apart = any("".join(cell.text.split()) not in whole for run in runs for row in run if row.says_something
                        for cell in row.cells)
        if apart:
            text = _as_written(parts)
    exponents: Counter[tuple[str, str, str, str]] = Counter()
    for block in blocks:
        for line in block.get("lines", ()):
            exponents.update(_exponents(line["spans"]))

    def words(part: str) -> str:
        return r"\s*".join(map(re.escape, "".join(part.split())))

    places = []
    for (before, written, after, shown), count in exponents.items():
        pattern = rf"{words(before)}({words(written)})(?=\s*{words(after)})"
        found = [match.span(1) for match in re.finditer(pattern, text)]
        # Where the same words also stand there with a plain number, it is not clear which is raised.
        if len(found) == count:
            places += [(*span, shown) for span in found]
    for start, end, shown in sorted(places, reverse=True):
        text = text[:start] + shown + text[end:]
    return _DEGREES.sub("°", _ROOF.sub("", text))


def office_xml(content: bytes) -> Any:
    from lxml import etree
    return etree.fromstring(content, parser=etree.XMLParser(resolve_entities=False, no_network=True))


def keep_one_version(root: Any) -> None:
    """Where Office wrote something twice, keep the version that can be read.

    PowerPoint keeps a text box with a formula as it is and, for older programs,
    as a picture; Word keeps every text box twice. The first made the whole box
    disappear, the second made its text appear twice.
    """
    readable = {f"{{{MATH_NS}}}t", f"{{{DRAWING_NS}}}t", f"{{{WORD_NS}}}t", f"{{{DRAWING_NS}}}blip",
                f"{{{CHART_NS}}}chart", f"{{{DIAGRAM_NS}}}relIds"}

    def says_something(branch: Any) -> bool:
        return any(not str(node.tag).endswith("}t") or (node.text or "").strip() for node in branch.iter(*readable))

    for alternate in list(root.iter(f"{{{COMPATIBILITY_NS}}}AlternateContent")):
        parent = alternate.getparent()
        if parent is None:
            continue
        choices = alternate.findall(f"{{{COMPATIBILITY_NS}}}Choice")
        fallback = alternate.find(f"{{{COMPATIBILITY_NS}}}Fallback")
        kept = next((choice for choice in choices if says_something(choice)), fallback)
        for child in list(kept if kept is not None else ()):
            alternate.addprevious(child)
        parent.remove(alternate)


def equation_text(node: Any, equations: list[dict[str, Any]]) -> str:
    equation = omml_equation(node)
    equations.append(equation)
    return "\\(" + equation["text"] + "\\)"


def word_sign(node: Any) -> str:
    """The sign that Word keeps as a font and a code; empty when it is unknown."""
    try:
        code = int(node.get(f"{{{WORD_NS}}}char") or "", 16)
    except ValueError:
        return ""
    signs = font_signs(node.get(f"{{{WORD_NS}}}font"))
    if signs:
        return signs.get(code & 0xFF, "")
    return chr(code) if 0x20 <= code < 0xD800 or 0xF900 <= code < 0xFFFE else ""


def word_content(element: Any, labels: dict[Any, str] | None = None) -> tuple[str, list[dict[str, Any]]]:
    equations: list[dict[str, Any]] = []

    def visit(node: Any) -> str:
        tag = str(node.tag)
        if tag == f"{{{MATH_NS}}}oMath":
            return equation_text(node, equations)
        if tag == f"{{{WORD_NS}}}t":
            return node.text or ""
        if tag in {f"{{{WORD_NS}}}br", f"{{{WORD_NS}}}cr"}:
            return "\n"
        if tag == f"{{{WORD_NS}}}tab":
            return "\t"
        if tag == f"{{{WORD_NS}}}noBreakHyphen":
            return "-"
        if tag == f"{{{WORD_NS}}}sym":
            return word_sign(node)
        if tag in {f"{{{WORD_NS}}}del", f"{{{WORD_NS}}}moveFrom", f"{{{WORD_NS}}}instrText", f"{{{WORD_NS}}}pPr"}:
            # Current visible content, never execute fields. The tab stops of a
            # paragraph have the same name as the tabs in its text.
            return ""
        text = "".join(visit(child) for child in node)
        if tag == f"{{{WORD_NS}}}r":
            properties = node.find(f"{{{WORD_NS}}}rPr")
            if properties is None:
                return text
            fonts = properties.find(f"{{{WORD_NS}}}rFonts")
            if fonts is not None:
                text = shown_signs(text, fonts.get(f"{{{WORD_NS}}}ascii"))
            place, moved, size = (properties.find(f"{{{WORD_NS}}}{name}") for name in ("vertAlign", "position", "sz"))
            # LibreOffice writes some raised text as small letters that stand higher.
            higher = moved is not None and size is not None and re.fullmatch(r"\+?[1-9]\d*", moved.get(f"{{{WORD_NS}}}val") or "")
            return raised(text) if higher or place is not None and place.get(f"{{{WORD_NS}}}val") == "superscript" else text
        if tag != f"{{{WORD_NS}}}p":
            return text
        return (labels or {}).get(node, "") + text + "\n" if text.strip() else text + "\n"

    return with_exponents(visit(element).rstrip("\n")), equations


# Signs that a learner types beside an arrow; PowerPoint keeps the font of the arrow for them.
_ORDINARY_SIGNS = frozenset(map(ord, "°±µ·×÷"))
_SLIDE_NUMBERS = (("alphaLc", "lowerLetter"), ("alphaUc", "upperLetter"), ("romanLc", "lowerRoman"),
                  ("romanUc", "upperRoman"), ("circle", "decimalEnclosedCircle"), ("ea1", "chineseCounting"))


def slide_number(value: int, kind: str) -> str:
    """The number that PowerPoint shows for a paragraph of a numbered list."""
    style = next((style for start, style in _SLIDE_NUMBERS if kind.startswith(start)), "decimal")
    number = list_number(value, style)
    if kind.endswith("ParenBoth"):
        return f"({number}) "
    if kind.endswith("ParenR"):
        return f"{number}) "
    if kind.endswith("Period"):
        return number + ("、" if style == "chineseCounting" else ". ")
    return number + " "


def slide_content(element: Any) -> tuple[str, list[dict[str, Any]]]:
    """The text of a shape, a table cell or a diagram, a line for each paragraph."""
    equations: list[dict[str, Any]] = []
    lists: dict[int, tuple[str, int]] = {}

    def run(node: Any) -> str:
        text = "".join(item.text or "" for item in node.iter(f"{{{DRAWING_NS}}}t"))
        properties = node.find(f"{{{DRAWING_NS}}}rPr")
        if properties is None:
            return text
        latin, sign = (properties.find(f"{{{DRAWING_NS}}}{name}") for name in ("latin", "sym"))
        if latin is not None and font_signs(latin.get("typeface")):
            text = shown_signs(text, latin.get("typeface"))
        elif sign is not None:
            pieces = re.split("([" + "".join(map(chr, sorted(_ORDINARY_SIGNS))) + "])", text)
            text = "".join(piece if index % 2 else shown_signs(piece, sign.get("typeface"), range(0x80, 0x100))
                           for index, piece in enumerate(pieces))
        place = re.match(r"\+?([0-9]+)", properties.get("baseline") or "")
        return raised(text) if place and int(place[1]) else text

    def number(paragraph: Any) -> str:
        properties = paragraph.find(f"{{{DRAWING_NS}}}pPr")
        level = int(properties.get("lvl") or 0) if properties is not None else 0
        for deeper in [key for key in lists if key > level]:
            del lists[deeper]
        style = properties.find(f"{{{DRAWING_NS}}}buAutoNum") if properties is not None else None
        if style is None:
            lists.pop(level, None)
            return ""
        kind, first = style.get("type") or "arabicPeriod", int(style.get("startAt") or 1)
        key = f"{kind}:{first}"
        value = lists[level][1] + 1 if lists.get(level, ("", 0))[0] == key else first
        lists[level] = (key, value)
        return slide_number(value, kind)

    def visit(node: Any) -> str:
        tag = str(node.tag)
        if tag == f"{{{MATH_NS}}}oMath":
            return equation_text(node, equations)
        if tag in {f"{{{DRAWING_NS}}}r", f"{{{DRAWING_NS}}}fld"}:
            return run(node)
        if tag == f"{{{DRAWING_NS}}}br":
            return "\n"
        return "".join(visit(child) for child in node)

    lines = []
    for paragraph in element.iter(f"{{{DRAWING_NS}}}p"):
        text = visit(paragraph)
        # An empty line does not end a numbered list.
        lines.append(number(paragraph) + text if text.strip() else text)
    return with_exponents("\n".join(lines)), equations


def diagram_content(content: bytes) -> tuple[str, list[dict[str, Any]]]:
    """The words of a SmartArt diagram as a list that keeps what belongs to what."""
    root = office_xml(content)
    points = {point.get("modelId"): point for point in root.iter(f"{{{DIAGRAM_NS}}}pt")}
    children: dict[str, list[tuple[int, str]]] = {}
    for link in root.iter(f"{{{DIAGRAM_NS}}}cxn"):
        if (link.get("type") or "parOf") == "parOf":
            children.setdefault(link.get("srcId") or "", []).append((int(link.get("srcOrd") or 0), link.get("destId") or ""))
    equations: list[dict[str, Any]] = []
    lines: list[str] = []
    seen: set[str] = set()

    def add(identifier: str, depth: int) -> None:
        if identifier in seen or identifier not in points or depth > 32:
            return
        seen.add(identifier)
        body = points[identifier].find(f"{{{DIAGRAM_NS}}}t")
        text, found = slide_content(body) if body is not None else ("", [])
        equations.extend(found)
        if text.strip():
            lines.append("  " * depth + "- " + " ".join(text.split()))
        for _, child in sorted(children.get(identifier, ())):
            add(child, depth + 1 if text.strip() else depth)

    for identifier, point in points.items():
        if point.get("type") == "doc":
            add(identifier, 0)
    for identifier, point in points.items():
        if (point.get("type") or "node") in {"node", "asst"}:
            add(identifier, 0)
    return "\n".join(lines), equations


def chart_content(content: bytes) -> str:
    """The title and the numbers of a chart as a table."""
    root = office_xml(content)

    def words(node: Any) -> str:
        if node is None:
            return ""
        text = "".join(item.text or "" for item in node.iter(f"{{{DRAWING_NS}}}t"))
        return " ".join((text or "".join(item.text or "" for item in node.iter(f"{{{CHART_NS}}}v"))).split())

    def number(value: str) -> str:
        try:
            return format(float(value), ".12g")
        except ValueError:
            return value

    def points(node: Any) -> dict[int, str]:
        """Values by their place; the levels of a grouped axis are joined."""
        if node is None:
            return {}
        result: dict[int, str] = {}
        for level in list(node.iter(f"{{{CHART_NS}}}lvl")) or [node]:
            row = {int(point.get("idx") or 0): " ".join((point.findtext(f"{{{CHART_NS}}}v") or "").split())
                   for point in level.iter(f"{{{CHART_NS}}}pt")}
            if not result:
                result = row
                continue
            group = ""
            for index in sorted(result.keys() | row.keys()):
                group = row.get(index, group)
                result[index] = " ".join(filter(None, (group, result.get(index, ""))))
        return result

    def child(node: Any, *names: str) -> Any:
        return next((found for name in names if (found := node.find(f"{{{CHART_NS}}}{name}")) is not None), None)

    tables: list[tuple[dict[int, str], list[tuple[str, dict[int, str]]]]] = []
    for position, series in enumerate(root.iter(f"{{{CHART_NS}}}ser"), 1):
        labels = points(child(series, "cat", "xVal"))
        column = (words(child(series, "tx")) or f"Series {position}", points(child(series, "val", "yVal")))
        if tables and (tables[-1][0] == labels or not labels):
            tables[-1][1].append(column)
        else:
            tables.append((labels, [column]))
    title = words(root.find(f"{{{CHART_NS}}}chart/{{{CHART_NS}}}title"))
    axes = [name for axis in ("catAx", "dateAx", "valAx", "serAx")
            for node in root.iter(f"{{{CHART_NS}}}{axis}") if (name := words(child(node, "title")))]
    lines = [" ".join(filter(None, ("[Chart]", title, f"({'; '.join(axes)})" if axes else "")))]
    for labels, columns in tables:
        lines.append("\t".join(["", *(name for name, _ in columns)]))
        places = sorted(set(labels).union(*(values for _, values in columns)))
        for index in places[:MAX_CHART_ROWS]:
            lines.append("\t".join([number(labels.get(index, "")) or str(index + 1),
                                    *(number(values.get(index, "")) for _, values in columns)]))
        if len(places) > MAX_CHART_ROWS:
            lines.append(f"[{len(places) - MAX_CHART_ROWS} more rows of this chart are in the original document]")
    return "\n".join(lines) if len(lines) > 1 or title else ""


def drawn_content(element: Any, part: Any, kind: str) -> tuple[list[str], list[dict[str, Any]], list[str]]:
    """What the charts and diagrams in *element* say, their formulas and what could not be read."""
    texts: list[str] = []
    equations: list[dict[str, Any]] = []
    unread: list[str] = []
    for node in element.iter(f"{{{CHART_NS}}}chart", f"{{{DIAGRAM_NS}}}relIds"):
        name = "chart" if str(node.tag).endswith("}chart") else "diagram"
        relation = part.rels.get(node.get(f"{{{RELATION_NS}}}{'id' if name == 'chart' else 'dm'}") or "")
        text = ""
        try:
            if relation is not None and not relation.is_external:
                content = relation.target_part.blob
                if name == "chart":
                    text = chart_content(content)
                else:
                    text, found = diagram_content(content)
                    text = "[Diagram]\n" + text if text else ""
                    equations.extend(found)
        except ReaderError:
            raise
        except Exception:  # one damaged drawing must not close the whole document
            text = ""
        texts.append(text) if text else unread.append(f"{kind}_object_{name}")
    return texts, equations, unread


def cell_text(source: Any, value: Any) -> str:
    """A cell as the learner sees it, with its formula behind the value."""
    if source is None:
        return ""
    formula = source if isinstance(source, str) else getattr(source, "text", None)
    if isinstance(source, str):
        computed = source.startswith("=") and source != value
    else:
        computed = hasattr(source, "ref")
    if isinstance(value, float):
        value = format(value, ".15g")
    elif isinstance(value, datetime.datetime) and value.time() == datetime.time():
        value = value.date()
    if not computed:
        return str(value if value is not None else source)
    return " ".join(filter(None, ("" if value is None else str(value), f"({formula})" if formula and value is not None else formula)))


class ReaderError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


def fail(code: str, message: str) -> None:
    raise ReaderError(code, message)


def bounded_int(value: Any, default: int, low: int, high: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        fail("INVALID_REQUEST", "The reading range is invalid.")
    return value


def _filesystem_path(path: Path) -> Path:
    """Use Windows extended paths without changing public workspace identities.

    Generated outputs include workspace, session and turn directories. Their
    names can exceed MAX_PATH even when every individual name is valid. The
    bundled Python does not rely on the host's long-path registry policy.
    """
    if os.name != "nt":
        return path
    value = str(path)
    if value.startswith("\\\\?\\"):
        return path
    if value.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + value[2:])
    return Path("\\\\?\\" + value)


def leads_elsewhere(info: os.stat_result) -> bool:
    """Whether a folder entry stands for another place: a symbolic link or a junction.

    Windows marks more than these as reparse points. The files and folders that
    OneDrive keeps are what they seem, and some programs see the mark on them.
    The bit that Windows calls "name surrogate" tells the difference.
    """
    marked = getattr(info, "st_file_attributes", 0) & 0x400
    return stat.S_ISLNK(info.st_mode) or bool(marked and getattr(info, "st_reparse_tag", 0) & 0x20000000)


def _plain_ancestors(path: Path) -> None:
    for item in [path, *path.parents]:
        if leads_elsewhere(item.lstat()):
            fail("PATH_REPARSE_POINT", "Symbolic links and junctions are not read. Select the actual workspace directory.")


def _inside(child: Path, root: Path) -> bool:
    try:
        child.relative_to(root)
        return True
    except ValueError:
        return False


def _opened_windows_path(handle: Any) -> Path:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    fn = ctypes.windll.kernel32.GetFinalPathNameByHandleW
    fn.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    fn.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    size = fn(msvcrt.get_osfhandle(handle.fileno()), buffer, len(buffer), 0)
    if not size or size >= len(buffer):
        fail("PATH_UNVERIFIED", "The actual file location could not be verified.")
    name = buffer.value
    if name.startswith("\\\\?\\UNC\\"):
        name = "\\\\" + name[8:]
    elif name.startswith("\\\\?\\"):
        name = name[4:]
    return _filesystem_path(Path(name))


def source_bytes(request: dict[str, Any]) -> tuple[str, str, bytes, str]:
    root_raw, relative = request.get("root"), request.get("path")
    if not isinstance(root_raw, str) or not isinstance(relative, str) or not relative or len(relative) > 4096:
        fail("INVALID_REQUEST", "An authorized workspace and relative file path are required.")
    parts = PurePosixPath(relative.replace("\\", "/"))
    win = PureWindowsPath(relative)
    if parts.is_absolute() or win.is_absolute() or win.drive or ":" in relative or "\x00" in relative or ".." in parts.parts:
        fail("PATH_OUTSIDE_WORKSPACE", "The file must be inside the authorized workspace.")
    if any(piece.endswith((" ", ".")) for piece in parts.parts):
        fail("INVALID_PATH", "The file path contains an unsupported name.")
    root = Path(root_raw)
    if not root.is_absolute():
        fail("INVALID_REQUEST", "The workspace root must be an absolute path.")
    root = _filesystem_path(root)
    _plain_ancestors(root)
    root = root.resolve(strict=True)
    if not root.is_dir():
        fail("INVALID_WORKSPACE", "The workspace directory is unavailable.")
    candidate = root.joinpath(*parts.parts)
    _plain_ancestors(candidate)
    candidate = candidate.resolve(strict=True)
    if candidate == root or not _inside(candidate, root):
        fail("PATH_OUTSIDE_WORKSPACE", "The file must be inside the authorized workspace.")
    suffix = candidate.suffix.lower()
    if suffix in {".doc", ".ppt", ".xls"}:
        fail("CONVERSION_REQUIRED", "Save legacy Office binary documents as DOCX, PPTX, or XLSX before reading.")
    if suffix not in SUPPORTED_FORMATS:
        fail("UNSUPPORTED_FORMAT", "Supported formats are PDF, DOCX, PPTX, XLSX, Markdown, plain text, and common images.")
    with candidate.open("rb") as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode):
            fail("INVALID_FILE", "Select a regular document file.")
        limit = MAX_TEXT_BYTES if suffix in TEXT_FORMATS else MAX_ASSET_BYTES if suffix in IMAGE_FORMATS else MAX_FILE_BYTES
        if before.st_size > limit:
            fail("FILE_TOO_LARGE", "The document exceeds the local reading size limit. Split it.")
        if os.name == "nt" and _opened_windows_path(handle) != candidate:
            fail("PATH_CHANGED", "The file location changed. Select it again.")
        # Not up to the limit: Windows sets so much memory aside at once, and a
        # computer that cannot spare 512 MB would open no document at all.
        content = handle.read(before.st_size + 1)
        after = os.fstat(handle.fileno())
        _plain_ancestors(candidate)
        now = candidate.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns) or (after.st_ino, after.st_size, after.st_mtime_ns) != (now.st_ino, now.st_size, now.st_mtime_ns):
            fail("SOURCE_CHANGED", "The document changed during reading. Read it again.")
    if len(content) > limit:
        fail("FILE_TOO_LARGE", "The document exceeds the local reading size limit. Split it.")
    digest = hashlib.sha256(content).hexdigest()
    expected = request.get("document_sha256")
    if expected is not None and expected != digest:
        fail("SOURCE_CHANGED", "The document changed. Read the text again before opening its images.")
    return parts.as_posix(), suffix, content, digest


def validate_zip(content: bytes, suffix: str) -> None:
    if not content.startswith(b"PK\x03\x04"):
        fail("FORMAT_MISMATCH", "The file content does not match its extension.")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        members = archive.infolist()
        if len(members) > MAX_ZIP_MEMBERS:
            fail("ARCHIVE_LIMIT", "The document has too many internal entries. Split it.")
        names: set[str] = set()
        total = 0
        for info in members:
            path = PurePosixPath(info.filename)
            if info.filename in names or path.is_absolute() or ".." in path.parts or "\\" in info.filename or ":" in info.filename:
                fail("UNSAFE_ARCHIVE", "The document has an unsafe internal structure.")
            names.add(info.filename)
            total += info.file_size
            if info.flag_bits & 1 or stat.S_ISLNK(info.external_attr >> 16):
                fail("UNSAFE_ARCHIVE", "Encrypted Office documents or documents containing links are unsupported.")
            if info.file_size > MAX_ZIP_MEMBER or total > MAX_ZIP_EXPANDED or (info.file_size > 1024 * 1024 and info.file_size / max(1, info.compress_size) > MAX_ZIP_RATIO):
                fail("ARCHIVE_LIMIT", "The expanded document size exceeds the safe reading limit.")
            if info.filename.endswith((".xml", ".rels")):
                xml = archive.read(info)
                # XML permits UTF-16/32 too; removing NULs catches their DTD
                # markers before any third-party parser sees the document.
                declaration_probe = xml.replace(b"\x00", b"").upper()
                if b"<!DOCTYPE" in declaration_probe or b"<!ENTITY" in declaration_probe:
                    fail("UNSAFE_ARCHIVE", "Documents containing external entities are unsupported.")
        if OFFICE_FORMATS[suffix] not in names or "[Content_Types].xml" not in names:
            fail("FORMAT_MISMATCH", "The file content does not match its Office extension.")


def unit(kind: str, text: str, locator: dict[str, Any], assets: list[dict[str, Any]] | None = None, **extra: Any) -> dict[str, Any]:
    if len(text) > MAX_UNIT_CHARS:
        fail("DOCUMENT_LIMIT", "A page or paragraph is too long. Split the document.")
    return {"kind": kind, "text": text, "locator": locator, "assets": assets or [], "extraction": "text", **extra}


def asset_metadata(asset_id: str, locator: dict[str, Any]) -> dict[str, Any]:
    return {"id": asset_id, "mime_type": "image/png", "locator": locator}


#: Left, top, right and bottom of something on a page, in points.
Box = tuple[float, float, float, float]


class PageLook:
    """Tells the pages of a PDF whose text says everything from those that must be seen.

    Almost every typeset page has drawings: a rule below its title, a tinted box,
    the shapes of a slide design. Counted as pictures, they gave a lecture without
    a single figure "104 pictures that were not looked at", and sixteen of its
    plain pages went to the model as images.

    Figures, tables and fractions do have to be seen: the text layer has their
    words, but not how they belong together. So does a page that leaves a doubt.
    """

    def __init__(self, pdf: Any):
        self.pdf = pdf
        self._design: set[tuple] | None = None

    def needed(self, page: Any) -> bool:
        for image in page.get_image_info():
            left, top, right, bottom = image["bbox"]
            if min(right - left, bottom - top) >= 10 and self._image_key(image) not in self.design:
                return True
        boxes: list[Box] = []
        lines: list[Box] = []
        for path in page.get_drawings():
            unseen = path.get("fill") is None and path.get("color") is None
            if unseen or not path["items"] or self._path_key(path) in self.design:
                continue
            parts = self._boxes_and_lines(path)
            if parts is None:
                return True
            boxes += parts[0]
            lines += parts[1]
        if not boxes and not lines:
            return False
        words = [word[:4] for word in page.get_text("words")]
        # A page-wide box is the paper, and one that ends within a line of text marks words.
        most = 0.85 * page.rect.width * page.rect.height
        boxes = [box for box in boxes if (box[2] - box[0]) * (box[3] - box[1]) < most and not self._marks(box, words)]
        return self._is_table(boxes, lines) or self._has_bars(boxes, words) or self._has_fraction(lines, words)

    @property
    def design(self) -> set[tuple]:
        """What most pages have at the same place: a logo, a band, the line above the page number."""
        if self._design is None:
            count = len(self.pdf)
            looked = min(count, SCAN_SAMPLE_PAGES)
            seen: Counter[tuple] = Counter()
            for number in range(looked if looked >= 3 else 0):
                page = self.pdf[(2 * number + 1) * count // (2 * looked)]
                seen.update({*map(self._image_key, page.get_image_info()), *map(self._path_key, page.get_drawings())})
            self._design = {key for key, pages in seen.items() if pages >= max(3, 0.6 * looked)}
        return self._design

    @staticmethod
    def _image_key(image: dict[str, Any]) -> tuple:
        return (image["width"], image["height"], image["size"], *(round(edge / 2) for edge in image["bbox"]))

    @staticmethod
    def _path_key(path: dict[str, Any]) -> tuple:
        kinds = "".join(item[0][0] for item in path["items"][:20])
        return (kinds, len(path["items"]), *(round(edge / 2) for edge in path["rect"]))

    @staticmethod
    def _boxes_and_lines(path: dict[str, Any]) -> tuple[list[Box], list[Box]] | None:
        """The boxes and the level or upright lines of a path; None when it draws something else."""
        left, top, right, bottom = path["rect"]
        width, height = right - left, bottom - top
        first, last = path["items"][0], path["items"][-1]
        closed = path["type"] != "s" or path.get("closePath") or first[0] in "lc" and last[0] in "lc" and abs(last[-1] - first[1]) <= 1

        def on_edge(point: Any, room: float = 1) -> bool:
            return min(abs(point[0] - left), abs(point[0] - right), abs(point[1] - top), abs(point[1] - bottom)) <= room

        boxes: list[Box] = []
        lines: list[Box] = []
        is_round, is_outline = True, True
        for kind, *points in path["items"]:
            if kind == "c":
                # Round corners and circles stay at the edge of their box, other curves cross it.
                if not closed or not all(on_edge(point, 1 + 0.15 * min(width, height)) for point in points):
                    return None
                continue
            is_round = False
            if kind == "l":
                (x0, y0), (x1, y1) = points
                if min(abs(x1 - x0), abs(y1 - y0)) > 1:
                    return None
                lines.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
                is_outline = is_outline and all(map(on_edge, points))
                continue
            if kind == "qu" and not points[0].is_rectangular:
                return None
            x0, y0, x1, y1 = points[0].rect if kind == "qu" else points[0]
            (boxes if min(x1 - x0, y1 - y0) > 5 else lines).append((x0, y0, x1, y1))
            is_outline = False
        if is_round:
            # A dot or the ring around a number, but not the circle of a diagram.
            return None if max(width, height) > 40 else ([], [])
        if is_outline and len(lines) > 1 and min(width, height) > 5:
            return [(left, top, right, bottom)], []
        return boxes, lines

    @staticmethod
    def _marks(box: Box, words: list[Box]) -> bool:
        """Whether a box is a marker's colour behind words: the text goes on beyond it or fills it."""
        inside = [word for word in words if box[1] <= (word[1] + word[3]) / 2 <= box[3] and word[2] > box[0] + 1 and word[0] < box[2] - 1]
        if not inside or box[3] - box[1] > 2 * max(word[3] - word[1] for word in inside):
            return False
        left, right = min(word[0] for word in inside) - box[0], box[2] - max(word[2] for word in inside)
        return min(left, right) < -1 or max(left, right) <= 4

    @staticmethod
    def _is_table(boxes: list[Box], lines: list[Box]) -> bool:
        level = [line for line in lines if line[2] - line[0] > line[3] - line[1]]
        rows = {round(line[1] / 3) for line in level}
        columns = {round(line[0] / 3) for line in lines if line[2] - line[0] < line[3] - line[1]}
        if len(rows) >= 3 and len(columns) >= 3 or len(columns) >= 6:
            return True
        # Many tables have only level rules: two around the heading, one at the end.
        # The lines between the sections of a text stand further apart.
        rules: dict[tuple[int, int], list[float]] = {}
        for left, top, right, _ in sorted(level, key=lambda line: line[1]):
            tops = rules.setdefault((round(left / 3), round(right / 3)), [])
            if right - left >= 60 and (not tops or top - tops[-1] >= 6):
                tops.append(top)
        if any(len(tops) >= 3 and min(map(float.__sub__, tops[1:], tops)) <= 40 for tops in rules.values()):
            return True
        # Boxes side by side: tinted cells, or the steps of a diagram.
        beside: dict[int, set[int]] = {}
        for left, top, *_ in boxes:
            beside.setdefault(round(top / 6), set()).add(round(left / 6))
        return max(map(len, beside.values()), default=0) >= 3 or sum(len(lefts) >= 2 for lefts in beside.values()) >= 2

    @staticmethod
    def _has_bars(boxes: list[Box], words: list[Box]) -> bool:
        def empty(box: Box) -> bool:
            return not any(box[0] <= (word[0] + word[2]) / 2 <= box[2] and box[1] <= (word[1] + word[3]) / 2 <= box[3] for word in words)
        return sum(map(empty, boxes)) >= 3

    @staticmethod
    def _has_fraction(lines: list[Box], words: list[Box]) -> bool:
        for left, top, right, bottom in lines:
            if bottom - top > 3 or not 4 <= right - left <= 300:
                continue
            near = [word for word in words if word[2] > left and word[0] < right]
            above = [word for word in near if -9 <= word[3] - top <= 5]
            below = [word for word in near if -5 <= word[1] - top <= 9]
            # Both stand within the bar. The line of text below an underlined word does not.
            if above and below and all(left - 3 <= word[0] and word[2] <= right + 3 for word in above + below):
                return True
        return False


# [text encodings: the same lines in both files]
BYTE_ORDER_MARKS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
# A byte beyond ASCII with all that can belong to it: second bytes start at @.
BEYOND_ASCII = re.compile(rb"[\x80-\xff][\x40-\xff]*")
ENOUGH_TO_TELL = 20_000
# What the languages of Western Europe have between plain letters: an accent or
# a mark, a sign such as ± with no letter after it, or two accents or marks.
# Their space that does not break a line may stand beside any of them.
WESTERN = re.compile(
    rb"\xa0|(?<![\x80-\x9f\xa1-\xff])(?:"
    rb"[\x80\x82-\x87\x89-\x8c\x8e\x91-\x97\x99-\x9c\x9e\x9f\xaa\xab\xb0\xb5\xb7\xba\xbb\xbf-\xff]"
    rb"|[\xa2-\xbe](?![@-~])"
    rb"|[\x84\x85\x8b\x91-\x97\x9b\xab\xbb\xc0-\xff]{2}"
    rb")(?![\x80-\x9f\xa1-\xff])"
)


def decode_text(data: bytes) -> str | None:
    """The text of a file, or nothing if no encoding makes sense of it."""
    for mark, encoding in BYTE_ORDER_MARKS:
        if data.startswith(mark):
            return data.decode(encoding, "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    encoding = likely_encoding(data)
    if encoding:
        # A few damaged bytes, or an end that was cut off, spoil only themselves.
        return data.decode(encoding, "replace")
    try:
        return data.decode("gb18030")
    except UnicodeDecodeError:
        return None


def likely_encoding(data: bytes) -> str | None:
    """The code page in which most of a text consists of everyday characters."""
    pieces, size = [], 0
    for match in BEYOND_ASCII.finditer(data):
        pieces.append(match[0])
        size += len(match[0])
        if size > ENOUGH_TO_TELL:
            break
    if in_hangul(pieces):
        return "cp949"
    text = b" ".join(pieces)
    beyond = [char for char in text.decode("utf-8", "replace") if char > "\x7f"]
    # The first of equal ones: most files here come from a Chinese Windows.
    shares = {
        "utf-8": 1 - beyond.count("\ufffd") / len(beyond),
        "gb18030": share("gb18030", pieces),
        "cp1252": len(b"".join(WESTERN.findall(text))) / len(re.findall(rb"[\x80-\xff]", text)),
        "cp932": share("cp932", pieces),
        "cp950": share("cp950", pieces),
    }
    best = max(shares, key=shares.__getitem__)
    return best if shares[best] > 0.6 else None


def in_hangul(pieces: list[bytes]) -> bool:
    """Korean syllables are common Chinese characters as well, but only half of
    a Chinese text lies in their rows."""
    pairs = [
        pair
        for piece in pieces
        for pair, _ in characters("cp949", piece)
        if pair[0] not in range(0xA1, 0xB0)  # signs, and the letters of other scripts
    ]
    syllables = [pair for pair in pairs if pair[0] in range(0xB0, 0xC9) and pair[-1] > 0xA0]
    kinds = len(set(syllables))
    share_of_all = len(syllables) / max(1, len(pairs))
    return kinds > 15 and share_of_all == 1 or kinds > 39 and share_of_all > 0.9


def share(encoding: str, pieces: list[bytes]) -> float:
    """How much of a text suits a code page of two bytes for a character."""
    found = [
        fit(encoding, *pair) if len(pair) == 2 and not alone else 0.0
        for piece in pieces
        for pair, alone in characters(encoding, piece)
    ]
    return sum(found) / len(found)


def fit(encoding: str, first: int, second: int) -> float:
    """From 1 for an everyday character to 0 for none."""
    if encoding == "cp932":
        return float(first < 0x99)
    if encoding == "cp950":
        return float(0xA0 < first < 0xC7 and not 0x7E < second < 0xA1)
    if first < 0xA1 or second < 0xA1:
        return 0.5  # a rare character, or a traditional one
    if first in (0xA4, 0xA5, 0xA7) or 0xD7 < first < 0xF8:
        return 0.9  # kana, Cyrillic letters, and the less common half
    return 0.0 if 0xA9 < first < 0xB0 or first > 0xF7 else 1.0


def characters(encoding: str, piece: bytes) -> Iterator[tuple[bytes, bool]]:
    """Every character of a piece that is not ASCII, and whether it can hardly be one.

    The mark in It’s and the s after it would be one character, and so would
    the ö of Körper and the r. Such a character stands alone. Of the real ones
    with a plain second byte only commas, brackets and the like do.
    """
    marks = 0xA1 if encoding == "cp950" else 0x81
    start, joined = 0, False
    while start < len(piece):
        first = piece[start]
        single = first < 0x80 or encoding == "cp932" and 0x9F < first < 0xE0
        size = 1 if single else 2
        if first > 0x7F:
            pair = piece[start : start + size]
            after = piece[start + size : start + size + 1]
            alone = pair[-1] < 0x80 and first != marks and not joined and after <= b"\x7f"
            yield pair, alone
        joined = first > 0x7F
        start += size
# [end of the text encodings]


def sureness(lines: list[ScanLine]) -> float:
    """How sure the recognizer was of what it read, a long line counting more than a short one."""
    letters = sum(len(line.text) for line in lines)
    return sum(line.score * len(line.text) for line in lines) / letters if letters else 0.0


def upside_down(pixels: bytes) -> bytes:
    from PIL import Image
    turned = io.BytesIO()
    with Image.open(io.BytesIO(pixels)) as picture:
        picture.transpose(Image.Transpose.ROTATE_180).save(turned, "PNG")
    return turned.getvalue()


class RecognizedPages:
    """What the recognizer found on the pages of scans, by the content of the file.

    A scanned textbook takes a quarter of an hour. It lies in a folder, in a
    knowledge base and in the messages it was attached to, and each of them asks
    in portions of its own. Every page is recognized once for all of them. What is
    kept is what the recognizer said, before lines are sorted out and put in
    order, so that a better order needs no second recognition.

    The dispatcher names the folder. Without one, nothing is kept.
    """

    def __init__(self, folder: Any, digest: str) -> None:
        self.folder = Path(folder) if folder else None
        self.digest = digest
        try:
            engine = "rapidocr " + importlib.metadata.version("rapidocr")
        except importlib.metadata.PackageNotFoundError:
            engine = "other"
        self.way = hashlib.sha256(json.dumps([engine, OCR_MODELS, OCR_RENDER_PIXELS, "page by page"]).encode()).hexdigest()[:12]

    def place(self, page: int | None, image: bytes | None) -> Path | None:
        if self.folder is None:
            return None
        content = self.digest if image is None else hashlib.sha256(image).hexdigest()
        return self.folder / content[:32] / f"{page or 0}-{self.way}.json"

    def read(self, place: Path | None) -> tuple[list[ScanLine], float] | None:
        try:
            if place is None:
                return None
            kept = json.loads(place.read_text(encoding="utf-8"))
            return [ScanLine(*line) for line in kept["lines"]], float(kept["shape"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def keep(self, place: Path | None, lines: list[ScanLine], shape: float) -> None:
        if place is None:
            return
        temporary = place.with_name(f"{place.name}.{os.getpid()}.tmp")
        with contextlib.suppress(OSError):
            place.parent.mkdir(exist_ok=True)
            temporary.write_text(json.dumps({"shape": shape, "lines": lines}, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, place)


class Document:
    def __init__(self, content: bytes, suffix: str, ocr: str, root: str = "", relative: str = "", vision: str = "optional"):
        self.content, self.suffix, self.ocr = content, suffix, ocr
        self.root, self.relative = root, relative
        # "required" keeps the older contract: every page image of a read unit
        # must still be consumed by the selected vision model. "optional" (the
        # default) treats successful local OCR text as the page's text layer and
        # leaves the originals available for checking formulas and figures.
        self.vision = vision
        self.warnings: list[str] = []
        self.assets: dict[str, bytes] = {}
        self.markdown_images: dict[str, dict[str, Any]] = {}
        self.rows: list[dict[str, Any]] = []
        self.pdf: Any = None
        self.ocr_engine: Any = None
        self.ocr_pages = 0
        self.ocr_known = 0
        self.recognized = RecognizedPages(None, "")
        self.ocr_filtered = 0
        self.ocr_scan: tuple[list[ScanLine], float] | None = None
        self.ocr_watermark_lines = 0
        self.ocr_started: float | None = None
        self.ocr_deferred = False
        # Whether the next unit may still be recognized; see max_recognized.
        self.ocr_open = True
        self.unresolved: set[str] = set()
        if suffix == ".pdf":
            if not content.startswith(b"%PDF-"):
                fail("FORMAT_MISMATCH", "The file content does not match its PDF extension.")
            import pymupdf
            pymupdf.TOOLS.mupdf_display_errors(False)
            pymupdf.TOOLS.mupdf_display_warnings(False)
            self.pdf = pymupdf.open(stream=content, filetype="pdf")
            self.look = PageLook(self.pdf)
            if self.pdf.needs_pass:
                fail("ENCRYPTED_DOCUMENT", "This PDF requires a password. Decrypt a copy before reading.")
            self.count = self.pdf.page_count
        elif suffix in OFFICE_FORMATS:
            validate_zip(content, suffix)
            if suffix == ".docx":
                self.docx()
            elif suffix == ".pptx":
                self.pptx()
            else:
                self.xlsx()
            self.count = len(self.rows)
        elif suffix in IMAGE_FORMATS:
            self.verify_image(content)
            self.assets["image:1"] = content
            self.rows = [unit("image", "", {"image": 1}, [asset_metadata("image:1", {"image": 1})], extraction="none", status="needs_ocr")]
            self.count = 1
        else:
            self.plain_text()
            self.count = len(self.rows)
        if self.count > MAX_UNITS:
            fail("DOCUMENT_LIMIT", "The document has too many content units. Split it.")

    def warn(self, warning: str) -> None:
        if warning not in self.warnings:
            self.warnings.append(warning)

    def append(self, row: dict[str, Any]) -> None:
        self.rows.append(row)
        if len(self.rows) > MAX_UNITS:
            fail("DOCUMENT_LIMIT", "The document has too many content units. Split it.")

    def plain_text(self) -> None:
        raw = self.content
        if raw.startswith((b"%PDF-", b"PK\x03\x04", b"\xd0\xcf\x11\xe0")):
            fail("FORMAT_MISMATCH", "Binary files cannot be read as plain text.")
        text = decode_text(raw)
        if text is None:
            fail("TEXT_ENCODING", "The text encoding is unknown. Save the file as UTF-8 text.")
        if "\x00" in text or sum(ord(c) < 32 and c not in "\r\n\t\f" for c in text) > max(4, len(text) // 100):
            fail("FORMAT_MISMATCH", "The file contains binary content and cannot be read as plain text.")
        # Keep newline characters so cursor reconstruction never joins words.
        for index, line in enumerate(text.splitlines(keepends=True), 1):
            locator = {"line_start": index, "line_end": index}
            row = unit("line", line, locator)
            if self.suffix in {".md", ".markdown"}:
                references = re.findall(r"!\[[^\]\r\n]*\]\(\s*(?:<([^>\r\n]+)>|([^\s)]+))(?:\s+['\"][^\r\n]*?['\"])?\s*\)", line)
                targets = [first or second for first, second in references]
                targets.extend(ref.split("|", 1)[0] for ref in re.findall(r"!\[\[([^\]\r\n]+)\]\]", line))
                row["_image_refs"] = []
                if re.search(r"!\[[^\]\r\n]*\]\s*\[|<img\b", line, re.IGNORECASE):
                    self.warn("Markdown reference images and HTML img elements are not expanded. Use inline relative images or Obsidian image embeds.")
                for number, reference in enumerate(targets[:MAX_IMAGES_PER_UNIT], 1):
                    base_id = f"md-image:{index}:{number}"
                    self.markdown_images[base_id] = {"reference": reference, "locator": locator}
                    row["_image_refs"].append(base_id)
                if len(targets) > MAX_IMAGES_PER_UNIT:
                    self.warn("This line has too many image references. Only the first 32 are shown.")
            self.append(row)

    @staticmethod
    def verify_image(content: bytes) -> None:
        from PIL import Image
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(content)) as image:
                    if image.width * image.height > MAX_IMAGE_PIXELS:
                        fail("IMAGE_TOO_LARGE", "The image exceeds the local pixel limit.")
                    image.verify()
        except ReaderError:
            raise
        except (Image.DecompressionBombWarning, Image.DecompressionBombError):
            fail("IMAGE_TOO_LARGE", "The image exceeds the local pixel limit.")
        except Exception:
            fail("FORMAT_MISMATCH", "The file does not contain a readable image.")

    def markdown_asset(self, base_id: str) -> tuple[bytes, str, dict[str, Any]]:
        info = self.markdown_images.get(base_id)
        if not info:
            fail("ASSET_NOT_FOUND", "The image reference does not exist in the document.")
        reference = unquote(info["reference"]).replace("\\", "/")
        parsed = urlsplit(reference)
        if parsed.scheme or parsed.netloc or reference.startswith("/"):
            fail("EXTERNAL_IMAGE", "Remote image links are not read automatically. Use local images inside the workspace.")
        if parsed.query:
            fail("INVALID_IMAGE_REFERENCE", "The local image reference has unsupported query parameters.")
        relative = posixpath.normpath(posixpath.join(posixpath.dirname(self.relative), parsed.path))
        if PurePosixPath(relative).suffix.lower() not in IMAGE_FORMATS:
            fail("UNSUPPORTED_IMAGE", "This Markdown reference is not a supported local image.")
        _, _, content, digest = source_bytes({"root": self.root, "path": relative})
        self.verify_image(content)
        return content, digest, info["locator"]

    def office_images(self, element: Any, part: Any, prefix: str, locator: dict[str, Any]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        relation_attribute = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
        relationship_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
        seen: set[str] = set()
        for node in element.iter():
            rel_id = node.get(relation_attribute) or node.get(relationship_ns + "link")
            if str(node.tag).endswith("}imagedata"):
                rel_id = rel_id or node.get(relationship_ns + "id")
            if not rel_id:
                continue
            relation = part.rels.get(rel_id)
            if relation is None:
                continue
            if relation.is_external:
                self.warn("The Office document contains externally linked images. No network fetch was made; only embedded images are returned.")
                self.unresolved.add("external_office_image")
                continue
            if rel_id in seen:
                continue
            seen.add(rel_id)
            if len(result) >= MAX_IMAGES_PER_UNIT:
                self.warn("Some image references exceed this unit\'s display limit. All images remain in the original document.")
                self.unresolved.add("image_reference_limit")
                break
            target = relation.target_part
            blob = target.blob
            if len(blob) > MAX_ZIP_MEMBER:
                self.warn("The document contains oversized images that were not loaded into the image API.")
                self.unresolved.add("embedded_image_size_limit")
                continue
            asset_id = f"{prefix}:{rel_id}"
            self.assets[asset_id] = blob
            result.append(asset_metadata(asset_id, locator))
        return result

    def docx(self) -> None:
        from docx import Document as DocxDocument
        from docx.table import Table

        doc = DocxDocument(io.BytesIO(self.content))
        keep_one_version(doc.element.body)
        outline = WordOutline(doc)
        paragraph_number, table_number = 0, 0
        def body_blocks(container: Any):
            for child in container:
                name = str(child.tag).rsplit("}", 1)[-1]
                if name in {"p", "tbl"}:
                    yield child
                elif name not in {"sectPr", "del", "moveFrom", "sdtPr", "sdtEndPr"}:
                    if name not in {"sdt", "sdtContent", "customXml", "ins", "moveTo"}:
                        self.unresolved.add("word_body_container")
                        self.warn("Word contains special content containers that need source verification. Reading is not marked complete.")
                    yield from body_blocks(child)

        for element in body_blocks(doc.element.body):
            table_data = None
            heading_level = 0
            labels = {paragraph: outline.list_label(paragraph) for paragraph in element.iter(f"{{{WORD_NS}}}p")}
            if element.tag.endswith("}p"):
                paragraph_number += 1
                locator = {"paragraph": paragraph_number}
                text, equations = word_content(element, labels)
                heading_level = outline.heading_level(element, text)
                kind = "paragraph"
            elif element.tag.endswith("}tbl"):
                table_number += 1
                locator = {"table": table_number}
                table = Table(element, doc)
                table_rows = [[word_content(cell._tc, labels)[0] for cell in row.cells] for row in table.rows]
                text = "\n".join("\t".join(cells) for cells in table_rows)
                _, equations = word_content(element)
                table_data = {"rows": table_rows, "merged_cells": "repeated_in_grid", "source_format": "word_table"}
                kind = "table"
            images = self.office_images(element, doc.part, "docx-image", locator)
            drawn, drawn_equations, unsupported = drawn_content(element, doc.part, "word")
            text = "\n".join([*filter(None, [text]), *drawn]) if drawn else text
            row = unit(kind, text, locator, images, equations=equations + drawn_equations)
            if table_data is not None:
                row["table"] = table_data
            if heading_level:
                row["heading_level"] = heading_level
            for node in element.iter():
                name = str(node.tag).rsplit("}", 1)[-1]
                if name in {"OLEObject", "altChunk"} or name == "sym" and not word_sign(node):
                    unsupported.append("word_object_" + name)
            if unsupported:
                row["unresolved"] = sorted(set(unsupported))
                self.warn("Word contains embedded objects, charts, or special symbols whose structure may not be parsed. Check the source and retained previews.")
            if any(equation["status"] == "partial" for equation in equations):
                self.warn("Some Word formulas retain only readable linear content. Check complex structures in the source.")
            self.append(row)
        # These parts used to be omitted. Keep distinct source locations, not
        # fictitious printed pages, and never execute embedded Office objects.
        seen_parts: set[str] = set()
        for relation in doc.part.rels.values():
            if relation.is_external:
                continue
            part = relation.target_part
            name = str(part.partname)
            if name in seen_parts or not re.fullmatch(r"/word/(?:header\d+|footer\d+|footnotes|endnotes|comments)\.xml", name):
                continue
            seen_parts.add(name)
            tree = office_xml(part.blob)
            keep_one_version(tree)
            locator = {"part": name, "section": "word_supplement"}
            text, equations = word_content(tree)
            images = self.office_images(tree, part, "docx-part-image:" + name.rsplit("/", 1)[-1], locator)
            if text.strip() or images:
                self.append(unit("document_supplement", text, locator, images, equations=equations))
        if any(row.get("equations") for row in self.rows):
            self.warn("Native Word formulas were converted to structured mathematical text. This does not imply recognition of all legacy OLE or image formulas.")

    def pptx(self) -> None:
        from pptx import Presentation

        doc = Presentation(io.BytesIO(self.content))
        for number, slide in enumerate(doc.slides, 1):
            keep_one_version(slide.element)
            locator = {"slide": number}
            texts: list[str] = []
            equations: list[dict[str, Any]] = []
            unread: list[str] = []

            def content(element: Any) -> str:
                text, found = slide_content(element)
                equations.extend(found)
                return text

            def shapes(items: Any) -> None:
                for shape in items:
                    if hasattr(shape, "shapes"):
                        shapes(shape.shapes)
                    elif shape.has_table:
                        # A line break inside a cell would end the row.
                        texts.append("\n".join("\t".join(content(cell._tc).replace("\n", " ") for cell in row.cells)
                                               for row in shape.table.rows))
                    elif shape.has_text_frame:
                        texts.append(content(shape.element))
                    else:
                        drawn, found, left_out = drawn_content(shape.element, slide.part, "slide")
                        texts.extend(drawn)
                        equations.extend(found)
                        unread.extend(left_out)

            shapes(slide.shapes)
            if slide.has_notes_slide:
                keep_one_version(slide.notes_slide.element)
                notes = slide.notes_slide.notes_text_frame
                said = content(notes._txBody) if notes is not None else ""
                if said.strip():
                    texts.append("[Speaker notes]\n" + said)
            images = self.office_images(slide.element, slide.part, f"pptx-image:{number}", locator)
            row = unit("slide", "\n".join(text for text in texts if text.strip()), locator, images, equations=equations)
            if unread:
                row["unresolved"] = sorted(set(unread))
            self.append(row)
        self.warn("PPTX returns text, tables, notes, and embedded images, not a screenshot of the full slide layout.")

    def xlsx(self) -> None:
        from openpyxl import load_workbook

        # A cell with a formula keeps the formula and the value that Excel shows.
        written, shown = (load_workbook(io.BytesIO(self.content), read_only=True, data_only=values, keep_links=False)
                          for values in (False, True))
        try:
            for sheet, results in zip(written, shown):
                # The size that a file gives for a sheet can be missing or wrong.
                sheet.reset_dimensions()
                results.reset_dimensions()
                rows = zip(sheet.iter_rows(values_only=True), results.iter_rows(values_only=True))
                for row_number, (sources, values) in enumerate(rows, 1):
                    cells = [cell_text(source, value) for source, value in zip(sources, values)]
                    while cells and not cells[-1]:
                        cells.pop()
                    if len(cells) > MAX_SHEET_COLUMNS:
                        fail("DOCUMENT_LIMIT", "The worksheet range is too large. Split it or export the selected range.")
                    if cells:
                        self.append(unit("worksheet_row", "\t".join(cells), {"sheet": sheet.title, "row": row_number}))
        finally:
            written.close()
            shown.close()
        self.warn("Worksheet reading returns cell values and formula text. It does not evaluate formulas or read embedded objects.")

    def local_ocr(self, page: Any = None, image_bytes: bytes | None = None) -> str:
        if self.ocr == "off":
            return ""
        place = self.recognized.place(None if page is None else page.number + 1, image_bytes)
        found = self.recognized.read(place)
        if found:
            self.ocr_known += 1
        else:
            found = self.recognize(page, image_bytes)
            if found is None:
                return ""
            self.recognized.keep(place, *found)
        lines, shape = found
        kept = scan_content(lines, shape)
        self.ocr_filtered += len(lines) - len(kept)
        self.ocr_scan = (kept, shape)
        return scan_text(*self.ocr_scan)

    def recognize(self, page: Any, image_bytes: bytes | None) -> tuple[list[ScanLine], float] | None:
        """The lines on a page or a picture and its shape, or ``None`` when it was not looked at."""
        if not self.ocr_open:
            self.ocr_deferred = True
            return None
        if self.ocr_started is None:
            self.ocr_started = time.monotonic()
        if self.ocr_pages >= MAX_OCR_PAGES or time.monotonic() - self.ocr_started >= MAX_OCR_SECONDS:
            self.ocr_deferred = True
            self.warn(f"Local scan OCR stopped after {self.ocr_pages} page(s) in this request so one read stays bounded and responsive. Continue with the cursor for the next pages; every original page image stays viewable.")
            return None
        self.ocr_pages += 1
        self.ocr_scan = None
        try:
            try:
                import rapidocr as ocr_module
                modern = True
                filenames = OCR_MODELS
            except ImportError:
                import rapidocr_onnxruntime as ocr_module
                modern = False
                filenames = {"det_model_path": "ch_PP-OCRv3_det_infer.onnx", "rec_model_path": "ch_PP-OCRv3_rec_infer.onnx", "cls_model_path": "ch_ppocr_mobile_v2.0_cls_infer.onnx"}
            package = Path(ocr_module.__file__).resolve().parent
            files = {key: package / "models" / value for key, value in filenames.items()}
            if not all(value.is_file() for value in files.values()):
                self.warn("The local OCR model is unavailable. No model was downloaded; original scan images remain viewable.")
                return None
            # Optional upstream fallback downloads are disabled even if future
            # dependencies add them. Only bundled, explicit model files run.
            with mock.patch("socket.socket.connect", side_effect=RuntimeError("offline OCR")), mock.patch("socket.socket.connect_ex", side_effect=RuntimeError("offline OCR")), mock.patch("socket.create_connection", side_effect=RuntimeError("offline OCR")):
                if self.ocr_engine is None:
                    paths = {key: str(value) for key, value in files.items()}
                    if modern:
                        self.ocr_engine = ocr_module.RapidOCR(params={**paths, "Global.use_cls": False, "Global.log_level": "critical", "EngineConfig.onnxruntime.intra_op_num_threads": OCR_THREADS, "EngineConfig.onnxruntime.inter_op_num_threads": 1})
                    else:
                        self.ocr_engine = ocr_module.RapidOCR(print_verbose=False, **paths)
                pixels = self.pdf_pixels(page, OCR_RENDER_PIXELS) if image_bytes is None else image_bytes
                lines, shape = self.lines_in(pixels)
                if modern and sureness(lines) < OCR_READS_WELL:
                    # The page may lie upside down. The recognizer can judge that line by
                    # line, but took upright lines for turned ones: one in twenty of a
                    # slide or a screenshot came out as letters without a meaning.
                    turned, _ = self.lines_in(upside_down(pixels))
                    if sureness(turned) > max(sureness(lines) + 0.1, OCR_READS_WELL):
                        lines = turned
            return lines, shape
        except Exception:
            self.warn("Local OCR is unavailable or recognition failed. No model was downloaded; original scan images remain viewable.")
            return None

    def lines_in(self, pixels: bytes) -> tuple[list[ScanLine], float]:
        results = self.ocr_engine(pixels)
        if hasattr(results, "txts"):
            texts, boxes, scores = results.txts or (), results.boxes, results.scores or ()
            found = [(texts[at], boxes[at], scores[at]) for at in range(len(texts))]
        else:
            found = [(item[1], item[0], item[2]) for item in results[0] or [] if len(item) >= 3]
        from PIL import Image
        with Image.open(io.BytesIO(pixels)) as picture:
            width, height = picture.size
        lines = [ScanLine(str(text), min(float(point[0]) for point in box) / width, min(float(point[1]) for point in box) / height,
                          max(float(point[0]) for point in box) / width, max(float(point[1]) for point in box) / height, float(score))
                 for text, box, score in found]
        return lines, width / height

    @staticmethod
    def line_key(line: str) -> str:
        return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", line.lower())

    @staticmethod
    def shingles(key: str) -> set[str]:
        return {key[start:start + 5] for start in range(len(key) - 4)}

    @classmethod
    def same_furniture(cls, first: str, second: str) -> bool:
        """Whether two recognized ASCII line keys are one re-recognized item."""
        short, long = sorted((first, second), key=len)
        short_digits, long_digits = re.sub(r"\D", "", short), re.sub(r"\D", "", long)
        if short_digits and long_digits and short_digits != long_digits:
            return False  # "page 01" and "page 02" are page-specific content.
        if len(short) * 5 < len(long) * 2:
            return False  # A short word inside a sentence is not that sentence.
        if short in long:
            return True
        own = cls.shingles(short)
        return bool(own) and len(own & cls.shingles(long)) * 5 >= len(own) * 3

    @classmethod
    def furniture(cls, pages: list[list[ScanLine]]) -> list[set[int]]:
        """For each page, its lines that most pages of this window have at the same height.

        A running title stands at one height. The axis title of two figures, or
        the head of two tables, repeats as well but belongs to its place.
        """
        found: list[set[int]] = [set() for _ in pages]
        needed = cls.most_of(len(pages))
        for group in cls.repeated_lines(["\n".join(line.text for line in page) for page in pages]):
            spots = [(line.middle, page, at) for page, lines in enumerate(pages)
                     for at, line in enumerate(lines) if cls.line_key(line.text) in group]
            while spots:
                near = max(([spot for spot in spots if abs(spot[0] - middle) <= (0.02 if 0.12 < middle < 0.88 else 0.04)]
                            for middle, _, _ in spots), key=lambda some: len({page for _, page, _ in some}))
                if len({page for _, page, _ in near}) < needed:
                    break
                for _, page, at in near:
                    found[page].add(at)
                spots = [spot for spot in spots if spot not in near]
        return found

    @staticmethod
    def most_of(count: int) -> int:
        return max(2, (count * 3 + 4) // 5)

    @classmethod
    def boilerplate_lines(cls, pages: list[str]) -> set[str]:
        return set().union(*cls.repeated_lines(pages))

    @classmethod
    def repeated_lines(cls, pages: list[str]) -> list[set[str]]:
        """Recognized lines repeated across most pages: viewer chrome and watermarks.

        A slide watermark is re-recognized slightly differently on every page
        ("chemical Technology", "nical Technology", "shnology"), so two ASCII
        lines also group when one is mostly a fragment of the other
        (``same_furniture``). A single shared word is not enough: grouping by any
        common five-character run chained every English sentence into one group
        and erased whole scanned pages. Only a group that still appears on most
        pages of this window is treated as furniture.
        """
        if len(pages) < 2:
            return []
        per_page: list[set[str]] = []
        for text in pages:
            keys = {cls.line_key(line) for line in text.splitlines()}
            per_page.append({key for key in keys if len(key) >= 2})
        threshold = cls.most_of(len(pages))
        parent: dict[str, str] = {}
        for keys in per_page:
            for key in keys:
                parent.setdefault(key, key)

        def find(key: str) -> str:
            while parent[key] != key:
                parent[key] = parent[parent[key]]
                key = parent[key]
            return key

        def union(first: str, second: str) -> None:
            left, right = find(first), find(second)
            if left != right:
                parent[right] = left

        ordered = sorted(parent)
        # Containment and five-character runs are meaningful only for the Latin
        # furniture of a slide template. Two Chinese clauses that merely share a
        # topic word ("发酵工程") are content, so they must repeat verbatim.
        ascii_keys = [key for key in ordered if len(key) >= 4 and key.isascii()]
        candidates: set[tuple[str, str]] = set()
        if len(ascii_keys) <= 1200:
            for index, key in enumerate(ascii_keys):
                for other in ascii_keys[index + 1:]:
                    if key in other or other in key:
                        candidates.add((key, other))
        postings: dict[str, list[str]] = {}
        for key in ascii_keys:
            for shingle in cls.shingles(key):
                postings.setdefault(shingle, []).append(key)
        for keys in postings.values():
            # A run shared by a large share of all lines is ordinary language,
            # never the identity of one watermark.
            if 1 < len(keys) <= 64:
                candidates.update((key, other) for index, key in enumerate(keys) for other in keys[index + 1:])
        for key, other in candidates:
            if cls.same_furniture(key, other):
                union(key, other)
        groups: dict[str, set[str]] = {}
        for key in ordered:
            groups.setdefault(find(key), set()).add(key)
        return [members for members in groups.values()
                if sum(1 for keys in per_page if keys & members) >= threshold]

    @staticmethod
    def pdf_pixels(page: Any, max_dimension: int) -> bytes:
        import pymupdf
        edge = max(page.rect.width, page.rect.height)
        if edge <= 0:
            fail("CORRUPT_DOCUMENT", "The PDF page dimensions are invalid.")
        scale = min(2.0, max_dimension / edge)
        image = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        return image.tobytes("png")

    @staticmethod
    def image_coverage(page: Any) -> float:
        """Share of the page covered by embedded images; a scan approaches one."""
        try:
            total = float(page.rect.width) * float(page.rect.height)
            if total <= 0:
                return 0.0
            covered = 0.0
            for info in page.get_image_info():
                box = info.get("bbox")
                if not box or len(box) != 4:
                    continue
                covered += max(0.0, float(box[2]) - float(box[0])) * max(0.0, float(box[3]) - float(box[1]))
            return min(1.0, covered / total)
        except Exception:
            return 0.0

    def is_picture(self, page: Any, text: str, has_images: bool, has_visual: bool) -> bool:
        """Whether the text of a PDF page has to be recognized in its image.

        Native PDF text may coexist with an image-only scan. A page number
        or header must not prevent OCR of the substantive scanned content,
        while a digital page that merely carries figures keeps its own text
        layer instead of a duplicate, error-prone page transcription.
        """
        scan_like = (has_images and len(text.strip()) <= SCAN_NATIVE_TEXT_LIMIT
                     and self.image_coverage(page) >= SCAN_IMAGE_COVERAGE)
        return scan_like or (not text.strip() and has_visual)

    def to_recognize(self, start: int) -> int:
        """About how many units from ``start`` on have text that must be recognized.

        In a PDF a few pages from all over the rest stand for the others: a
        cover, or the page that a library puts before a scan, says nothing
        about the book.
        """
        left = self.count - start
        if self.ocr == "off" or left <= 0:
            return 0
        if self.pdf is None:
            looks = self.suffix in IMAGE_FORMATS or self.suffix == ".docx"
            return sum(bool(row["assets"]) for row in self.rows[start:]) if looks else 0
        looked = min(left, SCAN_SAMPLE_PAGES)
        found = 0
        for number in range(looked):
            page = self.pdf[start + (2 * number + 1) * left // (2 * looked)]
            text = page.get_text("text") or ""
            has_images = bool(page.get_images(full=False))
            has_visual = has_images or not text.strip() and bool(page.get_drawings())
            found += (self.is_picture(page, text, has_images, has_visual)
                      and self.recognized.read(self.recognized.place(page.number + 1, None)) is None)
        return round(found * left / looked)

    def get(self, index: int) -> dict[str, Any]:
        if self.pdf is None:
            row = dict(self.rows[index])
            row["assets"] = list(row["assets"])
            for base_id in row.pop("_image_refs", []):
                try:
                    _, digest, locator = self.markdown_asset(base_id)
                    metadata = asset_metadata(f"{base_id}:{digest}", locator)
                    metadata["sha256"] = digest
                    row["assets"].append(metadata)
                except ReaderError as exc:
                    row.setdefault("unresolved", []).append("image_reference_unavailable")
                    self.warn(f"Markdown image not read: {exc.message}")
                except (OSError, ValueError):
                    row.setdefault("unresolved", []).append("image_reference_unavailable")
                    self.warn("A local Markdown image is unavailable. Check its file and relative path.")
            if self.ocr != "off" and (self.suffix in IMAGE_FORMATS or self.suffix == ".docx"):
                additions, scans = [], []
                for asset in row["assets"]:
                    try:
                        normalized = self.asset(asset["id"], 1600)
                        recognized = self.local_ocr(image_bytes=base64.b64decode(normalized["base64"]))
                    except ReaderError:
                        row.setdefault("unresolved", []).append("embedded_image_unreadable")
                        self.warn("Some embedded images cannot be displayed locally. Check the source document.")
                        continue
                    if recognized.strip():
                        additions.append(recognized)
                        scans.append(self.ocr_scan)
                    else:
                        row.setdefault("unresolved", []).append("embedded_image_text_unverified")
                        row["status"] = "partial" if row["text"].strip() else "needs_ocr"
                        self.warn("Some embedded images have no reliable OCR text. View the original; body text does not prove the image was fully read.")
                if additions:
                    had_text = bool(row["text"].strip())
                    before = row["text"] + ("\n[Embedded image OCR; verify against the original]\n" if had_text else "")
                    row["text"] = before + "\n".join(additions)
                    if len(scans) == 1 and scans[0]:
                        row["_scan"] = (before, *scans[0])
                    row["extraction"] = "text+ocr" if had_text else "ocr"
                    row["ocr_applied"] = True
                    if "embedded_image_text_unverified" in row.get("unresolved", []):
                        row["status"] = "partial"
                    else:
                        row.pop("status", None)
                    self.warn("OCR text may contain recognition errors. Verify formulas, charts, and figures against original images.")
            return self.with_coverage(row)
        page = self.pdf[index]
        locator = {"page": index + 1, "page_kind": "pdf_physical"}
        text = page_text(page)
        assets = [asset_metadata(f"pdf-page:{index + 1}", locator)]
        result = unit("page", text, locator, assets)
        has_images = bool(page.get_images(full=False))
        has_visual = has_images or bool(page.get_drawings())
        picture = self.is_picture(page, text, has_images, has_visual)
        if picture:
            recognized = self.local_ocr(page) if self.ocr != "off" else ""
            if len(recognized) > MAX_UNIT_CHARS:
                fail("DOCUMENT_LIMIT", "The recognized scan text is too long. Split the document.")
            if recognized.strip():
                before = text + "\n[Page image OCR; may duplicate body text]\n" if text.strip() else ""
                result["text"] = before + recognized
                result["_scan"] = self.ocr_scan and (before, *self.ocr_scan)
                result["extraction"] = "text+ocr" if text.strip() else "ocr"
                result["ocr_applied"] = True
                self.warn("OCR text may contain recognition errors. Check the corresponding physical page image.")
            else:
                result["unresolved"] = ["raster_or_vector_text_unverified"]
                result["status"] = "partial" if text.strip() else "needs_ocr"
                if not text.strip():
                    result["extraction"] = "none"
        elif not text.strip():
            result["status"] = "empty"
            result["extraction"] = "none"
        if has_visual or text.strip():
            self.warn("Original images are retained for every read physical PDF page. Text extraction or basic OCR does not guarantee formula, table, chart, or reading-order reconstruction.")
            result["visual_review_required"] = has_visual and (picture or self.look.needed(page))
        return self.with_coverage(result)

    def with_coverage(self, row: dict[str, Any]) -> dict[str, Any]:
        if len(row["text"]) > MAX_UNIT_CHARS:
            fail("DOCUMENT_LIMIT", "A page or paragraph is too long. Split the document.")
        unresolved = set(row.get("unresolved", []))
        for equation in row.get("equations", []):
            unresolved.update(equation.get("unresolved", []))
        pending = bool(row["assets"] and (row.get("kind") != "page" or row.get("visual_review_required")
                                          or not row["text"].strip() and row.get("status") != "empty"))
        # A page image that local OCR already turned into text does not have to be
        # consumed page by page by the selected model. Its original stays
        # addressable for formulas and figures, and vision="required" restores
        # the older strict contract.
        ocr_text = bool(row.get("ocr_applied")) and bool(row["text"].strip()) and row.get("kind") == "page"
        if pending and ocr_text and self.vision != "required":
            pending = False
            row["visual_verification"] = "optional"
        if pending:
            unresolved.add("visual_content_requires_model")
            row["visual_pending"] = True
            row["image_reading"] = "selected_model"
            row["status"] = "partial"
            if not row["text"].strip():
                row["extraction"] = "visual_only"
                row["visual_only"] = True
        row["coverage"] = {
            "text_method": row.get("extraction", "text"),
            "visual_assets": len(row["assets"]),
            "formulas_extracted": len(row.get("equations", [])),
            "table_structure": "extracted" if row.get("table") else "not_evaluated",
            "visual_review_required": bool(row.get("visual_review_required") or row["assets"] or unresolved),
            "visual_status": "pending" if pending else "ocr_text_available" if ocr_text else "not_requested",
            "visual_verification": "required" if pending else "optional" if ocr_text and self.vision != "required" else "not_required",
            "pending_visual_assets": [asset["id"] for asset in row["assets"]] if pending else [],
            "text_layer_complete": True,
            "unresolved": sorted(unresolved),
        }
        if not row["text"].strip() and row["assets"] and row.get("status") != "empty":
            row["status"] = "partial"
            row["coverage"]["unresolved"] = sorted(unresolved | {"visual_content_requires_model"})
        return row

    def asset(self, asset_id: str, max_dimension: int) -> dict[str, Any]:
        locator: dict[str, Any]
        if self.pdf is not None:
            match = re.fullmatch(r"pdf-page:([1-9][0-9]{0,5})", asset_id)
            if not match or not 1 <= int(match[1]) <= self.count:
                fail("ASSET_NOT_FOUND", "The page image does not exist in this document.")
            number = int(match[1])
            data = self.pdf_pixels(self.pdf[number - 1], max_dimension)
            locator = {"page": number, "page_kind": "pdf_physical"}
        elif asset_id.startswith("md-image:"):
            if not re.fullmatch(r"md-image:[1-9][0-9]*:[1-9][0-9]*:[0-9a-f]{64}", asset_id):
                fail("ASSET_NOT_FOUND", "The document image version identifier is invalid.")
            base_id, expected = asset_id.rsplit(":", 1)
            data, digest, locator = self.markdown_asset(base_id)
            if digest != expected:
                fail("SOURCE_CHANGED", "The referenced Markdown image changed. Read the corresponding source chunk again.")
        else:
            if asset_id not in self.assets:
                fail("ASSET_NOT_FOUND", "The image does not exist in this document.")
            data = self.assets[asset_id]
            locator = next(asset["locator"] for row in self.rows for asset in row["assets"] if asset["id"] == asset_id)
        from PIL import Image
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                with Image.open(io.BytesIO(data)) as image:
                    if image.width * image.height > MAX_IMAGE_PIXELS:
                        fail("IMAGE_TOO_LARGE", "The image exceeds the local pixel limit.")
                    image.thumbnail((max_dimension, max_dimension))
                    if image.mode not in {"RGB", "RGBA"}:
                        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
                    output = io.BytesIO()
                    image.save(output, format="PNG")
                    png = output.getvalue()
                    width, height = image.size
            except (Image.DecompressionBombWarning, Image.DecompressionBombError):
                fail("IMAGE_TOO_LARGE", "The image exceeds the local pixel limit.")
            except ReaderError:
                raise
            except Exception:
                fail("UNSUPPORTED_IMAGE", "This embedded image format cannot be converted locally. View it in the source.")
        if len(png) > MAX_ASSET_BYTES:
            fail("IMAGE_TOO_LARGE", "The converted image is too large. Reduce its dimensions and retry.")
        return {"id": asset_id, "mime_type": "image/png", "base64": base64.b64encode(png).decode("ascii"), "width": width, "height": height, "locator": locator}

    def close(self) -> None:
        if self.pdf is not None:
            self.pdf.close()


# Placeholder values that models and form fields send for "no value". They mean
# "start from the beginning", never a position, so they must not fail a read.
NULL_TOKENS = {"", "null", "none", "undefined", "nil", "start", "begin", "beginning", "first", "0"}
_POSITION_TEXT = re.compile(r"(?:start_unit|unit|page|slide|line|p)\s*[:=#]?\s*(\d{1,9})", re.IGNORECASE)
_INT_LIMITS = {"start_unit": (1, MAX_UNITS), "max_chars": (256, 100000), "max_units": (1, 40), "max_dimension": (128, 2048),
               "max_recognized": (0, 40)}
_ENGINE_ALIASES = {"auto": "auto", "default": "auto", "builtin": "builtin", "native": "builtin", "fast": "builtin",
                   "quick": "builtin", "text": "builtin", "pymupdf": "builtin", "local": "builtin",
                   "mineru": "mineru", "structure": "mineru", "structured": "mineru", "advanced": "mineru", "layout": "mineru"}
# MinerU tiers (verified in MinerU 4.0.12 parser/tier.py and backend/analysis):
# basic = ONNX small models only, no VLM; standard = hybrid layout + local VLM;
# advanced = full local VLM two-step extraction with image analysis.
# adaptive (DeepSteam default) = basic first, standard only for pages whose
# basic layout shows tables or display formulas.
_TIER_ALIASES = {"adaptive": "adaptive", "auto": "adaptive", "smart": "adaptive", "mixed": "adaptive",
                 "basic": "basic", "pipeline": "basic", "flash": "basic", "fast": "basic", "low": "basic",
                 "standard": "standard", "hybrid": "standard", "medium": "standard",
                 "advanced": "advanced", "vlm": "advanced", "high": "advanced", "pro": "advanced",
                 "full": "advanced", "enhanced": "advanced", "best": "advanced", "xhigh": "advanced"}


def normalize_cursor(value: Any) -> str | None:
    """Canonical cursor token, or None for "read from the beginning".

    Tolerates the transport damage models commonly introduce when copying an
    opaque token: surrounding quotes/whitespace, dropped ``=`` padding and the
    standard (non-URL) base64 alphabet. The decoded content is still bound to
    the document SHA-256, so a repaired token cannot address another source.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        fail("INVALID_CURSOR", "The pagination cursor must be the exact next_cursor text. Omit it to start at the first unit, or pass start_unit to continue at a page.")
    token = value.strip().strip("\"'` ")
    if token.lower() in NULL_TOKENS:
        return None
    token = token.replace("+", "-").replace("/", "_").rstrip("=")
    if len(token) > 1024 or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
        fail("INVALID_CURSOR", "The pagination cursor is damaged. Omit it to start at the first unit, or pass start_unit (one-based page/slide/line) to continue.")
    return token + "=" * (-len(token) % 4)


def cursor_payload(value: Any) -> dict[str, Any] | None:
    """Decoded cursor object without the source check, or None if undecodable."""
    try:
        token = normalize_cursor(value)
        if token is None:
            return None
        cursor = json.loads(base64.urlsafe_b64decode(token))
        if not isinstance(cursor, dict) or cursor.get("v") != SCHEMA_VERSION or type(cursor.get("index")) is not int:
            return None
        return cursor
    except (ReaderError, ValueError, TypeError):
        return None


def normalize_read_request(request: dict[str, Any]) -> dict[str, Any]:
    """Repair harmless caller mistakes before they become reading failures.

    Empty placeholders ("", null, a 0 that is no value of the field) become
    defaults and numeric strings become integers; explicit out-of-range values
    are still rejected with the allowed range. A plain page number sent as a cursor becomes ``start_unit``, and a
    valid cursor wins over a conflicting ``start_unit``. Unknown engines, tiers
    and OCR modes (for example "cloud") are rejected: everything runs locally.
    """
    value = dict(request)
    vision = value.get("vision")
    if isinstance(vision, bool):
        value["vision"] = "required" if vision else "optional"
    elif isinstance(vision, str):
        flag = vision.strip().lower()
        if flag in {"", "null", "undefined", "default", "optional", "auto", "recommended", "recommend", "preferred", "ocr", "text"}:
            value["vision"] = "optional"
        elif flag in {"required", "require", "strict", "always", "model", "image", "images"}:
            value["vision"] = "required"
        # Anything else stays as sent and is rejected: the mode is a documented
        # choice between local OCR text and mandatory model image review.
    elif "vision" in value and vision is None:
        value.pop("vision")
    ocr = value.get("ocr")
    if isinstance(ocr, bool):
        value["ocr"] = "auto" if ocr else "off"
    elif isinstance(ocr, str):
        flag = ocr.strip().lower()
        if flag in {"", "null", "undefined", "default", "auto", "on", "true", "yes", "1", "enabled", "local"}:
            value["ocr"] = "auto"
        elif flag in {"off", "false", "no", "0", "disabled", "none"}:
            value["ocr"] = "off"
        # Anything else (for example "cloud") stays as sent and is rejected:
        # OCR only ever runs locally.
    elif "ocr" in value and ocr is None:
        value.pop("ocr")
    for key in ("cursor", "job_id", "engine", "tier", "asset_id", "document_sha256", "coverage_cursor"):
        item = value.get(key)
        if key in value and (item is None or isinstance(item, str) and item.strip().strip("\"'` ").lower() in NULL_TOKENS):
            value.pop(key)
        elif isinstance(item, str) and key in {"job_id", "document_sha256", "asset_id"}:
            value[key] = item.strip()
    for key, (low, high) in _INT_LIMITS.items():
        item = value.get(key)
        if isinstance(item, str) and re.fullmatch(r"\s*\d{1,9}\s*", item):
            item = int(item)
        elif isinstance(item, float) and item.is_integer():
            item = int(item)
        if key not in value:
            continue
        if item is None or item == "" or (item == 0 and low > 0) or (isinstance(item, str) and item.strip().lower() in NULL_TOKENS):
            value.pop(key)  # A blank placeholder means the documented default.
        elif isinstance(item, bool) or not isinstance(item, int) or item < low or item > high:
            fail("INVALID_REQUEST", f"{key} must be an integer from {low} to {high}; omit it to use the default.")
        else:
            value[key] = item
    cursor = value.get("cursor")
    if isinstance(cursor, str):
        text = cursor.strip().strip("\"'` ")
        position = re.fullmatch(r"\d{1,9}", text) or _POSITION_TEXT.fullmatch(text)
        if position:
            # A page number is not an opaque cursor. Reading from that unit can
            # repeat text already seen but can never skip unread content.
            value.pop("cursor")
            number = int(position.group(1) if position.lastindex else position.group(0))
            if number >= 1 and "start_unit" not in value:
                value["start_unit"] = min(number, MAX_UNITS)
        elif "start_unit" in value:
            if cursor_payload(cursor) is not None:
                value.pop("start_unit")
            else:
                value.pop("cursor")
    if isinstance(value.get("cursor"), str):
        try:
            value["cursor"] = normalize_cursor(value["cursor"])
        except ReaderError:
            pass  # Reported with recovery guidance when the cursor is used.
        if value["cursor"] is None:
            value.pop("cursor")
    if isinstance(value.get("engine"), str):
        engine = _ENGINE_ALIASES.get(value["engine"].strip().lower())
        if engine is None:
            fail("INVALID_REQUEST", "engine must be auto, builtin or mineru. All engines run locally; no parsing API is used.")
        value["engine"] = engine
    if isinstance(value.get("tier"), str):
        tier = _TIER_ALIASES.get(value["tier"].strip().lower())
        if tier is None and value["tier"].strip().lower() != "default":
            fail("INVALID_REQUEST", "tier must be adaptive (default: small local models, local VLM only for tables and formulas), standard (hybrid local VLM), advanced (local VLM with image analysis) or basic (small local models, no VLM).")
        if tier is None:
            value.pop("tier")
        else:
            value["tier"] = tier
    return value


def cursor_decode(value: Any, digest: str) -> tuple[int, int]:
    token = normalize_cursor(value)
    if token is None:
        return 0, 0
    try:
        cursor = json.loads(base64.urlsafe_b64decode(token))
        if not isinstance(cursor, dict) or cursor.get("v") != SCHEMA_VERSION or not isinstance(cursor.get("sha256"), str):
            raise ValueError
        if cursor["sha256"] != digest:
            fail("SOURCE_CHANGED", "The document changed during pagination. Read it again from the beginning.")
        return bounded_int(cursor["index"], 0, 0, MAX_UNITS), bounded_int(cursor["offset"], 0, 0, MAX_UNIT_CHARS)
    except ReaderError:
        raise
    except Exception:
        fail("INVALID_CURSOR", "The pagination cursor is not a next_cursor from this document. Omit it to start at the first unit, or pass start_unit (one-based page/slide/line) to continue.")


def navigation(document_count: int, rows: list[dict[str, Any]], truncated: bool, index: int, offset: int, cursor: str | None) -> dict[str, Any]:
    """Model-friendly position summary. ``next_start_unit`` is a plain integer
    fallback for ``next_cursor``: it restarts the unit containing the cursor,
    so it may repeat part of that unit but never skips unread text."""
    returned = [row.get("unit_index") for row in rows if isinstance(row.get("unit_index"), int)]
    return {"unit_count": document_count,
            "returned_units": [returned[0], returned[-1]] if returned else [],
            "complete_through_unit": index if truncated else document_count,
            "next_cursor": cursor,
            "next_start_unit": index + 1 if truncated else None,
            "next_resumes_mid_unit": bool(truncated and offset),
            "done": not truncated}


def cursor_encode(digest: str, index: int, offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"v": SCHEMA_VERSION, "sha256": digest, "index": index, "offset": offset}, separators=(",", ":")).encode()).decode()


def handle_request(request: Any) -> dict[str, Any]:
    document: Document | None = None
    try:
        if not isinstance(request, dict):
            fail("INVALID_REQUEST", "The request must be a JSON object.")
        request = normalize_read_request(request)
        action = request.get("action", "read")
        if action not in {"read", "asset"}:
            fail("INVALID_REQUEST", "This document operation is unsupported.")
        ocr = request.get("ocr", "off")
        if ocr not in {"auto", "off"}:
            fail("INVALID_REQUEST", "ocr must be auto or off. OCR always runs locally; no OCR service is used.")
        vision = request.get("vision", "optional")
        if vision not in {"optional", "required"}:
            fail("INVALID_REQUEST", "vision must be optional (original page images stay available for checking) or required (every page image of a read unit must be consumed by the selected model).")
        if action == "asset" and not re.fullmatch(r"[0-9a-f]{64}", str(request.get("document_sha256", ""))):
            fail("SOURCE_VERSION_REQUIRED", "A document reading version is required before opening images.")
        relative, suffix, content, digest = source_bytes(request)
        document = Document(content, suffix, ocr if action == "read" else "off", request["root"], relative,
                            vision=vision if action == "read" else "optional")
        document.recognized = RecognizedPages(request.get("recognized_folder"), digest)
        common = {"schema_version": SCHEMA_VERSION, "ok": True, "path": relative, "format": suffix.lstrip("."), "document": {"sha256": digest, "bytes": len(content), "unit_count": document.count}, "document_sha256": digest}
        if action == "asset":
            asset_id = request.get("asset_id")
            if not isinstance(asset_id, str) or len(asset_id) > 256:
                fail("INVALID_REQUEST", "The image identifier is invalid.")
            asset = document.asset(asset_id, bounded_int(request.get("max_dimension"), 1600, 128, 2048))
            return {**common, "status": "ready", "asset": asset, "warnings": document.warnings}
        max_chars = bounded_int(request.get("max_chars"), 12000, 256, 100000)
        page_budget = max_units = bounded_int(request.get("max_units"), 10, 1, 40)
        if suffix in FLOWING_FORMATS and (request.get("max_units") is None or max_units == 40):
            # max_chars bounds the text; the page budget still bounds pictures.
            max_units = MAX_FLOWING_UNITS
        # Recognizing a page takes seconds, reading one takes milliseconds. Who
        # reads a whole document says how many of the slow ones an answer may
        # have. With none, an answer ends before the first of them, even when
        # that is where it begins: it tells what the document is, at once.
        max_recognized = bounded_int(request.get("max_recognized"), MAX_UNITS, 0, 40)
        index, offset = cursor_decode(request.get("cursor"), digest)
        if request.get("start_unit") is not None:
            if request.get("cursor") is not None:
                fail("INVALID_REQUEST", "A starting position and pagination cursor cannot both be specified.")
            index = bounded_int(request["start_unit"], 1, 1, MAX_UNITS) - 1
        if index > document.count or index == document.count and offset:
            fail("POSITION_OUT_OF_RANGE", f"The requested position is after the last unit. This document has {document.count} units; use start_unit between 1 and {max(1, document.count)}.")
        begins_document = index == 0 and offset == 0
        rows: list[dict[str, Any]] = []
        remaining, pictured, recognized = max_chars, 0, 0
        while index < document.count and len(rows) < max_units and pictured < page_budget and remaining > 0:
            if rows:
                remaining -= 2  # Joining units must also respect max_chars.
                if remaining <= 0:
                    break
            document.ocr_deferred = False
            document.ocr_open = recognized < max_recognized
            pages_before = document.ocr_pages
            row = dict(document.get(index))
            # Do not advance past a page whose OCR was skipped only because
            # this request used its budget. The next cursor starts here and
            # gets a fresh budget. A single rich Office unit can itself have
            # more images than the budget; retain that unit as explicit partial.
            if document.ocr_deferred and (rows or not max_recognized):
                break
            recognized += document.ocr_pages > pages_before
            text = row["text"]
            row["unit_index"] = index + 1
            row["unit_text_sha256"] = hashlib.sha256(text.encode('utf-8')).hexdigest()
            if offset > len(text):
                # The unit text can differ between requests (for example a page
                # read with OCR, then continued with ocr=off). Restart this unit
                # instead of failing: text may repeat, but none is skipped.
                document.warn(f"Unit {index + 1} changed length since the previous page of results, so it is returned again from its beginning.")
                offset = 0
                begins_document = index == 0
            end = min(len(text), offset + remaining)
            row["text"] = text[offset:end]
            row["char_start"], row["char_end"], row["total_chars"] = offset, end, len(text)
            row["truncated_unit"] = end < len(text)
            if offset or end < len(text):
                # Full table/equation metadata must not bypass a bounded text
                # request. Their linear source text remains losslessly paged.
                row.pop("table", None)
                row.pop("equations", None)
                row["coverage"] = {**row.get("coverage", {}), "structured_content": "fragmented", "formulas_extracted": 0, "table_structure": "fragmented"}
            rows.append(row)
            pictured += bool(row["assets"])
            remaining -= end - offset
            if end < len(text):
                offset = end
                break
            index, offset = index + 1, 0
        # Cross-page furniture (watermarks, viewer chrome) repeats on nearly
        # every recognized page; a page-specific sentence does not. Removing it
        # here keeps every source unit teachable, and the original page images
        # still show the untouched artwork.
        scans = [(row, row.pop("_scan", None)) for row in rows]
        scans = [(row, scan) for row, scan in scans if scan and not row["char_start"] and not row["truncated_unit"]]
        for (row, (before, lines, shape)), dropped in zip(scans, document.furniture([scan[1] for _, scan in scans])):
            if not dropped:
                continue
            document.ocr_watermark_lines += len(dropped)
            text = before + scan_text([line for at, line in enumerate(lines) if at not in dropped], shape)
            row["text"] = text
            row["char_end"] = row["total_chars"] = len(text)
            row["unit_text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        truncated = index < document.count
        has_text = any(row["text"].strip() for row in rows)
        needs_ocr = any(row.get("status") == "needs_ocr" or (not row["text"].strip() and row["assets"] and row.get("status") != "empty") for row in rows)
        unresolved = document.unresolved | {code for row in rows for code in row.get("coverage", {}).get("unresolved", [])}
        status = "partial" if has_text and (truncated or needs_ocr or unresolved) else "ready" if has_text else "needs_ocr" if needs_ocr else "partial" if unresolved or truncated and not rows else "empty"
        vision_pending = [{"unit_index": row["unit_index"], "locator": row.get("locator", {}),
                           "asset_ids": list(row.get("coverage", {}).get("pending_visual_assets", [])),
                           "reason": "visual_content_requires_model"}
                          for row in rows if row.get("visual_pending")]
        if needs_ocr or vision_pending:
            document.warn("Image content is pending. Use read_document_image with the selected model; local MinerU is an optional Settings choice, never an automatic fallback.")
        elif document.ocr_pages + document.ocr_known:
            document.warn(f"Local OCR supplied the text of {document.ocr_pages + document.ocr_known} scanned page(s) in this result. Recognition can contain errors and formulas, tables or figures were not checked by the model; every original page image stays available to read_document_image.")
        ocr_units = sum(row.get("extraction") in {"ocr", "text+ocr"} for row in rows)
        coverage = {
            "scope": "returned_units", "document_fully_read": begins_document and not truncated and not vision_pending,
            "source_units_enumerated": begins_document and not truncated,
            "semantic_completeness": "not_guaranteed", "returned_unit_count": len(rows),
            "text_units": sum(bool(row["text"].strip()) for row in rows),
            "ocr_units": ocr_units,
            "visual_units": sum(bool(row["assets"]) for row in rows),
            "formula_count": sum(len(row.get("equations", [])) for row in rows),
            "table_count": sum(bool(row.get("table")) for row in rows),
            "visual_review_required": any(row.get("coverage", {}).get("visual_review_required", False) for row in rows),
            "unresolved": sorted(unresolved),
            "returned_locators": [row.get("locator", {}) for row in rows],
            "pending_locators": [row.get("locator", {}) for row in rows if row.get("status") in {"partial", "needs_ocr"}],
            "text_extraction_complete": not truncated and not needs_ocr and not unresolved,
            "text_layer_complete": not truncated,
            "visual_status": "pending" if vision_pending else "ocr_text_available" if ocr_units else "not_requested",
            "visual_fully_read": False if vision_pending else None,
            "vision_verification": document.vision,
            "ocr_pages": document.ocr_pages,
            "ocr_filtered_lines": document.ocr_filtered,
            "ocr_watermark_lines": document.ocr_watermark_lines,
            "ocr_deferred": bool(document.ocr_deferred),
        }
        if request.get("max_recognized") is not None and (begins_document or recognized or document.ocr_deferred):
            # The page that ended the answer is certainly one of them.
            coverage["to_recognize"] = max(document.to_recognize(index), int(document.ocr_deferred))
        next_cursor = cursor_encode(digest, index, offset) if truncated else None
        if vision_pending:
            status = "partial"
        return {**common, "status": status, "navigation": navigation(document.count, rows, truncated, index, offset, next_cursor), "text": "\n\n".join(row["text"] for row in rows), "units": rows, "truncated": truncated, "next_cursor": next_cursor, "next_start_unit": index + 1 if truncated else None, "warnings": document.warnings, "coverage": coverage,
                "visual_pending": bool(vision_pending), "vision_pending": vision_pending,
                "image_reading": "selected_model", "next_tool": "read_document_image" if vision_pending else None}
    except ReaderError as exc:
        return {"schema_version": SCHEMA_VERSION, "ok": False, "status": "error", "error": {"code": exc.code, "message": exc.message}}
    except FileNotFoundError:
        return {"schema_version": SCHEMA_VERSION, "ok": False, "status": "error", "error": {"code": "FILE_NOT_FOUND", "message": "The workspace document does not exist or was moved."}}
    except MemoryError:
        return {"schema_version": SCHEMA_VERSION, "ok": False, "status": "error", "error": {"code": "NOT_ENOUGH_MEMORY", "message": "This computer has too little free memory to read the document. Close other programs, then try again."}}
    except ImportError:
        return {"schema_version": SCHEMA_VERSION, "ok": False, "status": "error", "error": {"code": "PARSER_UNAVAILABLE", "message": "The local document reader is missing. Repair the DeepSteam runtime."}}
    except Exception as exc:
        if isinstance(exc, PermissionError) or isinstance(exc, OSError) and exc.errno:
            # The system did not hand the file over. That says nothing about what is in it.
            return {"schema_version": SCHEMA_VERSION, "ok": False, "status": "error", "error": {"code": "FILE_NOT_READABLE", "message": "The document cannot be read. Check permissions and file locks."}}
        return {"schema_version": SCHEMA_VERSION, "ok": False, "status": "error", "error": {"code": "CORRUPT_DOCUMENT", "message": "The document could not be parsed. Check its format and integrity."}}
    finally:
        if document is not None:
            document.close()


def main() -> int:
    # Library diagnostics must not leak filenames/content or corrupt JSON.
    logging.disable(logging.CRITICAL)
    request_bytes = sys.stdin.buffer.read(65537)
    if len(request_bytes) > 65536:
        response = {"ok": False, "status": "error", "error": {"code": "INVALID_REQUEST", "message": "The reading request is too large."}}
    else:
        try:
            request = json.loads(request_bytes.decode("utf-8-sig"))
        except Exception:
            request = None
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            response = handle_request(request)
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
