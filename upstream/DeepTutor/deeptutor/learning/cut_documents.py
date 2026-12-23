"""Documents that are cut into units before anybody reads them.

The document reader opens a PDF, a Word file or a text at any place. An e-book
or a web page was cut up first: by the reading library when it took the file in,
or for this reading when the file lies in a knowledge base. Its units are the
places that a lesson names.

What is read of it has the form of an answer of ``integration.workspace_documents``.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
import re
from typing import Any

from deeptutor.learning.document_pieces import PIECE_CHARS

Row = dict[str, Any]

#: A chapter of an e-book is far too long to be one passage.
_MAX_PIECE_CHARS = 2 * PIECE_CHARS
_MARKER = re.compile(r"[ \t]*\[(?:图片|Image) \d+: ([^\]\s]+)\]\n?")


def rows_of(
    units: Iterable[tuple[int, str]],
    unit: str,
    *,
    outline: Iterable[Any] = (),
    pictures: Mapping[int, Sequence[str]] | None = None,
) -> tuple[Row, ...]:
    """The numbered *units* of a document as the document reader gives a page or a paragraph.

    *unit* is what they are called; *pictures* names those of each number.
    """
    paged = unit in {"page", "slide"}
    names = {} if paged else _names(outline)
    rows: list[Row] = []
    for number, text in units:
        place: Row = {unit: number} if paged else {"unit": number}
        if number in names:
            place["section"] = names[number]
        parts = _parts(_MARKER.sub("", text).strip())
        for index, part in enumerate(parts, 1):
            locator = {**place, **({"part": str(index)} if len(parts) > 1 else {})}
            rows.append(
                {
                    "kind": unit,
                    "text": part,
                    "locator": locator,
                    "extraction": "text",
                    # Shown with the first part: nothing says where in it they are.
                    "assets": [
                        {"id": f"{number}/{name}", "mime_type": "image/png", "locator": locator}
                        for name in dict.fromkeys((pictures or {}).get(number, ()))
                        if index == 1
                    ],
                }
            )
    return tuple(rows)


def _names(outline: Iterable[Any]) -> dict[int, str]:
    """The heading of each unit. One that several chapters have goes by its chapter too."""
    # A line of the text that stands in for a heading is not one.
    entries = [
        (entry.locator, entry.level, title[:200])
        for entry in outline
        if not entry.synthesised and (title := " ".join(entry.title.split()))
    ]
    often = Counter(title for _, _, title in entries)
    names: dict[int, str] = {}
    above: list[tuple[int, str]] = []
    for locator, level, title in entries:
        while above and above[-1][0] >= level:
            above.pop()
        chapter = above[-1][1] if above and often[title] > 1 else ""
        names.setdefault(locator, f"{chapter} · {title}"[-200:] if chapter else title)
        above.append((level, title))
    return names


def _parts(text: str) -> list[str]:
    """A long unit at its paragraphs, or where that is not enough, at any place."""
    parts = [""]
    for block in re.split(r"(?<=\n)(?=\s*\S)", text):
        if parts[-1] and len(parts[-1]) + len(block) > _MAX_PIECE_CHARS:
            parts.append("")
        parts[-1] += block
    return [
        part[start : start + _MAX_PIECE_CHARS].strip()
        for part in parts
        for start in range(0, max(1, len(part)), _MAX_PIECE_CHARS)
    ]


def about(rows: Sequence[Row], *, version: str, size: int, form: str) -> dict[str, Any]:
    """What every answer says about the document of these *rows*."""
    document = {"sha256": version, "bytes": size, "unit_count": len(rows)}
    return {"ok": True, "document": document, "format": form}


def passage(
    rows: Sequence[Row],
    known: dict[str, Any],
    *,
    max_chars: int,
    start_unit: int = 1,
    cursor: str = "",
    document_sha256: str = "",
    **_page_budget: Any,
) -> dict[str, Any]:
    """The next *max_chars* characters of the document that *known* describes.

    That is the only limit: these units cost nothing to open.
    """
    if document_sha256 and document_sha256 != known["document"]["sha256"]:
        return {"ok": False, "error": {"code": "SOURCE_CHANGED"}}
    index, offset = (int(part) for part in cursor.split(":")) if cursor else (start_unit - 1, 0)
    units: list[Row] = []
    room = max_chars
    while index < len(rows) and room > 0:
        row = rows[index]
        end = min(len(row["text"]), offset + room)
        part = {**row, "text": row["text"][offset:end]}
        if offset or end < len(row["text"]):
            part.update(char_start=offset, char_end=end, total_chars=len(row["text"]))
        units.append(part)
        room -= end - offset
        if end < len(row["text"]):
            offset = end
            break
        index, offset = index + 1, 0
    more = index < len(rows)
    return {
        **known,
        "units": units,
        "truncated": more,
        "next_cursor": f"{index}:{offset}" if more else None,
        "next_start_unit": index + 1 if more else None,
        "warnings": [],
        "coverage": {"text_layer_complete": True, "unresolved": []},
    }


__all__ = ["Row", "about", "passage", "rows_of"]
