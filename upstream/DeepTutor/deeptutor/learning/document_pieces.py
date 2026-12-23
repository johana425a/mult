"""A long document in pieces that a prompt, a course or a book can use.

The reader answers in units: a page, a slide, or one line of a note. Lines are
too small to teach from and a whole book is too large for a prompt, so both ends
are handled here: neighbouring small units become one piece with one range, and
a plan is made from an overview that reaches the last page.
"""

from __future__ import annotations

import re
from typing import Any

PIECE_CHARS = 1_500
_RANGES = (
    ("line_start", "line_end"),
    ("paragraph", "paragraph_end"),
    ("row", "row_end"),
)
_HEADING = re.compile(
    r"^\s{0,3}(?:#{1,4}\s+\S|第\s*[一二三四五六七八九十百零〇0-9]+\s*[章节讲课部篇]|"
    r"[一二三四五六七八九十]{1,3}、\s*\S|[（(][一二三四五六七八九十]{1,3}[)）]\s*\S|"
    r"(?:chapter|section|unit|lecture|part)\s+\d+|\d{1,2}(?:\.\d{1,2}){0,2}[.、\s]\s*\S)",
    re.IGNORECASE,
)
#: A line that ends like a sentence is one, whatever it begins with.
_SENTENCE_END = tuple("。！？；，,;!?")
#: Of an overview, the share that shows how the document begins.
_OPENING_SHARE = 0.4


def _is_heading(line: str) -> bool:
    line = line.strip()
    return len(line) <= 80 and not line.endswith(_SENTENCE_END) and bool(_HEADING.match(line))


def pieces_of(units: list[dict[str, Any]], *, size: int = PIECE_CHARS) -> list[dict[str, Any]]:
    """Neighbouring lines, paragraphs and rows in pieces of about *size* characters.

    A page, a slide, and a unit with a picture, a table or a formula keep their
    own place. A heading begins a new piece once the piece before it is worth
    having on its own.
    """
    pieces: list[dict[str, Any]] = []
    open_piece = False
    for unit in units:
        locator = unit.get("locator") or {}
        ends = next((pair for pair in _RANGES if isinstance(locator.get(pair[0]), int)), None)
        whole = ends is None or any(unit.get(key) for key in ("assets", "table", "equations"))
        text = str(unit.get("text") or "")
        if whole:
            pieces.append(unit)
            open_piece = False
            continue
        first, last = ends
        before = pieces[-1] if open_piece else None
        joins = (
            before is not None
            and before["kind"] == unit.get("kind")
            and before["locator"].get("sheet") == locator.get("sheet")
            and before["locator"].get("part") == locator.get("part")
            and first in before["locator"]
            and before["locator"][last] <= locator[first]
            and len(before["text"]) + len(text) <= size
            and not (len(before["text"]) >= size // 3 and _is_heading(text))
        )
        if joins:
            separator = "" if before["text"].endswith("\n") or unit.get("char_start") else "\n"
            before["text"] += separator + text
            before["locator"][last] = locator.get(last, locator[first])
        else:
            pieces.append({**unit, "locator": {**locator, last: locator.get(last, locator[first])}})
            open_piece = True
    return pieces


def text_pieces(text: str, *, size: int = PIECE_CHARS) -> list[dict[str, Any]]:
    """The same for a document that was extracted as one string."""
    lines = [
        {"kind": "line", "text": line, "locator": {"line_start": number, "line_end": number}}
        for number, line in enumerate(str(text or "").splitlines(keepends=True), 1)
    ]
    pieces: list[dict[str, Any]] = []
    for piece in pieces_of(lines, size=size):
        body = piece["text"]
        pieces.extend(
            {**piece, "text": body[start : start + 2 * size]}
            for start in range(0, max(1, len(body)), 2 * size)
        )
    return [piece for piece in pieces if piece["text"].strip()]


def _lines(text: str) -> list[str]:
    lines = (" ".join(line.split()) for line in text.splitlines())
    return [line for line in lines if len(line) > 1 and not line.isdigit()]


def headings_in(text: str) -> list[str]:
    return [line for line in _lines(text) if _is_heading(line)]


def headline(text: str, limit: int = 120, *, only_headings: bool = False) -> str:
    """What a piece is about: its headings, or else its first real line."""
    said = headings_in(text) or ([] if only_headings else _lines(text)[:1])
    return " / ".join(said)[:limit]


def overview(
    pieces: list[dict[str, Any]], *, limit: int, overhead: int = 0
) -> list[dict[str, Any]]:
    """The beginning in full, then one line about each part of the rest.

    *overhead* is what the caller writes around each piece; it counts too. A route or a book was planned from the first few thousand characters: the
    preface and the table of contents of a textbook.
    """
    if sum(len(str(piece.get("text") or "")) + overhead for piece in pieces) <= limit:
        return list(pieces)
    chosen: list[dict[str, Any]] = []
    room = int(limit * _OPENING_SHARE)
    rest = 0
    for rest, piece in enumerate(pieces):
        text = str(piece.get("text") or "")
        if len(text) + overhead > room and chosen:
            break
        chosen.append({**piece, "text": text[: max(0, room - overhead)]})
        room -= len(text) + overhead
        if room <= 0:
            rest += 1
            break
    room = limit - sum(len(piece["text"]) + overhead for piece in chosen)
    lines = [(piece, headline(str(piece.get("text") or ""))) for piece in pieces[rest:]]
    lines = [(piece, line) for piece, line in lines if line]
    if not lines or room < 1:
        # One piece that is the whole document has the whole room.
        last = chosen[-1]
        whole = str(pieces[len(chosen) - 1].get("text") or "")
        last["text"] = whole[: len(last["text"]) + max(0, room)]
        return chosen
    # Every part gets its line; when there are too many, evenly spread ones do,
    # and the last part is always among them.
    usual = sum(len(line) for _, line in lines) // len(lines) + overhead
    fits = max(1, room // max(1, usual))
    if len(lines) > fits:
        step = max(1, fits - 1)
        lines = [lines[-1 - (step - place) * (len(lines) - 1) // step] for place in range(fits)]
    for place, (piece, line) in enumerate(lines):
        line = line[: max(0, room // (len(lines) - place) - overhead)]
        if not line:
            continue
        room -= len(line) + overhead
        chosen.append({"kind": piece.get("kind", "text"), "text": line, "headline": True,
                       "locator": piece.get("locator") or {}, "assets": []})
    return chosen


__all__ = ["PIECE_CHARS", "headings_in", "headline", "overview", "pieces_of", "text_pieces"]
