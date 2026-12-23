"""Which part of the sources a prompt gets to see.

Every stage of a book shows the model a few pieces of the sources. A piece was
always the first characters of a passage: a file read as one passage contributed
its opening lines to every chapter, and a file from the workspace little more
than its own path and checksum.

A chapter is written from the pages that the outline gives for it (ADR 0098).
Among these, and among everything else in the sources, the passages are chosen
by their words, the way a lesson of a goal chooses them.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property
import re
from typing import Any

from deeptutor.learning.corpus_index import Chunk
from deeptutor.learning.lesson_brief import places_label, run_label, scores_for
from deeptutor.learning.material_notes import fitted
from deeptutor.learning.workspace_sources import render_units
from deeptutor.services.llm.context_window import current_context_window
from deeptutor.utils.passages import best_passage, tokens_in

from .models import Chapter, ExplorationReport, SourceAnchor, SourceChunk, SourcePlace

#: Stands for the text of a page that has only a picture.
PICTURE_ONLY = "[Visual source; interpret the attached image, not an empty OCR result.]"

# "[notes/酶.pdf; sha256=...; locator={"page": 3}; partial=False; extraction=text]"
_WORKSPACE_HEADER = re.compile(r"\A\[[^\n]*?; sha256=[^\n]*\]\n")
#: What is less than half as good as the best passage is about something else.
_CLOSE = 0.5
#: How much of the best score a page of the chapter has before any word is compared.
_START = 0.5
#: The rest of a room is not worth the beginning of another passage.
_SHORTEST_TOKENS = 150
#: The share of a model's window that one prompt gives to the sources.
_WINDOW_SHARE = 8


def room_for(tokens: int) -> int:
    """*tokens* for sources in one prompt, or less where the model has a small window."""
    return min(tokens, current_context_window() // _WINDOW_SHARE)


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
    return _with_origin(chunk, best_passage(source_text(chunk), query, limit))


def _with_origin(chunk: Any, text: str) -> str:
    """*text* behind the material and the page that it comes from."""
    place = getattr(chunk, "place", None)
    if place and place.name:
        return f"[{place.name} {place.label}".rstrip() + f"] {text}"
    if chunk.source != "workspace_file":
        return text
    metadata = chunk.metadata or {}
    where = " ".join(f"{key} {value}" for key, value in (metadata.get("locator") or {}).items())
    return f"[{', '.join(filter(None, (str(metadata.get('path') or chunk.ref), where)))}] {text}"


@dataclass(frozen=True)
class Passage:
    """A piece of the sources as a prompt has it."""

    chunk: SourceChunk
    text: str


@dataclass(frozen=True)
class Original:
    """The pages of one material that a chapter is written from, whole."""

    name: str
    label: str
    text: str


class ChapterSources:
    """The sources of a book as one of its chapters sees them.

    The notes on a page count as its headings. They are in the language of the
    book, so a Chinese chapter finds its pages in an English textbook too. With
    a long textbook a look-up takes a moment: make it off the event loop.
    """

    def __init__(
        self, report: ExplorationReport | None, chapter: Chapter, *, language: str
    ) -> None:
        self._chinese = str(language or "").lower().startswith("zh")
        self._subject = " ".join([chapter.title, chapter.summary, *chapter.learning_objectives])
        #: What the plan of the book said about all of its sources.
        self.summary = report.summary if report else ""
        #: The knowledge bases that have nothing more than what is here.
        self.whole_bases = report.whole_bases if report else []
        self._everything = report.chunks if report else []
        self._chunks = [
            chunk for chunk in self._everything if source_text(chunk) not in ("", PICTURE_ONLY)
        ]
        self._notes = report.page_notes if report else []
        self._order: dict[tuple[str, tuple[str, ...]], int] = {}
        for chunk in self._everything:
            if chunk.place:
                key = (chunk.place.material, tuple(chunk.place.first))
                self._order.setdefault(key, len(self._order))
        #: The pages of the chapter, by where they stand among all of them.
        self._pages = {at for place in chapter.places for at in self._span(place)}

    @property
    def any(self) -> bool:
        """Whether something has been read for the book at all."""
        return bool(self._chunks)

    def _span(self, place: SourcePlace | None) -> range:
        """Where the pages of *place* stand; nothing once the material has changed."""
        if place is None:
            return range(0)
        first = self._order.get((place.material, tuple(place.first)))
        last = self._order.get((place.material, tuple(place.last)))
        return range(0) if first is None or last is None else range(first, last + 1)

    def _on_its_pages(self, place: SourcePlace | None) -> bool:
        return not self._pages.isdisjoint(self._span(place))

    @cached_property
    def _rows(self) -> list[Chunk]:
        noted: dict[int, list[str]] = {}
        for note in self._notes:
            for at in self._span(note.place):
                noted.setdefault(at, []).append(f"{note.title} {note.text}")
        return [
            _row(
                at,
                source_text(chunk),
                [text for page in self._span(chunk.place) for text in noted.get(page, ())]
                + [chunk.query],
            )
            for at, chunk in enumerate(self._chunks)
        ]

    def passages(self, query: str, *, room: int) -> list[Passage]:
        """What the sources say about *query*, as much as fits into *room* tokens.

        In the order of the pages, so that what goes on over a page reads as one.
        """
        named = {at for at, chunk in enumerate(self._chunks) if self._on_its_pages(chunk.place)}
        most, found = room * 2 // 3, {}
        for at in self._best(self._rows, query, named):
            if room < _SHORTEST_TOKENS and found:
                break
            found[at] = within(self._rows[at].text, min(room, most), query)
            room -= tokens_in(found[at])
        return [
            Passage(self._chunks[at], _with_origin(self._chunks[at], found[at]))
            for at in sorted(found)
        ]

    def notes(self, *, about: str = "", room: int) -> list[str]:
        """What the materials say on the pages of the chapter, one line for each note.

        A chapter without pages, such as one that the learner has added, gets the
        notes that share the most words with it.
        """
        on_page = [note for note in self._notes if self._on_its_pages(note.place)]
        if not on_page:
            rows = [_row(at, note.text, [note.title]) for at, note in enumerate(self._notes)]
            on_page = [self._notes[at] for at in sorted(self._best(rows, self._subject, ()))]
        bar = "｜" if self._chinese else " | "
        lines = [bar.join(filter(None, (note.title, note.text))) for note in on_page]
        briefly = [note.title or line for note, line in zip(on_page, lines, strict=True)]
        return fitted(
            list(zip(lines, briefly, strict=True)), about=f"{about} {self._subject}", room=room
        )

    def _best(self, rows: Sequence[Chunk], query: str, named: Collection[int]) -> list[int]:
        """The *rows* that are about *query*, the best first; the *named* ones have a start."""
        scores = scores_for(rows, query, context=self._subject)
        start = _START * max(scores.values(), default=0.0) or 1.0
        total = [scores[row.chunk_id] + start * (at in named) for at, row in enumerate(rows)]
        least = _CLOSE * max(total, default=0.0)
        close = [at for at, score in enumerate(total) if score >= least > 0]
        return sorted(close, key=lambda at: -total[at])

    def originals(self) -> list[Original]:
        """All that is written on the pages of the chapter, for whoever asks about them."""
        materials: dict[str, list[SourceChunk]] = {}
        for chunk in self._chunks:
            if self._on_its_pages(chunk.place):
                materials.setdefault(chunk.place.material, []).append(chunk)
        return [
            Original(
                name=chunks[0].place.name,
                label=places_label(
                    dict.fromkeys(tuple(chunk.place.first) for chunk in chunks),
                    chinese=self._chinese,
                ),
                text=_whole(chunks),
            )
            for chunks in materials.values()
        ]

    def pictures(self) -> Iterator[tuple[SourceChunk, dict[str, Any]]]:
        """The pictures on the pages of the chapter, each with the page it is on."""
        for chunk in self._everything:
            if self._on_its_pages(chunk.place):
                for asset in chunk.metadata.get("assets") or []:
                    yield chunk, asset

    def anchors(self, passages: Iterable[Passage]) -> list[SourceAnchor]:
        """Where *passages* stand: neighbouring pages of a material as one, each only once."""
        pages: dict[int, SourceChunk] = {}
        others: dict[tuple[str, str], SourceChunk] = {}
        for chunk in (passage.chunk for passage in passages):
            if chunk.place:
                pages.setdefault(self._span(chunk.place)[0], chunk)
            else:
                others.setdefault((chunk.kb_name, chunk.ref or chunk.chunk_id), chunk)
        runs: list[list[SourceChunk]] = []
        for at in sorted(pages):
            before = pages.get(at - 1)
            if before and before.place.material == pages[at].place.material:
                runs[-1].append(pages[at])
            else:
                runs.append([pages[at]])
        return [
            *(_anchor(run[0], self._run(run[0].place, run[-1].place)) for run in runs),
            *(_anchor(chunk) for chunk in others.values()),
        ]

    def _run(self, first: SourcePlace, last: SourcePlace) -> SourcePlace:
        label = run_label([first.first, last.last], chinese=self._chinese) or first.label
        return first.model_copy(update={"last": last.last, "label": label})


def _whole(chunks: Sequence[SourceChunk]) -> str:
    """The text of *chunks* of one material, each page below its number."""
    if chunks[0].source != "workspace_file":
        return "\n\n".join(chunk.text for chunk in chunks)
    units = [{"locator": {}, **chunk.metadata, "text": source_text(chunk)} for chunk in chunks]
    digest = str(chunks[0].metadata.get("document_sha256") or "")
    return render_units(chunks[0].place.name, digest, units, partial=False)


def _row(at: int, text: str, headings: Iterable[str]) -> Chunk:
    """A text as the ranking of a lesson takes it, under its number here."""
    return Chunk(
        chunk_id=str(at),
        chapter_id="",
        source_id="",
        heading_path=tuple(filter(None, headings)),
        order=at,
        start_line=0,
        end_line=0,
        text=text,
    )


def within(text: str, room: int, query: str) -> str:
    """The part of *text* about *query* that has *room* tokens."""
    size = tokens_in(text)
    return text if size <= room else best_passage(text, query, len(text) * room // size)


def _anchor(chunk: SourceChunk, place: SourcePlace | None = None) -> SourceAnchor:
    return SourceAnchor(
        kind=chunk.source or "kb",
        kb_name=str(chunk.kb_name or "")[:120],
        ref=str(chunk.ref or chunk.chunk_id or "")[:200],
        snippet=source_text(chunk)[:300],
        place=place,
    )


__all__ = [
    "PICTURE_ONLY",
    "ChapterSources",
    "Original",
    "Passage",
    "balanced_slice",
    "best_passage",
    "excerpt_of",
    "room_for",
    "source_text",
    "within",
]
