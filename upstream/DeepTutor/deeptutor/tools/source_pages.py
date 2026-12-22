"""Pages and passages of a long attached source, sized for one tool result.

A 150,000-character document returned whole does not fit many context windows,
and it stays in the history of every later request of the conversation.
"""

from __future__ import annotations

import re
from typing import Any

SOURCE_PAGE_CHARS = 24_000
_PASSAGE_CHARS = 600
_LEAD_CHARS = _PASSAGE_CHARS // 3
_MAX_PASSAGES = 12
_MAX_TERMS = 6
_MAX_HITS_PER_TERM = 400
_WORD = re.compile(r"[a-z0-9][\w.+-]*|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def source_page(text: str, offset: int) -> tuple[str, dict[str, Any]]:
    """One page of ``text`` from ``offset``, ending at a line break where possible."""
    start = max(0, offset)
    if start and start >= len(text):
        return (
            f"This source ends at character {len(text)}; nothing is left to read.",
            {"char_count": 0, "total_chars": len(text), "offset": start, "next_offset": None},
        )
    end = min(len(text), start + SOURCE_PAGE_CHARS)
    if end < len(text):
        line = text.rfind("\n", start + SOURCE_PAGE_CHARS * 3 // 4, end)
        end = line + 1 if line > start else end
    body = text[start:end]
    if start > 0 or end < len(text):
        rest = (
            f"This is not the whole source: call read_source with offset={end} to read on, "
            "or with query to find a passage."
            if end < len(text)
            else "This is the end of the source."
        )
        body = f"[Characters {start} to {end} of {len(text)}. {rest}]\n{body}"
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
    for at in best:
        start = max(0, at - _LEAD_CHARS)
        parts.append(f"--- offset {start} ---\n{text[start : start + _PASSAGE_CHARS].strip()}")
    body = "\n\n".join(parts)
    return body, {"char_count": len(body), "total_chars": len(text), "matches": len(windows)}


__all__ = ["SOURCE_PAGE_CHARS", "source_page", "source_passages"]
