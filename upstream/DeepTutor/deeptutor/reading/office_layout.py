"""Lay a Word, Excel, PowerPoint or picture file out for reading.

The shared document reader returns one row for every paragraph, table, worksheet
row or slide. As reading units they gave a handout one paragraph per page, and a
table of contents that listed "paragraph 1, paragraph 2". A learner reads
sections, so rows are gathered the way the source groups them: under its
headings, on its sheets, on its slides.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from deeptutor.reading.models import OutlineEntry

OFFICE_EXTRACTOR = "shared-office"
# Written before sections existed: one unit for each row of the reader.
LEGACY_OFFICE_EXTRACTOR = "shared-local"
OFFICE_SUFFIXES = frozenset({".docx", ".pptx", ".xlsx"})
SECTION_CHARS = 2800
# A heading opens a new section once the current one is worth a page of its own.
MIN_SECTION_CHARS = 700
MAX_BLOCK_CHARS = 4200

# What the text view cannot show, by the start of the reader's own warning. The
# interface has a sentence for each code (web/lib/reading-notes.ts).
READING_NOTES = {
    "slides_text": "Slides are read as text, tables, notes and pictures, not in their original layout.",
    "sheet_values": "Worksheets are read as cell values and formula text; formulas are not recalculated.",
    "objects_left_out": "Some formulas, charts or embedded objects may be incomplete.",
    "pictures_left_out": "Some pictures of the file are not shown.",
}
_WARNINGS = {
    "PPTX returns": "slides_text",
    "Worksheet reading returns": "sheet_values",
    "Word contains": "objects_left_out",
    "Some Word formulas retain": "objects_left_out",
    "Image previews reached": "pictures_left_out",
    "Some embedded images cannot": "pictures_left_out",
    "Some image references exceed": "pictures_left_out",
    "The Office document contains externally linked images": "pictures_left_out",
    "The document contains oversized images": "pictures_left_out",
}


@dataclass(frozen=True, slots=True)
class Layout:
    units: tuple[str, ...]
    outline: tuple[OutlineEntry, ...]
    # The 1-based unit of every source row.
    placement: tuple[int, ...]


def reading_notes(warnings: Iterable[str]) -> tuple[str, ...]:
    codes = (
        code
        for warning in warnings
        for start, code in _WARNINGS.items()
        if warning.startswith(start)
    )
    return tuple(dict.fromkeys(codes))


def lay_out(
    rows: Sequence[Mapping[str, Any]], pictures: Mapping[int, Sequence[str]], suffix: str
) -> Layout:
    """Gather *rows* into units; ``pictures`` maps a row to its picture markers."""
    blocks = [
        "\n".join([*filter(None, [_text(row)]), *pictures.get(index, ())])
        for index, row in enumerate(rows)
    ]
    if suffix == ".docx":
        return _document(rows, blocks)
    if suffix == ".xlsx":
        return _workbook(rows, blocks)
    # A slide or a picture stays a unit of its own.
    return Layout(tuple(blocks), (), tuple(range(1, len(rows) + 1)))


def _text(row: Mapping[str, Any]) -> str:
    # The stand-in for a picture without text is an instruction to a model.
    return "" if row.get("text_is_placeholder") else str(row.get("text") or "").strip("\n")


def _document(rows: Sequence[Mapping[str, Any]], blocks: Sequence[str]) -> Layout:
    units: list[str] = []
    outline: list[OutlineEntry] = []
    placement: list[int] = []
    current: list[str] = []
    size = body = 0

    def close() -> None:
        nonlocal size, body
        if current:
            units.append("\n\n".join(current))
        current.clear()
        size = body = 0

    in_supplement = False
    for row, block in zip(rows, blocks, strict=True):
        level = int(row.get("heading_level") or 0)
        supplement = row.get("kind") == "document_supplement"
        # Headings that follow one another stay with the text below them.
        if (level and body and size >= MIN_SECTION_CHARS) or (supplement and not in_supplement):
            close()
        in_supplement = supplement
        if not level and body and size + len(block) > MAX_BLOCK_CHARS:
            close()
        placement.append(len(units) + 1)
        if not block:
            continue
        if level:
            title = " ".join(_text(row).split())
            outline.append(OutlineEntry(locator=len(units) + 1, title=title, level=level))
            block = f"{'#' * min(level, 6)} {title}" + block[len(_text(row)) :]
        current.append(block)
        size += len(block)
        body += not level
        if body and size >= SECTION_CHARS:
            close()
    close()
    last = max(len(units), 1)
    return Layout(tuple(units), tuple(outline), tuple(min(unit, last) for unit in placement))


def _workbook(rows: Sequence[Mapping[str, Any]], blocks: Sequence[str]) -> Layout:
    """One worksheet after another; a long one continues in the next section."""
    sections: list[tuple[str, list[int], list[str]]] = []
    placement: list[int] = []
    size = 0
    for row, block in zip(rows, blocks, strict=True):
        locator = row.get("locator") or {}
        sheet, number = str(locator.get("sheet") or ""), int(locator.get("row") or 0)
        if not sections or sections[-1][0] != sheet or size + len(block) > SECTION_CHARS:
            sections.append((sheet, [], []))
            size = 0
        if block.strip():
            sections[-1][1].append(number)
            sections[-1][2].append(block)
            size += len(block) + 1
        placement.append(len(sections))
    kept = [index for index, section in enumerate(sections) if section[2]]
    names = [sections[index][0] for index in kept]
    units, outline = [], []
    for index in kept:
        sheet, numbers, lines = sections[index]
        title = sheet if names.count(sheet) == 1 else f"{sheet} ({numbers[0]}–{numbers[-1]})"
        units.append(f"# {title}\n\n" + "\n".join(lines))
        outline.append(OutlineEntry(locator=len(units), title=title))
    moved = {old + 1: sum(k <= old for k in kept) or 1 for old in range(len(sections))}
    return Layout(tuple(units), tuple(outline), tuple(moved[unit] for unit in placement))


__all__ = [
    "LEGACY_OFFICE_EXTRACTOR",
    "Layout",
    "OFFICE_EXTRACTOR",
    "OFFICE_SUFFIXES",
    "READING_NOTES",
    "lay_out",
    "reading_notes",
]
