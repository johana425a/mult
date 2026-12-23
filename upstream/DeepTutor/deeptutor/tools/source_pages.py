"""Pages and passages of a long attached source, sized for one tool result.

A 150,000-character document returned whole does not fit many context windows,
and it stays in the history of every later request of the conversation. A model
with a large window gets more at once: seven calls for one lecture are seven
occasions to stop before its end.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable
import re
from typing import Any

from deeptutor.learning.corpus_index import announced_place, units_of
from deeptutor.learning.lesson_brief import place_label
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


def _place_at(text: str) -> Callable[[int], tuple[str, ...]]:
    """Tells for an offset in *text* where that is: ``("page", "12")``, or nothing."""
    starts, places = [], []
    for line in _PLACE_LINE.finditer(text):
        if place := announced_place(line.group()):
            starts.append(line.start())
            places.append(place)

    def at(offset: int) -> tuple[str, ...]:
        before = bisect_right(starts, offset)
        return places[before - 1] if before else ()

    return at


def units_read(text: str, details: dict[str, Any]) -> list[tuple[tuple[str, ...], str]]:
    """Which places of *text* a call has shown, and what of them.

    *details* is what :func:`source_page` or :func:`source_passages` returned
    beside the text.
    """
    place_at = _place_at(text)
    if hits := details.get("hits"):
        return [(place_at(at), _passage(text, at)) for at in hits]
    start = details.get("offset")
    if start is None or not details.get("char_count"):
        return []
    units = units_of(text[start : start + details["char_count"]])
    return [(place or place_at(start), "\n".join(lines).strip()) for place, lines in units]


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
    end = min(len(text), start + size)
    if end < len(text):
        line = text.rfind("\n", start + size * 3 // 4, end)
        end = line + 1 if line > start else end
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


def _terms(query: str, lowered: str) -> list[str]:
    """What to look for: the phrase itself, else its words, rarest first."""
    if query in lowered:
        return [query]
    terms: set[str] = set()
    for word in _WORD.findall(query):
        if len(word) > 1 and word in lowered:
            terms.add(word)
        elif _CJK.match(word):
            # Chinese and Japanese have no spaces between words.
            terms.update(pair for pair in map("".join, zip(word, word[1:])) if pair in lowered)
    return sorted(terms, key=lambda term: (lowered.count(term), term))[:_MAX_TERMS]


def _passage(text: str, at: int) -> str:
    start = max(0, at - _LEAD_CHARS)
    return text[start : start + _PASSAGE_CHARS].strip()


def source_passages(text: str, query: str) -> tuple[str, dict[str, Any]]:
    """The places in ``text`` that match ``query``, with offsets to read on from."""
    lowered = text.lower()
    terms = _terms(" ".join(query.lower().split()), lowered)
    windows: dict[int, int] = {}
    for term in terms:
        at, hits = lowered.find(term), 0
        while at >= 0 and hits < _MAX_HITS_PER_TERM:
            windows.setdefault(at // _PASSAGE_CHARS, at)
            at, hits = lowered.find(term, at + _PASSAGE_CHARS // 2), hits + 1
    if not windows:
        return (
            f"Nothing in this source matches {query!r} ({len(text)} characters searched). "
            "Try other words from the document, or read it with offset=0.",
            {"total_chars": len(text), "matches": 0},
        )

    def score(at: int) -> int:
        nearby = lowered[max(0, at - _LEAD_CHARS) : at + _PASSAGE_CHARS - _LEAD_CHARS]
        return sum(term in nearby for term in terms)

    best = sorted(sorted(windows.values(), key=lambda at: (-score(at), at))[:_MAX_PASSAGES])
    parts = [
        f"[{len(best)} of {len(windows)} matching places for {query!r} in {len(text)} characters. "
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


__all__ = ["SOURCE_PAGE_CHARS", "page_size", "source_page", "source_passages", "units_read"]
