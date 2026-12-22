"""Cut the shared document reader's rows into units a person can read.

The shared reader returns one row per Word paragraph, worksheet row or slide,
because that is what a citation needs. As reading units, those rows made a Word
file a stack of one-line sections, each opened by a line such as
``[Source location: paragraph=3]``. Here paragraphs become sections of a normal
reading length, headings keep their level, and every slide stays one unit.

What the reader could not turn into text is still written down for the model,
at the end of the first unit. The page keeps those lines out of sight and says
the same thing in the learner's language (``web/lib/reading-service-lines.ts``).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
import io
import logging
from pathlib import Path
import re
from typing import Any

from deeptutor.reading.extract import MediaItem
from deeptutor.reading.models import OutlineEntry

logger = logging.getLogger(__name__)

# A heading opens a new section once the running one holds this much. Below it
# a file with a heading per question would again be cut into single lines.
MIN_SECTION_CHARS = 700
# One request carries at most this many pictures of the open unit
# (``reading_image_budget``); a fifth would be on the page and not be seen.
MAX_SECTION_PICTURES = 4

_LOCATOR_WARNING = re.compile(r"^(?:--- (?:Page|Slide) \d+ ---|\[Source location: [^\]]*\]) ")


@dataclass
class _Section:
    blocks: list[str] = field(default_factory=list)
    rows: list[int] = field(default_factory=list)
    headings: list[tuple[int, str]] = field(default_factory=list)
    label: str = ""
    size: int = 0
    pictures: int = 0


def word_headings(source: Path) -> dict[int, int]:
    """Heading level by paragraph number, numbered as the shared reader does.

    The shared reader does not report styles. A file whose styles cannot be read
    simply has no headings: sections are then cut by length alone.
    """
    try:
        from docx import Document
        from docx.oxml.ns import qn

        document = Document(io.BytesIO(source.read_bytes()))
        styles = {style.style_id: style for style in document.styles}
        levels: dict[int, int] = {}
        for number, paragraph in enumerate(_body_paragraphs(document.element.body), start=1):
            properties = paragraph.find(qn("w:pPr"))
            style = properties.find(qn("w:pStyle")) if properties is not None else None
            level = _style_level(styles.get(style.get(qn("w:val"))) if style is not None else None)
            if level:
                levels[number] = level
        return levels
    except Exception:
        logger.debug("Word headings are unavailable", exc_info=True)
        return {}


def _body_paragraphs(container: Any) -> Iterator[Any]:
    for child in container:
        name = str(child.tag).rsplit("}", 1)[-1]
        if name == "p":
            yield child
        elif name not in {"tbl", "sectPr", "del", "moveFrom", "sdtPr", "sdtEndPr"}:
            yield from _body_paragraphs(child)


def _style_level(style: Any) -> int:
    """Level of a built-in heading style, also through styles based on one."""
    for _ in range(10):
        if style is None:
            return 0
        # Built-in names stay English in the file whatever language Word runs in.
        name = str(style.name or "").strip().lower()
        if name == "title":
            return 1
        heading = re.fullmatch(r"heading ([1-9])", name)
        if heading:
            return min(6, int(heading.group(1)))
        style = getattr(style, "base_style", None)
    return 0


def cut_office_units(
    source: Path, result: dict[str, Any], *, target_chars: int, hard_chars: int
) -> tuple[tuple[str, ...], tuple[OutlineEntry, ...], tuple[MediaItem, ...]]:
    """Units, outline and pictures of one Word, PowerPoint, Excel or image file."""
    rows = result["units"]
    suffix = source.suffix.lower()
    pictures: dict[int, list[dict[str, Any]]] = {}
    numbers: dict[str, int] = {}
    for picture in result["images"]:
        numbers.setdefault(picture["name"], len(numbers) + 1)
        pictures.setdefault(picture["unit_index"], []).append(picture)

    headings = word_headings(source) if suffix == ".docx" else {}
    sections: list[_Section] = []
    current: _Section | None = None
    place: object = None

    for index, row in enumerate(rows):
        locator = row.get("locator") or {}
        text = str(row.get("text") or "").strip("\n")
        if not text.strip():
            text = ""
        row_pictures = pictures.get(index, [])
        if suffix != ".pptx" and not text and not row_pictures:
            continue
        level = headings.get(int(locator.get("paragraph") or 0), 0) if text else 0
        # Headers, footers and notes follow the body, a new sheet its own table.
        here = locator.get("section") or locator.get("sheet") or ""
        full = current is not None and (
            current.size >= target_chars
            or current.size + len(text) > hard_chars
            or current.pictures + len(row_pictures) > MAX_SECTION_PICTURES
        )
        if (
            current is None
            or suffix == ".pptx"
            or here != place
            or full
            or (level and current.size >= MIN_SECTION_CHARS)
        ):
            current = _Section()
            sections.append(current)
            if locator.get("sheet") and here != place:
                current.blocks.append(f"## {locator['sheet']}")
                current.headings.append((2, str(locator["sheet"])))
        place = here
        markers = [f"[图片 {numbers[p['name']]}: {p['name']}]" for p in row_pictures]
        if level:
            title = " ".join(text.split())
            text = f"{'#' * level} {title}"
            current.headings.append((level, title))
        for piece_index, piece in enumerate(_pieces(text, hard_chars)):
            if piece_index:
                current = _Section()
                sections.append(current)
            current.blocks.append(piece)
            current.size += len(piece)
            # A picture's stand-in text is addressed to the model.
            if not current.label and not row.get("text_is_placeholder"):
                current.label = _label(piece)
        current.blocks.extend(markers)
        current.pictures += len(markers)
        current.rows.append(index)

    separator = "\n" if suffix == ".xlsx" else "\n\n"
    units = [separator.join(block for block in section.blocks if block) for section in sections]
    media = tuple(
        MediaItem(
            name=picture["name"], mime_type=picture["mime_type"], data=picture["data"], locator=locator
        )
        for locator, section in enumerate(sections, start=1)
        for index in section.rows
        for picture in pictures.get(index, [])
    )
    notes = _notes(result.get("warnings") or [], rows, sections)
    if notes and units:
        units[0] += "\n\n[Document reading notes]\n" + "\n".join(f"- {note}" for note in notes)
    return tuple(units), _outline(sections), media


def _pieces(text: str, limit: int) -> list[str]:
    """Break one over-long paragraph or table, at a line end where there is one."""
    if len(text) <= limit:
        return [text] if text else []
    pieces = []
    while len(text) > limit:
        cut = text.rfind("\n", 1, limit)
        if cut < limit // 2:
            ends = [text.rfind(mark, 1, limit) for mark in "。！？；.!?; "]
            cut = max(ends) + 1
        if cut < limit // 2:
            cut = limit
        pieces.append(text[:cut].strip("\n"))
        text = text[cut:].lstrip("\n")
    if text.strip():
        pieces.append(text)
    return pieces


def _notes(warnings: list[str], rows: list[dict[str, Any]], sections: list[_Section]) -> list[str]:
    """Reading notes, with units in place of the row numbers nobody sees."""
    notes = [note for note in warnings if not _LOCATOR_WARNING.match(note)]
    partial = [
        str(number)
        for number, section in enumerate(sections, start=1)
        if any(rows[index].get("status") == "partial" for index in section.rows)
    ]
    if partial:
        notes.append(
            f"Incomplete extraction in unit {', '.join(partial)}. Check the original pictures there."
        )
    return notes


def _label(text: str) -> str:
    line = " ".join(text.split("\n", 1)[0].split()).lstrip("# ")
    return line if len(line) <= 90 else line[:89].rstrip() + "…"


def _outline(sections: list[_Section]) -> tuple[OutlineEntry, ...]:
    """The file's own headings, or the first words of each unit without them."""
    if sum(len(section.headings) for section in sections) > 1:
        return tuple(
            OutlineEntry(locator=locator, title=title, level=level)
            for locator, section in enumerate(sections, start=1)
            for level, title in section.headings
        )
    return tuple(
        OutlineEntry(locator=locator, title=section.label, level=1, synthesised=True)
        for locator, section in enumerate(sections, start=1)
    )
