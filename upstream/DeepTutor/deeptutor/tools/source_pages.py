"""Pages and passages of a long attached source, sized for one tool result.

A 150,000-character document returned whole does not fit many context windows,
and it stays in the history of every later request of the conversation. A model
with a large window gets more at once: seven calls for one lecture are seven
occasions to stop before its end.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable
from itertools import groupby
import re
from typing import Any

from deeptutor.learning.corpus_index import announced_place, units_of
from deeptutor.learning.lesson_brief import place_label, places_label
from deeptutor.utils.extracted_text import CUT

SOURCE_PAGE_CHARS = 24_000
#: What a model with a window of 750,000 tokens or more gets at once.
MAX_PAGE_CHARS = 150_000
_PASSAGE_CHARS = 600
_LEAD_CHARS = _PASSAGE_CHARS // 3
_MAX_PASSAGES = 12
_MAX_TERMS = 6
_MAX_HITS_PER_TERM = 400
_WORD = re.compile(r"[a-z0-9][\w.+-]*|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
#: The lines that may say on which page the text below them stands.
_PLACE_LINE = re.compile(r"^(?:--- |\[locator=).+$", re.MULTILINE)
#: ``12``, ``12-18`` and ``第 12–18 页``.
_PAGE_RUN = re.compile(r"(\d+)(?:\s*[-–—~～至到]\s*(\d+))?")


def _places(text: str) -> list[tuple[int, tuple[str, ...]]]:
    """Where each page, slide or range of lines of *text* begins."""
    lines = ((line.start(), announced_place(line.group())) for line in _PLACE_LINE.finditer(text))
    return [(start, place) for start, place in lines if place]


def _place_at(text: str) -> Callable[[int], tuple[str, ...]]:
    """Tells for an offset in *text* where that is: ``("page", "12")``, or nothing."""
    found = _places(text)
    starts, places = [start for start, _ in found], [place for _, place in found]

    def at(offset: int) -> tuple[str, ...]:
        before = bisect_right(starts, offset)
        return places[before - 1] if before else ()

    return at


def units_read(text: str, details: dict[str, Any]) -> list[tuple[tuple[str, ...], str]]:
    """Which places of *text* a call has shown, and what of them.

    *details* is what :func:`source_page`, :func:`source_places` or
    :func:`source_passages` returned beside the text.
    """
    place_at = _place_at(text)
    if hits := details.get("hits"):
        return [(place_at(at), _passage(text, at)) for at in hits]
    start = details.get("offset")
    if start is None or not details.get("char_count"):
        return []
    return [
        (place or place_at(begin), "\n".join(lines).strip())
        for begin, end in details.get("spans") or [(start, start + details["char_count"])]
        for place, lines in units_of(text[begin:end])
    ]


def page_size(window: int) -> int:
    """How much of a source one result holds for a model with *window* tokens: a fifth of it."""
    return max(SOURCE_PAGE_CHARS, min(MAX_PAGE_CHARS, window // 5))


def source_page(
    text: str, offset: int, size: int = SOURCE_PAGE_CHARS
) -> tuple[str, dict[str, Any]]:
    """One page of ``text`` from ``offset``, ending at a line break where possible."""
    start = max(0, offset)
    the_end = (
        "The conversation keeps no more of this file. Open its `file` from the list with the "
        "file tools to read on."
        if CUT.search(text, max(0, len(text) - 2_000))
        else "This is the end of the source."
    )
    if start and start >= len(text):
        return (
            f"This source ends at character {len(text)}; nothing is left to read. {the_end}",
            {"char_count": 0, "total_chars": len(text), "offset": start, "next_offset": None},
        )
    end = _end_of_page(text, start, size, len(text))
    body = text[start:end]
    if start > 0 or end < len(text):
        rest = (
            f"This is not the whole source: call read_source with offset={end} to read on, "
            "or with query to find a passage."
            if end < len(text)
            else the_end
        )
        place = place_label(_place_at(text)(start))
        body = f"[Characters {start} to {end} of {len(text)}{place and f' (from {place})'}. {rest}]\n{body}"
    return body, {
        "char_count": end - start,
        "total_chars": len(text),
        "offset": start,
        "next_offset": end if end < len(text) else None,
    }


def _end_of_page(text: str, start: int, size: int, most: int) -> int:
    if most <= start + size:
        return most
    line = text.rfind("\n", start + size * 3 // 4, start + size)
    return line + 1 if line > start else start + size


def source_places(
    text: str, pages: str, size: int = SOURCE_PAGE_CHARS
) -> tuple[str, dict[str, Any]]:
    """The pages or slides that *pages* names, such as ``12-18, 45``, as far as they fit."""
    numbered = [
        (start, int(place[1]))
        for start, place in _places(text)
        if place[0] in {"page", "slide"} and place[1].isdigit()
    ]
    asked = [sorted((int(first), int(last or first))) for first, last in _PAGE_RUN.findall(pages)]
    wanted = [any(first <= number <= last for first, last in asked) for _, number in numbered]
    if not any(wanted):
        there = (
            f"This source has the pages {numbered[0][1]} to {numbered[-1][1]}, not {pages}."
            if numbered
            else "This source has no numbered pages. Find a passage with query, or read on with "
            "offset."
        )
        return there, {"total_chars": len(text), "matches": 0}
    starts = [*(start for start, _ in numbered), len(text)]
    spans: list[tuple[int, int]] = []
    left, rest = size, None
    for named, run in groupby(range(len(numbered)), key=wanted.__getitem__):
        if not named:
            continue
        first, *others = run
        start, end = starts[first], starts[(others or [first])[-1] + 1]
        stop = _end_of_page(text, start, left, end)
        if stop > start:
            spans.append((start, stop))
            left -= stop - start
        if stop < end:
            rest = stop
            break
    place_at = _place_at(text)
    shown = [place_at(at) for at in starts[:-1] if any(a <= at < b for a, b in spans)]
    note = f"[{places_label(shown)} of a source with {len(text)} characters."
    if rest is not None:
        note += f" The rest did not fit: call read_source with offset={rest} to read on."
    body = "\n\n".join([f"{note}]", *(text[start:end].strip() for start, end in spans)])
    return body, {
        "char_count": sum(end - start for start, end in spans),
        "total_chars": len(text),
        "offset": spans[0][0],
        "next_offset": rest,
        "spans": spans,
    }


def _written(term: str) -> re.Pattern[str]:
    """*term* as a page may hold it: the lines of a PDF end in the middle of a phrase or a word."""
    parts = []
    for char, following in zip(term, f"{term[1:]} "):
        parts.append(r"\s+" if char == " " else re.escape(char))
        if _CJK.match(char) and _CJK.match(following):
            parts.append(r"\s*")
        elif char.isalpha() and following.isalpha():
            parts.append(r"(?:-\n\s*)?")
    return re.compile("".join(parts))


def _terms(query: str, lowered: str) -> dict[str, re.Pattern[str]]:
    """What to look for: the phrase itself, else its words, rarest first."""
    phrase = _written(query)
    if phrase.search(lowered):
        return {query: phrase}
    words: set[str] = set()
    for word in _WORD.findall(query):
        if len(word) > 1 and _written(word).search(lowered):
            words.add(word)
        elif _CJK.match(word):
            # Chinese and Japanese have no spaces between words.
            words.update(map("".join, zip(word, word[1:])))
    found = {word: written for word in words if (written := _written(word)).search(lowered)}
    rarest = sorted(found, key=lambda word: (lowered.count(word), word))[:_MAX_TERMS]
    return {word: found[word] for word in rarest}


def _passage(text: str, at: int) -> str:
    start = max(0, at - _LEAD_CHARS)
    return text[start : start + _PASSAGE_CHARS].strip()


def source_passages(text: str, query: str) -> tuple[str, dict[str, Any]]:
    """The places in ``text`` that match ``query``, with offsets to read on from."""
    lowered = text.lower()
    phrase = " ".join(query.lower().split())
    terms = _terms(phrase, lowered)
    windows: dict[int, int] = {}
    for written in terms.values():
        hit, hits = written.search(lowered), 0
        while hit and hits < _MAX_HITS_PER_TERM:
            windows.setdefault(hit.start() // _PASSAGE_CHARS, hit.start())
            hit, hits = written.search(lowered, hit.start() + _PASSAGE_CHARS // 2), hits + 1
    if not windows:
        return (
            f"Nothing in this source matches {query!r} ({len(text)} characters searched). "
            "Try other words from the document, or read it with offset=0.",
            {"total_chars": len(text), "matches": 0},
        )

    def score(at: int) -> int:
        nearby = lowered[max(0, at - _LEAD_CHARS) : at + _PASSAGE_CHARS - _LEAD_CHARS]
        return sum(bool(written.search(nearby)) for written in terms.values())

    best = sorted(sorted(windows.values(), key=lambda at: (-score(at), at))[:_MAX_PASSAGES])
    found = (
        f"{len(best)} of {len(windows)} matching places for {query!r}"
        if phrase in terms
        # Places that share a word or two are not places that say it.
        else f"{query!r} does not occur in this source as written. {len(best)} of {len(windows)} "
        f"places with parts of it ({', '.join(terms)})"
    )
    parts = [
        f"[{found} in {len(text)} characters. "
        "Call read_source with an offset to read more around one.]"
    ]
    place_at = _place_at(text)
    for at in best:
        where = ", ".join(filter(None, [f"offset {max(0, at - _LEAD_CHARS)}", place_label(place_at(at))]))
        parts.append(f"--- {where} ---\n{_passage(text, at)}")
    body = "\n\n".join(parts)
    return body, {
        "char_count": len(body),
        "total_chars": len(text),
        "matches": len(windows),
        "hits": best,
    }


__all__ = [
    "SOURCE_PAGE_CHARS",
    "page_size",
    "source_page",
    "source_passages",
    "source_places",
    "units_read",
]
