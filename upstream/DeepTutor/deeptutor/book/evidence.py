"""Which part of the sources a prompt gets to see.

Every stage of a book shows the model a few short pieces of the sources. A piece
was always the first characters of a passage: a file read as one passage
contributed its opening lines to every chapter, and a file from the workspace
little more than its own path and checksum.
"""

from __future__ import annotations

import re
from typing import Any

from deeptutor.reading.search import terms_of

from .models import SourceChunk

# "[notes/酶.pdf; sha256=...; locator={"page": 3}; partial=False; extraction=text]"
_WORKSPACE_HEADER = re.compile(r"\A\[[^\n]*?; sha256=[^\n]*\]\n")


def balanced_slice(chunks: list[SourceChunk], *, limit: int) -> list[SourceChunk]:
    """Pick ``limit`` chunks with every source represented.

    Ranking is only meaningful *within* one engine, so we rank inside each
    source and then take round-robin across them. A global sort by ``score``
    handed the whole slice to whichever backend happened to emit the largest
    numbers, which silently dropped notebooks, chat excerpts and any KB on a
    different scoring scale out of the synthesis input entirely.
    """
    if len(chunks) <= limit:
        return list(chunks)

    by_source: dict[str, list[SourceChunk]] = {}
    for chunk in chunks:
        file = chunk.ref if chunk.source == "workspace_file" else chunk.kb_name
        by_source.setdefault(f"{chunk.source}/{file or ''}", []).append(chunk)

    picked: list[SourceChunk] = []
    share = limit // len(by_source) + 1
    groups = [_across(group, share) for group in by_source.values()]
    depth = 0
    while len(picked) < limit and any(depth < len(g) for g in groups):
        for group in groups:
            if depth < len(group):
                picked.append(group[depth])
                if len(picked) == limit:
                    break
        depth += 1
    return picked


def _across(group: list[SourceChunk], count: int) -> list[SourceChunk]:
    """The best *count* chunks first; unranked ones spread over the whole source.

    The pages of a document carry no score. The first few of them are its cover
    and its table of contents, not its subject.
    """
    ranked = sorted(group, key=lambda chunk: -chunk.score)
    if len(group) <= count or any(chunk.score for chunk in group):
        return ranked
    spread = [group[index * len(group) // count] for index in range(count)]
    chosen = {id(chunk) for chunk in spread}
    return [*spread, *(chunk for chunk in group if id(chunk) not in chosen)]


def source_text(chunk: Any) -> str:
    """The words of a chunk without the bookkeeping line in front of them."""
    text = (chunk.text or "").strip()
    if chunk.source == "workspace_file":
        text = _WORKSPACE_HEADER.sub("", text, count=1)
    return text


def excerpt_of(chunk: Any, *, limit: int, query: str = "") -> str:
    """At most *limit* characters of a chunk: the part that is about *query*."""
    text = best_passage(source_text(chunk), query, limit)
    if chunk.source != "workspace_file":
        return text
    metadata = chunk.metadata or {}
    place = " ".join(f"{key} {value}" for key, value in (metadata.get("locator") or {}).items())
    return f"[{', '.join(filter(None, (str(metadata.get('path') or chunk.ref), place)))}] {text}"


def best_passage(text: str, query: str, limit: int) -> str:
    """The stretch of *text* that shares the most words with *query*."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    terms = terms_of(query)
    start = 0
    if terms:
        lowered = text.lower()
        step = max(1, limit // 2)
        start = max(
            range(0, max(1, len(text) - step), step),
            key=lambda at: (sum(term in lowered[at : at + limit] for term in terms), -at),
        )
    if start:
        # Begin with a sentence, when one begins nearby.
        window = text[start : start + limit // 4]
        opening = re.search(r"[\n。！？.!?]\s*", window)
        start += opening.end() if opening else 0
    piece = text[start : start + limit].rstrip()
    return ("…" if start else "") + piece + ("…" if start + limit < len(text) else "")


__all__ = ["balanced_slice", "best_passage", "excerpt_of", "source_text"]
