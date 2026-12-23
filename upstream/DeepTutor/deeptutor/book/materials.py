"""What the learner chose for a book, from the first page to the last.

The chapters of a book were planned from 24 passages of 320 characters. Now the
model takes notes on all of the materials
(:mod:`~deeptutor.learning.material_notes`), the chapters are planned from these
notes, and each one names the pages that it is written from (ADR 0098).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from deeptutor.learning.corpus_index import place_of
from deeptutor.learning.lesson_brief import place_label
from deeptutor.learning.material_notes import (
    Notes,
    PageIndex,
    Pages,
    Reading,
    Tell,
    letter_of,
    read_materials,
)
from deeptutor.learning.models import SourcePlace
from deeptutor.learning.workspace_sources import render_units

from .evidence import PICTURE_ONLY
from .models import BookInputs, Chapter, PageNote, SelectedText, SourceChunk

#: A long textbook takes the model some minutes, and nobody has to watch. What is
#: not read by then is planned from its headings, and the book says so.
WAIT_SECONDS = 900.0
#: What is kept of a page that a plan had whole.
_PAGE_CHARS = 600
#: Enough to tell the pages of an index from a topic that the outline has missed.
_MOST_TITLES = 3

_SAY = {
    "zh": {
        "rules": (
            "[资料笔记]\n"
            "下面是对全部资料从第一页到最后一页的笔记。照着全部笔记来设计章节，"
            "不要只看前面几章，也不要凭记忆。\n"
            "- 字母代表资料，数字是页码：A12-14 就是资料 A 的第 12 到 14 页。"
            "每一章都在 \"source_pages\" 里写明它照着哪几页写，例如 [\"A12-40\", \"B3\"]。"
            "写这一章时先翻开的就是这几页。\n"
            "- 资料里属于本书范围的内容都要有章节来讲。章节不够用时，把相近的内容并到一章里，"
            "不要把后面的内容丢掉。\n"
            "- 和本书无关的页（封面、目录、索引、超出范围的内容）不用放进任何一章。\n"
            "- 这些是笔记，不是原文。A12-14 这样的编号只写在 \"source_pages\" 里，"
            "标题和摘要里不要出现。"
        ),
        "pages": "（{count} 页）",
        "passages": "（没有页码，数字是段落的编号）",
        "skimmed": "（{places} 没有通读，只有标题。）",
        "chat": "对话记录",
        "selected": "所选资料",
        "loose": "没有任何一章用到的页：{pages}",
        "bare": "没有写明资料页的章：{titles}",
        "comma": "、",
    },
    "en": {
        "rules": (
            "[Notes on the materials]\n"
            "These are notes on all of the materials, from the first page to the last. Design the "
            "chapters from all of them, not from the first pages and not from memory.\n"
            "- A letter is a material and the numbers are its pages: A12-14 is pages 12 to 14 of "
            "material A. Every chapter names the pages it is written from in \"source_pages\", "
            "such as [\"A12-40\", \"B3\"]. These pages are opened first when it is written.\n"
            "- Everything in the materials that belongs to this book has a chapter. When there are "
            "not enough chapters, put related topics into one, and never drop the later ones.\n"
            "- Pages that have nothing to do with the book (a cover, a table of contents, an "
            "index, topics outside its scope) belong to no chapter.\n"
            "- These are notes and not the text. Names like A12-14 only go into \"source_pages\", "
            "never into a title or a summary."
        ),
        "pages": " ({count} pages)",
        "passages": " (no pages; the numbers are those of its passages)",
        "skimmed": "({places}: only the headings, nobody has read the text.)",
        "chat": "Conversation",
        "selected": "Selected materials",
        "loose": "Pages that no chapter uses: {pages}",
        "bare": "Chapters that name no pages: {titles}",
        "comma": ", ",
    },
}


class BookMaterials:
    """The texts behind a book, and the notes on them as far as they have been read.

    It takes long texts apart: make it off the event loop.
    """

    def __init__(self, inputs: BookInputs, *, language: str) -> None:
        self._language = "zh" if str(language or "").lower().startswith("zh") else "en"
        self._chinese = self._language == "zh"
        self._say = _SAY[self._language]
        files = {
            str(row.get("id") or f"file-{at}"): row
            for at, row in enumerate(inputs.source_refs)
            if row.get("kind") == "workspace_file" and row.get("available")
        }
        others = {row.id: row for row in _others(inputs, self._say) if row.text.strip()}
        self._files = files
        self._names = {sid: str(row.get("label") or "") for sid, row in files.items()}
        self._names |= {sid: row.name for sid, row in others.items()}
        self._texts = {sid: _rendered(row.get("metadata") or {}) for sid, row in files.items()}
        self._texts |= {sid: row.text for sid, row in others.items()}
        self._index = PageIndex(self._texts)
        #: All of them, for every later step to look things up in.
        self.chunks = [chunk for sid, row in files.items() for chunk in self._units(sid, row)]
        self.chunks += [chunk for sid in others for chunk in self._passages(sid)]
        self._reading: Reading | None = None
        self._notes = Notes()

    # -- their text ------------------------------------------------------------

    def _units(self, sid: str, source: dict[str, Any]) -> Iterator[SourceChunk]:
        """A file as the reader divided it, with what is known about each place."""
        metadata = source.get("metadata") or {}
        about = {
            "workspace_id": metadata.get("workspace_id"),
            "content_workspace_id": metadata.get(
                "content_workspace_id", metadata.get("workspace_id")
            ),
            "path": metadata.get("path"),
            "document_sha256": metadata.get("document_sha256"),
            "partial": bool(metadata.get("partial")),
            "warnings": metadata.get("warnings") or [],
            **{key: metadata[key] for key in ("material_id", "kb_name") if key in metadata},
        }
        for at, unit in enumerate(metadata.get("units") or []):
            text, assets = str(unit.get("text") or "").strip(), unit.get("assets") or []
            if not text and not assets:
                continue
            locator = unit.get("locator") or {}
            yield SourceChunk(
                chunk_id=f"workspace::{sid}::{at}",
                kb_name=str(metadata.get("kb_name") or ""),
                source="workspace_file",
                ref=str(metadata.get("path") or source.get("source_id") or ""),
                text=text or PICTURE_ONLY,
                place=self._place_of(sid, locator),
                metadata={
                    **about,
                    "locator": locator,
                    "assets": assets,
                    "extraction": unit.get("extraction", "text"),
                    **{key: unit[key] for key in ("coverage", "equations", "table") if key in unit},
                },
            )

    def _place_of(self, sid: str, locator: dict[str, Any]) -> SourcePlace | None:
        place = list(place_of(locator))
        if not place:
            return None
        label = place_label(place, chinese=self._chinese)
        return SourcePlace(
            source_id=sid,
            material=sid,
            name=self._names[sid],
            label=label,
            first=place,
            last=place,
        )

    def _passages(self, sid: str) -> Iterator[SourceChunk]:
        for stretch in self._index.of(sid):
            yield SourceChunk(
                chunk_id=f"selected::{sid}::{stretch.number}",
                source="notebook",
                ref=self._names[sid][:200],
                text=stretch.text,
                place=self._place(Pages((stretch,))),
            )

    def _place(self, pages: Pages) -> SourcePlace:
        return pages.place(
            # Only a file has an original that the reader can open.
            source_id=pages.material if pages.material in self._files else "",
            name=self._names[pages.material],
            chinese=self._chinese,
        )

    # -- the notes ---------------------------------------------------------------

    async def begin(self) -> None:
        """Have the model read all of them, and return at once."""
        if self._texts:
            self._reading = await read_materials(self._texts, self._names, language=self._language)
            self._notes = self._reading.notes()

    async def wait(self, tell: Tell | None = None, *, seconds: float = WAIT_SECONDS) -> None:
        """Wait until all of them have been read."""
        if self._reading:
            await self._reading.wait(seconds, tell)
            self._notes = self._reading.notes()

    @property
    def page_notes(self) -> list[PageNote]:
        """The notes for the steps after the plan. A page without a note has its text there."""
        found = []
        for note in self._notes.all:
            if note.whole:
                found += [
                    PageNote(
                        place=self._place(Pages((stretch,))),
                        title=stretch.heading,
                        text=stretch.text[:_PAGE_CHARS],
                    )
                    for stretch in note.stretches
                ]
            else:
                place = self._place(Pages(note.stretches))
                found.append(PageNote(place=place, title=note.title, text=note.text))
        return found

    @property
    def skimmed(self) -> list[str]:
        """The pages that the plan knows by their headings alone."""
        unread = {sid: self._notes.unread(sid) for sid in self._texts}
        return [f"{self._names[sid]} {places}" for sid, places in unread.items() if places]

    def told(self, *, about: str) -> str:
        """The notes as a plan gets them; empty where there is nothing to read."""
        lines = self._notes.lines(about=about)
        parts = []
        for at, (sid, name) in enumerate(self._names.items()):
            if sid not in lines:
                continue
            pages = self._index.last_page(sid)
            length = self._say["pages"].format(count=pages) if pages else self._say["passages"]
            said = [f"## {letter_of(at)} = {name}{length}", *lines[sid]]
            if places := self._notes.unread(sid):
                said.append(self._say["skimmed"].format(places=places))
            parts.append("\n".join(said))
        return "\n\n".join([self._say["rules"], *parts]) if parts else ""

    # -- the chapters --------------------------------------------------------------

    def places(self, said: object) -> list[SourcePlace]:
        """The places of ``["A12-40", "B3"]``. What names no page is left out."""
        return [self._place(pages) for pages in self._index.find(said)]

    def left_out(self, chapters: Sequence[Chapter]) -> list[PageNote]:
        """The pages that no chapter is written from, with the titles of what stands there.

        An outline that names no pages at all leaves none out: its chapters find
        theirs by their titles.
        """
        if not any(chapter.places for chapter in chapters):
            return []
        return [
            PageNote(place=self._place(pages), title=self._titles(pages))
            for pages in self._index.find(self._unused(chapters))
        ]

    def loose_ends(self, chapters: Sequence[Chapter]) -> str:
        """What a draft of the chapters has left open, for the one who looks through it."""
        if not self._notes:
            return ""
        comma = self._say["comma"]
        rows = {
            "loose": ("pages", self._unused(chapters)),
            "bare": ("titles", [chapter.title for chapter in chapters if not chapter.places]),
        }
        return "\n".join(
            self._say[key].format(**{name: comma.join(found)})
            for key, (name, found) in rows.items()
            if found
        )

    def _titles(self, pages: Pages) -> str:
        """What *pages* are about, in the words of the notes on them."""
        numbers = {stretch.number for stretch in pages.stretches}
        titles = [
            stretch.heading if note.whole else note.title
            for note in self._notes.all
            if note.material == pages.material
            for stretch in note.stretches
            if stretch.number in numbers
        ]
        found = list(dict.fromkeys(filter(None, titles)))
        rest = "…" if len(found) > _MOST_TITLES else ""
        return self._say["comma"].join(found[:_MOST_TITLES]) + rest

    def _unused(self, chapters: Iterable[Chapter]) -> list[str]:
        taken = {
            stretch
            for chapter in chapters
            for place in chapter.places
            for stretch in self._index.between(place.material, place.first, place.last)
        }
        return self._index.without(taken)


def _rendered(metadata: dict[str, Any]) -> str:
    """The text of a file with its places, as the notes and the index take it."""
    return render_units(
        str(metadata.get("path") or ""),
        str(metadata.get("document_sha256") or ""),
        [{"locator": {}, "text": "", **unit} for unit in metadata.get("units") or []],
        partial=bool(metadata.get("partial")),
    )


def _others(inputs: BookInputs, say: dict[str, str]) -> Iterator[SelectedText]:
    """What was chosen beside the files. The book keeps it when the original changes."""
    if inputs.texts is not None:
        yield from inputs.texts
    elif inputs.source_refs or not inputs.source_inventory:
        # A book from before ADR 0098. Without sources there is only a remark.
        text = inputs.grounded_source_context
        text = inputs.source_context if text is None else text
        yield SelectedText(id="selected", name=say["selected"], text=text)
    if inputs.notebook_refs:
        from deeptutor.services.notebook import notebook_manager

        records = notebook_manager.get_records_by_references(
            [ref.model_dump() for ref in inputs.notebook_refs]
        )
        for at, record in enumerate(records):
            # The note itself, not its summary: it is the material.
            text = record.get("output") or record.get("summary") or record.get("title") or ""
            name = record.get("title") or record.get("notebook_name") or ""
            yield SelectedText(id=f"note-{at}", name=str(name), text=str(text))
    said = [f"{row.role}: {row.content.strip()}" for row in inputs.chat_history if row.content]
    yield SelectedText(id="chat", name=say["chat"], text="\n\n".join(said))


__all__ = ["BookMaterials", "WAIT_SECONDS"]
