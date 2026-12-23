"""The files behind a book: the chosen ones, and those in its knowledge bases.

A knowledge base was only searched for a book, and its chapters were planned
from the few passages that came back. Now every document of a base that has a
text is read to its end like a file that was chosen by itself, and stands beside
these in the inputs of the book (ADR 0099,
:mod:`~deeptutor.learning.knowledge_documents`).

The book keeps the text that it has read, so that its chapters keep their pages.
When a page is written once more, the documents of the bases are looked at again
(:func:`read_again`): a search would have found what is new there as well.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
import hashlib
from typing import Any

from deeptutor.learning.knowledge_documents import Files, files_of
from deeptutor.learning.models import TopicSource, TopicSourceKind
from deeptutor.learning.workspace_sources import (
    MAX_WHOLE_CHARS,
    ground_workspace_source,
    reading_progress,
)
from integration import awake

from .models import BookInputs, ReadBase, is_from_base

#: The text of all files of a book together. Of what is longer, the book has
#: evenly spread parts.
_MOST_CHARS = 12_000_000
#: For callers that did not have the files read before they ask for the book.
_READ_SECONDS = 90.0
#: For a reader who waits for one page.
_AGAIN_SECONDS = 20.0


@dataclass
class SourceFiles:
    """What a book was given, with the text of all that is a file."""

    chosen: list[TopicSource] = field(default_factory=list)
    #: Picked documents of a base whose text the document reader does not have.
    unread: list[TopicSource] = field(default_factory=list)
    #: The documents out of the bases, each content once.
    documents: list[TopicSource] = field(default_factory=list)
    bases: list[ReadBase] = field(default_factory=list)

    @property
    def files(self) -> list[TopicSource]:
        return [*filter(_is_file, self.chosen), *self.documents]

    @property
    def rows(self) -> list[dict[str, Any]]:
        return [_stored(source) for source in (*self.chosen, *self.documents)]


async def read_files(
    sources: Sequence[TopicSource], bases: Iterable[str], *, goal: str
) -> SourceFiles:
    """Read the files among *sources*, and the documents of *bases*, to their ends."""
    picked, bases = [row for row in sources if row.kind == TopicSourceKind.FILE], list(bases)
    found = await _documents_of(picked, bases, goal=goal)
    single, in_bases = found[: len(picked)], found[len(picked) :]
    files = [*filter(_is_file, sources), *(row for there in single for row in there.documents)]
    beside = [row for there in in_bases for row in there.documents]
    await _read_to_the_end(files, beside=beside, seconds=_READ_SECONDS)

    reader, read = _Reader(), SourceFiles()
    for source in sources:
        read.chosen.append(await reader.take(source) if _is_file(source) else source)
    for source, there in zip(picked, single, strict=True):
        if not [row for row in there.documents if (await reader.add(row)).available]:
            read.unread.append(source)
    read.bases = [await reader.add_base(ref, there) for ref, there in zip(bases, in_bases)]
    read.documents = reader.documents
    return read


async def read_again(inputs: BookInputs, *, taught: Collection[str]) -> BookInputs | None:
    """*inputs* with the documents of the bases as they are now; None when nothing has changed.

    *taught* names the documents that the outline is written from. The files of
    the folder stay as the book has read them. So does a base that is gone, and a
    document whose new text cannot be read or is not there to its end yet.
    """
    before = {row["id"]: row for row in inputs.source_refs if is_from_base(row)}
    if not before:
        return None  # Made without a base, or when a base was only searched.
    chosen = [row for row in inputs.source_refs if not is_from_base(row)]
    picked = [TopicSource.model_validate(row) for row in chosen if row.get("kind") == "file"]
    bases = [base.ref for base in inputs.bases]
    found = await _documents_of(picked, bases, goal=inputs.user_intent, taught=taught)
    documents = [row for there in found for row in there.documents]
    await _read_to_the_end([], beside=documents, seconds=_AGAIN_SECONDS)

    reader = _Reader((row.get("metadata") or {}).get("document_sha256") for row in chosen)
    for there in found[: len(picked)]:
        for document in there.documents:
            await reader.add(document)
    read = [await reader.add_base(*row) for row in zip(bases, found[len(picked) :])]
    there = {row.metadata["kb_name"] for row in reader.documents}
    now = {row.id: _stored(row) for row in reader.documents}
    for key, row in before.items():
        worse = key in reader.unfinished and not row["metadata"].get("partial")
        if worse or row["metadata"]["kb_name"] not in there:
            now[key] = row
    if _versions(now) == _versions(before):
        return None
    was = {base.ref: base for base in inputs.bases}
    kept = [base if base.ref in there else was[base.ref] for base in read]
    return inputs.model_copy(update={"source_refs": [*chosen, *now.values()], "bases": kept})


class _Reader:
    """Hands out the text of the files as long as a book has room for more."""

    def __init__(self, versions: Iterable[str | None] = ()) -> None:
        self._room = _MOST_CHARS
        #: The contents that the book has already.
        self._versions = set(versions)
        self.documents: list[TopicSource] = []
        #: The ids of those whose text is not there to its end.
        self.unfinished: set[str] = set()

    async def take(self, source: TopicSource) -> TopicSource:
        """A file that was chosen by itself. It stays in the list, whatever it says."""
        read = await self._text_of(source)
        self._count(read)
        return read

    async def add(self, document: TopicSource) -> TopicSource:
        """A document of a base. The same content in two places is one material."""
        read = await self._text_of(document)
        name = f"{document.metadata['kb_name']}:{document.metadata['path']}"
        # Not its place in the list: the chapters name it, and a base may grow.
        read.id = f"book-document-{hashlib.sha256(name.encode()).hexdigest()[:20]}"
        if not read.available or read.metadata["partial"]:
            self.unfinished.add(read.id)
        if read.available and read.metadata["document_sha256"] not in self._versions:
            self._count(read)
            self.documents.append(read)
        return read

    async def _text_of(self, source: TopicSource) -> TopicSource:
        about = {"max_chars": MAX_WHOLE_CHARS, "whole": True}
        read = await ground_workspace_source(source, library=True, **about)
        if len(read.excerpt) > max(self._room, MAX_WHOLE_CHARS):
            read = await ground_workspace_source(source, **about)
        return read

    def _count(self, read: TopicSource) -> None:
        self._room -= len(read.excerpt)
        self._versions.add(read.metadata.get("document_sha256"))

    async def add_base(self, ref: str, there: Files) -> ReadBase:
        rows = [await self.add(document) for document in there.documents]
        left = [row.label for row in rows if row.id in self.unfinished]
        return ReadBase(ref=ref, read=len(rows) - len(left), others=[*left, *there.others])


def _is_file(source: TopicSource) -> bool:
    return source.kind == TopicSourceKind.WORKSPACE_FILE


def _stored(source: TopicSource) -> dict[str, Any]:
    """A row for the inputs. The text of a file is there with its pages, and not once more."""
    row = source.model_dump(mode="json")
    if row["metadata"].get("units"):
        row["excerpt"] = ""
    return row


def _versions(rows: dict[str, dict[str, Any]]) -> dict[str, tuple[str, int]]:
    return {
        key: (row["metadata"]["document_sha256"], len(row["metadata"]["units"]))
        for key, row in rows.items()
    }


async def _documents_of(
    picked: Sequence[TopicSource],
    bases: Sequence[str],
    *,
    goal: str,
    taught: Collection[str] = (),
) -> list[Files]:
    """The documents behind each of the *picked* rows, and behind each of the *bases*."""
    whole = [
        TopicSource(id=ref, kind=TopicSourceKind.KNOWLEDGE_BASE, source_id=ref, label=ref)
        for ref in bases
    ]
    return await asyncio.to_thread(files_of, [*picked, *whole], goal=goal, taught=taught)


async def _read_to_the_end(
    files: list[TopicSource], *, beside: list[TopicSource], seconds: float
) -> None:
    """Have the files read, all of them side by side.

    The page that asks for a book waits for them and shows how far they are. For
    other callers there is a limit, and never a book from the first pages of a
    scanned textbook. What has been read is kept for the next try. Nobody has
    chosen those that are *beside* these: of them the book takes what is there.
    """
    until = awake.seconds() + seconds
    while files or beside:
        rows = await asyncio.gather(
            *(reading_progress(source, whole=True) for source in (*files, *beside))
        )
        unread = [
            (source, row)
            for source, row in zip((*files, *beside), rows, strict=True)
            if row.state == "reading"
        ]
        if not unread:
            return
        if awake.seconds() > until:
            source, row = unread[0]
            if not any(source is file for file in files):
                return
            count = (
                f" ({row.units_read} of {row.unit_count} pages are done)" if row.unit_count else ""
            )
            raise ValueError(
                f"“{source.label}” is still being read{count}. "
                "Create the book again when it is ready."
            )
        await asyncio.sleep(1.0)


__all__ = ["SourceFiles", "read_again", "read_files"]
