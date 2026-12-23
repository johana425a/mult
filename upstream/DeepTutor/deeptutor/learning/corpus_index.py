"""Deterministic corpus index for mastery teaching material.

The learner may keep a textbook as one file or as one file per chapter. This
module treats every file as a source document and builds a stable
document -> chapter -> chunk tree. It never asks a model to decide what the
corpus contains.

Two corpora have the same shape: the text files of a workspace, and the
materials the learner chose for a course, which the document reader has already
turned into text. A PDF or Office file nobody chose is named but not opened:
reading one can take minutes, and a lesson must not wait for it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any

TEXT_SUFFIXES = {".md", ".markdown", ".txt"}
#: What ``workspace_document_read`` opens and this index does not.
DOCUMENT_SUFFIXES = {".pdf", ".docx", ".pptx", ".xlsx"}
#: Folders the app writes to itself. They hold what was sent in other chats.
APP_DIRS = {"chat/attachments"}
SKIP_DIRS = {"outputs", "node_modules", "__pycache__", "venv", "site-packages"}
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
CJK_CHAPTER_RE = re.compile(
    r"^\s*(第[一二三四五六七八九十百千0-9]+[章节篇部]|附录[A-Za-z0-9一二三四五六七八九十]*)\b"
)
CHUNK_TARGET_CHARS = 700
CHUNK_MAX_CHARS = 1200
#: A heading or a caption. On its own it would be a passage that says nothing.
_CAPTION_CHARS = 80
DATA_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(data:[^)]+\)", re.I)
HTML_IMG_RE = re.compile(r"<img\b[^>]*>", re.I)
_SENTENCE_END_RE = re.compile(r"(?<=[。！？；])|(?<=[.!?;])\s")

#: Listing a workspace is part of every lesson, also when it is a whole drive.
_MAX_WALK_SECONDS = 2.5
_MAX_ENTRIES = 40_000
_MAX_FILES = 2_000
_MAX_FILE_BYTES = 20 * 1024 * 1024

#: The line the document reader puts above each page, slide or range of lines.
_UNIT_RE = re.compile(r"^\[locator=(\{.*?\}); extraction=[^\]]*\]$")
#: The line that a file attached to a message has in the same places.
_MARK_RE = re.compile(r"^--- (?:(Page|Slide) (\d+)|Sheet: (.+)) ---$")
_MATERIAL_PATH_RE = re.compile(r"^\[Workspace document: (.+?); sha256=")
_MATERIAL_PART_RE = re.compile(r"^\[Workspace document: .+?; sha256=[^;\]]*; partial excerpt")


@dataclass(frozen=True)
class SourceDocument:
    source_id: str
    path: str
    title: str
    order: int
    sha256: str
    char_len: int
    #: What it was given under: its path, or the id of a chosen material.
    key: str = ""


@dataclass(frozen=True)
class Chapter:
    chapter_id: str
    source_id: str
    title: str
    heading_path: tuple[str, ...]
    order: int
    start_line: int
    end_line: int


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    chapter_id: str
    source_id: str
    heading_path: tuple[str, ...]
    order: int
    start_line: int
    end_line: int
    text: str
    #: Where the learner finds it: ("page", "12"), ("lines", "3-9"), or ().
    place: tuple[str, ...] = ()


@dataclass
class CorpusManifest:
    corpus_id: str
    root: str
    documents: list[SourceDocument] = field(default_factory=list)
    chapters: list[Chapter] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)
    #: Files that have text this index did not read, relative to ``root``.
    unread: tuple[str, ...] = ()
    #: False when the folder was too large to be listed to its end.
    complete: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "corpus_id": self.corpus_id,
            "root": self.root,
            "documents": [asdict(item) for item in self.documents],
            "chapters": [asdict(item) for item in self.chapters],
            "chunks": [asdict(item) for item in self.chunks],
        }


@dataclass(frozen=True)
class _Listing:
    texts: tuple[tuple[str, int, int], ...]
    unread: tuple[str, ...]
    complete: bool


def _stable_id(prefix: str, value: str, length: int = 10) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:length]
    return f"{prefix}_{digest}"


def _natural_key(path: str) -> tuple[Any, ...]:
    # Every second part is a run of digits, so numbers only ever meet numbers.
    parts = re.split(r"(\d+)", path)
    return tuple(int(part) if index % 2 else part.lower() for index, part in enumerate(parts))


def _list_files(root: Path) -> _Listing:
    """The files of a workspace, without entering folders that hold no material.

    Listing everything first and filtering afterwards walked ``node_modules``
    and ``.git`` before every lesson.
    """
    texts: list[tuple[str, int, int]] = []
    unread: list[str] = []
    deadline = time.monotonic() + _MAX_WALK_SECONDS
    entries = 0
    complete = True
    for folder, names, files in os.walk(root, onerror=lambda _error: None):
        inside = Path(folder).relative_to(root)
        names[:] = sorted(
            n
            for n in names
            if n not in SKIP_DIRS
            and not n.startswith(".")
            and (inside / n).as_posix() not in APP_DIRS
        )
        entries += len(names) + len(files)
        for name in sorted(files):
            suffix = os.path.splitext(name)[1].lower()
            if name.startswith(("~$", ".")) or suffix not in TEXT_SUFFIXES | DOCUMENT_SUFFIXES:
                continue
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            if suffix in DOCUMENT_SUFFIXES:
                unread.append(relative)
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size > _MAX_FILE_BYTES:
                unread.append(relative)
            else:
                texts.append((relative, stat.st_mtime_ns, stat.st_size))
        if (
            entries > _MAX_ENTRIES
            or len(texts) + len(unread) > _MAX_FILES
            or time.monotonic() > deadline
        ):
            complete = False
            break
    texts.sort(key=lambda row: _natural_key(row[0]))
    unread.sort(key=_natural_key)
    return _Listing(tuple(texts), tuple(unread), complete)


def _read_text(path: Path) -> str:
    """The text of a note, also when Windows saved it in its own encoding."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _without_images(line: str) -> str:
    """Drop embedded pictures; they are bytes, not teachable prose."""
    return HTML_IMG_RE.sub("", DATA_IMAGE_RE.sub("", line))


def _heading(line: str) -> tuple[int, str] | None:
    match = HEADING_RE.match(line)
    if match:
        return len(match.group(1)), match.group(2).strip()
    if CJK_CHAPTER_RE.match(line):
        return 1, line.strip()
    return None


def _split_chapter_lines(lines: list[str]) -> list[tuple[str, tuple[str, ...], int, int]]:
    """Return (title, heading_path, start_line, end_line), 1-based inclusive."""
    starts: list[tuple[int, int, str, tuple[str, ...]]] = []
    stack: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        found = _heading(line)
        if found is None:
            continue
        level, title = found
        stack = [(lvl, text) for lvl, text in stack if lvl < level]
        stack.append((level, title))
        starts.append((index, level, title, tuple(text for _, text in stack)))
    if not starts:
        return [("", (), 1, max(1, len(lines)))]

    chapters: list[tuple[str, tuple[str, ...], int, int]] = []
    if starts[0][0] > 0:
        first = starts[0][0]
        chapters.append(("", (), 1, first))
    for position, (start, _level, title, path) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        chapters.append((title, path, start + 1, max(start + 1, end)))
    return chapters


def _sentences_within(text: str, size: int) -> list[str]:
    """A paragraph too long for one chunk, cut between sentences where it can be."""
    parts: list[str] = []
    for sentence in _SENTENCE_END_RE.split(text):
        if parts and len(parts[-1]) + len(sentence) <= size:
            parts[-1] += sentence
            continue
        parts.extend(sentence[at : at + size] for at in range(0, len(sentence), size))
    return [part.strip() for part in parts if part.strip()]


def _chunk_lines(lines: list[str], first_line: int) -> list[tuple[str, int, int]]:
    """Paragraphs grouped into chunks, each with the lines it stands on."""
    blocks: list[tuple[str, int, int]] = []
    held: list[str] = []

    def close(last: int) -> None:
        text = "\n".join(held).strip()
        start = last - len(held) + 1
        held.clear()
        if len(text) <= CHUNK_MAX_CHARS:
            if text:
                blocks.append((text, start, last))
            return
        blocks.extend((part, start, last) for part in _sentences_within(text, CHUNK_MAX_CHARS))

    for number, line in enumerate(lines, start=first_line):
        if line.strip():
            held.append(line)
        elif held:
            close(number - 1)
    if held:
        close(first_line + len(lines) - 1)

    chunks: list[tuple[str, int, int]] = []
    for text, start, end in blocks:
        before, opened = chunks[-1][:2] if chunks else ("", start)
        if before and (
            len(before) <= _CAPTION_CHARS or len(before) + len(text) + 2 <= CHUNK_TARGET_CHARS
        ):
            chunks[-1] = (f"{before}\n\n{text}", opened, end)
        else:
            chunks.append((text, start, end))
    return chunks


def place_of(locator: Mapping[str, Any]) -> tuple[str, ...]:
    """A locator of the document reader as something a learner can look up."""
    for key in ("page", "slide", "sheet", "image"):
        if locator.get(key):
            row = _span(locator, "row", "row_end") if key == "sheet" else ""
            return (key, str(locator[key]), row) if row else (key, str(locator[key]))
    if locator.get("section"):
        # Every chapter can end with a "Summary". The number tells them apart.
        number = (str(locator["unit"]),) if locator.get("unit") else ()
        return ("section", str(locator["section"]), *number)
    for kind, first, last in (
        ("lines", "line_start", "line_end"),
        ("paragraphs", "paragraph", "paragraph_end"),
    ):
        if locator.get(first):
            return (kind, _span(locator, first, last))
    return ("unit", str(locator["unit"])) if locator.get("unit") else ()


def _span(locator: Mapping[str, Any], first: str, last: str) -> str:
    start, end = locator.get(first), locator.get(last)
    if not start:
        return ""
    return f"{start}-{end}" if end and end != start else str(start)


def announced_place(line: str) -> tuple[str, ...] | None:
    """The place that begins below *line*, or None when it is a line like any other."""
    if mark := _MARK_RE.match(line):
        kind, number, sheet = mark.groups()
        return (kind.lower(), number) if kind else ("sheet", sheet)
    match = _UNIT_RE.match(line)
    if match is None:
        return None
    try:
        locator = json.loads(match.group(1))
    except ValueError:
        locator = {}
    return place_of(locator if isinstance(locator, dict) else {})


def by_place(chunks: Iterable[Chunk]) -> list[tuple[tuple[str, ...], list[Chunk]]]:
    """The chunks of one document by where they stand, those on one page together.

    Where a text has no places, its passages are counted from 1: ``("passage", "7")``.
    A plan can name them the way it names a page.
    """
    found: list[tuple[tuple[str, ...], list[Chunk]]] = []
    for chunk in chunks:
        if found and chunk.place and found[-1][0] == chunk.place:
            found[-1][1].append(chunk)
        else:
            found.append((chunk.place or ("passage", str(len(found) + 1)), [chunk]))
    return found


def chunks_between(
    manifest: CorpusManifest, key: str, first: Iterable[str], last: Iterable[str]
) -> list[Chunk]:
    """One document from its *first* to its *last* place; nothing when it has no such places."""
    own = {document.source_id for document in manifest.documents if document.key == key}
    there = by_place(chunk for chunk in manifest.chunks if chunk.source_id in own)
    places = [place for place, _ in there]
    try:
        run = there[places.index(tuple(first)) : places.index(tuple(last)) + 1]
    except ValueError:
        return []
    return [chunk for _, chunks in run for chunk in chunks]


def units_of(text: str) -> list[tuple[tuple[str, ...], list[str]]]:
    """Text of a document, split at the places that its lines name."""
    units: list[tuple[tuple[str, ...], list[str]]] = [((), [])]
    for line in text.splitlines():
        place = announced_place(line)
        if place is not None:
            units.append((place, []))
        elif not _MATERIAL_PATH_RE.match(line):
            units[-1][1].append(line)
    return [unit for unit in units if any(line.strip() for line in unit[1])]


class _Builder:
    def __init__(self) -> None:
        self.documents: list[SourceDocument] = []
        self.chapters: list[Chapter] = []
        self.chunks: list[Chunk] = []

    def add(self, key: str, path: str, text: str, *, own_lines: bool) -> None:
        """Index one document. ``own_lines`` says its line numbers are the file's."""
        lines = [_without_images(line) for line in text.splitlines()]
        source_id = _stable_id("src", key)
        title = next((line.lstrip("# ").strip() for line in lines if line.strip()), "")
        cleaned = "\n".join(lines)
        self.documents.append(
            SourceDocument(
                source_id=source_id,
                path=path,
                title=(title or Path(path).stem)[:200],
                order=len(self.documents) + 1,
                sha256=hashlib.sha256(cleaned.encode("utf-8")).hexdigest(),
                char_len=len(cleaned),
                key=key,
            )
        )
        units = [] if own_lines else units_of(cleaned)
        if len(units) > 1 or units and units[0][0]:
            self._add_units(source_id, units)
        else:
            self._add_chapters(source_id, lines, own_lines=own_lines)

    def _chapter(
        self, source_id: str, title: str, path: tuple[str, ...], start: int, end: int
    ) -> str:
        before = self.chapters[-1] if self.chapters else None
        order = before.order + 1 if before and before.source_id == source_id else 1
        chapter_id = f"{source_id}_ch{order:03d}"
        self.chapters.append(
            Chapter(
                chapter_id=chapter_id,
                source_id=source_id,
                title=(title or self.documents[-1].title)[:200],
                heading_path=path,
                order=order,
                start_line=start,
                end_line=end,
            )
        )
        return chapter_id

    def _add_chapters(self, source_id: str, lines: list[str], *, own_lines: bool) -> None:
        for title, path, start, end in _split_chapter_lines(lines):
            chapter_id = self._chapter(source_id, title, path, start, end)
            for order, (text, first, last) in enumerate(
                _chunk_lines(lines[start - 1 : end], start), start=1
            ):
                span = f"{first}-{last}" if last != first else str(first)
                self.chunks.append(
                    Chunk(
                        chunk_id=f"{chapter_id}_c{order:03d}",
                        chapter_id=chapter_id,
                        source_id=source_id,
                        heading_path=path,
                        order=order,
                        start_line=first,
                        end_line=last,
                        text=text,
                        place=("lines", span) if own_lines else (),
                    )
                )

    def _add_units(self, source_id: str, units: list[tuple[tuple[str, ...], list[str]]]) -> None:
        """Pages keep their numbers; a heading names the pages that follow it."""
        path: tuple[str, ...] = ()
        chapter_id = ""
        order = 0
        for number, (place, lines) in enumerate(units, start=1):
            title = next((found[1] for found in map(_heading, lines) if found), "")
            if title or not chapter_id:
                path = (title,) if title else ()
                chapter_id = self._chapter(source_id, title, path, number, number)
                order = 0
            for text, _first, _last in _chunk_lines(lines, 1):
                order += 1
                self.chunks.append(
                    Chunk(
                        chunk_id=f"{chapter_id}_c{order:03d}",
                        chapter_id=chapter_id,
                        source_id=source_id,
                        heading_path=path,
                        order=order,
                        start_line=number,
                        end_line=number,
                        text=text,
                        place=place,
                    )
                )

    def manifest(self, root: str, **listing: Any) -> CorpusManifest:
        seed = "|".join(f"{doc.path}:{doc.sha256}" for doc in self.documents)
        return CorpusManifest(
            corpus_id=_stable_id("corpus", seed),
            root=root,
            documents=self.documents,
            chapters=self.chapters,
            chunks=self.chunks,
            **listing,
        )


@lru_cache(maxsize=4)
def _build_cached(root: str, listing: _Listing) -> CorpusManifest:
    builder = _Builder()
    for relative, _modified, _size in listing.texts:
        try:
            text = _read_text(Path(root) / relative)
        except OSError:
            continue
        builder.add(relative, relative, text, own_lines=True)
    return builder.manifest(root, unread=listing.unread, complete=listing.complete)


def build_corpus_manifest(root: str | Path) -> CorpusManifest:
    """Return a cached manifest; any source edit changes the listing."""
    root_path = Path(root).resolve()
    return _build_cached(str(root_path), _list_files(root_path))


@lru_cache(maxsize=4)
def _materials_cached(materials: tuple[tuple[str, str, str], ...]) -> CorpusManifest:
    builder = _Builder()
    for source_id, name, text in materials:
        builder.add(source_id, name, text, own_lines=False)
    return builder.manifest("")


def material_path(text: str) -> str:
    """The workspace file a chosen material was read from, or ``""``."""
    match = _MATERIAL_PATH_RE.match(text)
    return match.group(1) if match else ""


def material_gap(text: str) -> str:
    """What the text of a chosen material leaves out, or ``""`` when it is whole."""
    if not _MATERIAL_PATH_RE.match(text):
        return ""
    silent, said_something = 0, True
    for line in text.splitlines():
        if _UNIT_RE.match(line):
            silent += not said_something
            said_something = False
        elif line.strip():
            said_something = True
    silent += not said_something
    if silent:
        return f"{silent} page(s) or picture(s) without text"
    return "only parts of it have been read so far" if _MATERIAL_PART_RE.match(text) else ""


def build_materials_manifest(
    materials: Mapping[str, str], names: Mapping[str, str] | None = None
) -> CorpusManifest:
    """The same index over the materials chosen for a course, by their source id."""
    names = names or {}
    return _materials_cached(
        tuple(
            (source_id, material_path(text) or names.get(source_id) or source_id, text)
            for source_id, text in materials.items()
            if text.strip()
        )
    )


def unread_first(paths: Iterable[str], wanted: Iterable[str], *, limit: int) -> list[str]:
    """The first *limit* of some files; those named after *wanted* come first."""
    words = [word.casefold() for word in wanted if word]
    return sorted(paths, key=lambda path: -sum(word in path.casefold() for word in words))[:limit]


__all__ = [
    "Chapter",
    "Chunk",
    "CorpusManifest",
    "SourceDocument",
    "announced_place",
    "build_corpus_manifest",
    "build_materials_manifest",
    "by_place",
    "chunks_between",
    "material_path",
    "place_of",
    "units_of",
    "unread_first",
]
