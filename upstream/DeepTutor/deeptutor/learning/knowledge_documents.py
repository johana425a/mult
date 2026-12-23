"""The documents of a knowledge base, read like the files of the folder.

A search brings back a few passages. That is no basis for the outline of a
course or of a book, and it cannot open page 45. So each document of a base that
has a text is a source of its own: it is read to its end once, behind the
conversation, and what is planned or taught names its pages (ADR 0098). What has
no such text, and what comes after the first :data:`MOST_DOCUMENTS`, is left to
the search.

A document is named by its base and by its path there. Whether the account may
read the base is checked each time a document is opened, as for a search.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import logging
import mimetypes
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote

from deeptutor.learning.cut_documents import Row, about, passage, rows_of
from deeptutor.learning.models import TopicSource, TopicSourceKind
from deeptutor.utils.passages import shares

logger = logging.getLogger(__name__)

#: So many documents of all the bases of a goal or a book are read. Each of them
#: is a row that the tutor is told about with every message.
MOST_DOCUMENTS = 40
#: What the document reader opens at any page or line.
_OPENED = frozenset(
    (".pdf", ".docx", ".pptx", ".xlsx", ".md", ".markdown", ".txt", ".rst", ".csv", ".tsv")
)
#: What is cut into its chapters or sections when it is read.
_CUT = frozenset((".epub", ".html", ".htm", ".tex", ".latex"))
#: Read only when the learner chose this one: a base may have hundreds of them.
_PICTURES = frozenset((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"))
_KEPT_DOCUMENTS = 4


@dataclass(frozen=True)
class Files:
    """What can be opened page by page of one material that the learner chose."""

    documents: list[TopicSource] = field(default_factory=list)
    #: The names of those in a base that only a search reaches.
    others: list[str] = field(default_factory=list)


def files_of(
    sources: Sequence[TopicSource], *, goal: str = "", taught: Collection[str] = ()
) -> list[Files]:
    """For each of *sources* the documents it stands for, a file of the folder for itself.

    A base with more documents than there is room for gives those that *taught*
    names, then those whose name has a word of the *goal*. Storage: call it off
    the event loop.
    """
    bases = [source for source in sources if source.kind == TopicSourceKind.KNOWLEDGE_BASE]
    # Also of one that cannot be searched: its files are there without an index.
    listed = [_names_in(source.source_id) for source in bases]
    readable = [[name for name in names if _has_text(name)] for names in listed]
    found = []
    rooms = shares([len(names) for names in readable], MOST_DOCUMENTS)
    for source, names, texts, room in zip(bases, listed, readable, rooms, strict=True):
        chosen = _first_of(texts, room, goal=goal, taught=taught)
        documents = [_document(source, source.source_id, name) for name in chosen]
        found.append(Files(documents, [name for name in names if name not in chosen]))
    of_base = dict(zip(map(id, bases), found, strict=True))
    return [of_base.get(id(source)) or _itself(source) for source in sources]


def _itself(source: TopicSource) -> Files:
    if source.kind == TopicSourceKind.WORKSPACE_FILE:
        return Files([source])
    if source.kind == TopicSourceKind.FILE:
        # One document that the learner picked out of a base.
        said = source.metadata or {}
        base = str(said.get("kb_name") or said.get("knowledge_base") or "").strip()
        path = str(said.get("path") or source.source_id or "").strip()
        if base and path:
            return Files([_document(source, base, path, label=source.label)])
    return Files()


def _document(source: TopicSource, base: str, path: str, *, label: str = "") -> TopicSource:
    return TopicSource(
        id=source.id,
        kind=TopicSourceKind.WORKSPACE_FILE,
        source_id=path,
        label=label or path,
        position=source.position,
        metadata={"kb_name": base, "path": path},
    )


def _names_in(base: str) -> list[str]:
    from deeptutor.multi_user.knowledge_access import resolve_kb_document_names
    from deeptutor.services.workspace.knowledge import learning_source_access

    try:
        with learning_source_access([base]):
            return resolve_kb_document_names(base)
    except Exception:
        logger.exception("The documents of a knowledge base could not be listed")
        return []


def _has_text(name: str) -> bool:
    return Path(name).suffix.lower() in _OPENED | _CUT


def _first_of(names: list[str], room: int, *, goal: str, taught: Collection[str]) -> list[str]:
    from deeptutor.reading.search import terms_of  # the reading package is heavy

    words = terms_of(goal)

    def rank(name: str) -> tuple[bool, int]:
        known = " ".join(name.split()) in taught
        return not known, -sum(word in name.casefold() for word in words)

    # Chapter 2 comes before chapter 10, in the choice and in what is handed out.
    names = sorted(names, key=_place_in)
    return sorted(sorted(names, key=rank)[:room], key=_place_in)


def _place_in(path: str) -> tuple[Any, ...]:
    """A folder's own files come before its subfolders, and both by their numbers."""
    *folders, name = path.split("/")
    return [_by_number(folder) for folder in folders], _by_number(name)


def _by_number(name: str) -> list[tuple[int, str]]:
    return [
        (int(part), "") if part.isdecimal() else (-1, part.casefold())
        for part in re.split(r"(\d+)", name)
    ]


# -- one document ------------------------------------------------------------


def identify(metadata: dict[str, Any]) -> dict[str, Any]:
    """The identity of a document of a base. :func:`original` tells whether it is there."""
    base, path = metadata.get("kb_name"), metadata.get("path")
    for said, longest in ((base, 512), (path, 2048)):
        if not isinstance(said, str) or not 0 < len(said) <= longest or "\x00" in said:
            raise ValueError("workspace_document_path_invalid")
    # The base says which workspace it belongs to, if it belongs to one.
    return {"workspace_id": "", "content_workspace_id": "", "kb_name": base, "path": path}


def original(identity: dict[str, Any]) -> Path:
    """The file of a document, inside the folder of its base."""
    from deeptutor.multi_user.knowledge_access import resolve_kb_document_path
    from deeptutor.services.workspace.knowledge import learning_source_access

    base = identity["kb_name"]
    # That the learner chose the base for a goal is what opens it here.
    with learning_source_access([base]):
        place = resolve_kb_document_path(base, identity["path"])
    if place is None:
        raise ValueError("workspace_document_gone")
    return place


def present(identity: dict[str, Any]) -> dict[str, Any]:
    """The file for the file preview, with the address it is served at."""
    place = original(identity)
    base, path = quote(identity["kb_name"], safe=""), quote(identity["path"])
    return {
        "filename": place.name,
        "mime_type": mimetypes.guess_type(place.name)[0] or "application/octet-stream",
        "size_bytes": place.stat().st_size,
        "url": f"/api/knowledge-bases/{base}/files/{path}?resource_library=true",
    }


async def answer(identity: dict[str, Any], action: str, **request: Any) -> dict[str, Any]:
    """Read text (``read``) or one picture (``asset``) of the document."""
    request.pop("path", None)
    place = await asyncio.to_thread(original, identity)
    if place.suffix.lower() in _OPENED | _PICTURES:
        from integration.workspace_documents import read_managed_document

        result = await read_managed_document(place.parent, place.name, action=action, **request)
    elif action == "read":
        result = await asyncio.to_thread(_passage, place, **request)
    else:
        result = {"ok": False, "error": {"code": "ASSET_NOT_FOUND"}}
    return {**result, "workspace_id": identity["workspace_id"], "path": identity["path"]}


def _passage(place: Path, **request: Any) -> dict[str, Any]:
    now = place.stat()
    rows, known = _cut_up(place, now.st_size, now.st_mtime_ns)
    return passage(rows, known, **request)


@lru_cache(maxsize=_KEPT_DOCUMENTS)
def _cut_up(place: Path, size: int, _changed: int) -> tuple[tuple[Row, ...], dict[str, Any]]:
    from deeptutor.reading.extract import ReadingError, extract_material

    with place.open("rb") as file:
        version = hashlib.file_digest(file, "sha256").hexdigest()
    try:
        found = extract_material(place)
    except ReadingError as error:
        raise ValueError(f"workspace_document_{error.reason or 'unavailable'}") from error
    rows = rows_of(enumerate(found.units, 1), found.unit, outline=found.outline)
    return rows, about(
        rows, version=version, size=size, form=place.suffix.lstrip(".").lower()
    )


__all__ = ["Files", "MOST_DOCUMENTS", "answer", "files_of", "identify", "original", "present"]
