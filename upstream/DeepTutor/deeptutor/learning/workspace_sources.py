"""DeepSteam bounded document grounding within the trusted content workspace.

Source metadata identifies a document; it never authorizes a root or switches
the active workspace. Text and provenance come only from the document reader.

Two kinds of documents lie outside of the workspace. One with a ``material_id``
belongs to the reading library, which :mod:`~deeptutor.learning.reading_documents`
opens (ADR 0069). One with a ``kb_name`` belongs to a knowledge base, which
:mod:`~deeptutor.learning.knowledge_documents` opens (ADR 0099).
"""

from __future__ import annotations

import asyncio
import bisect
from collections.abc import AsyncIterator, Callable, Collection, Sequence
import contextlib
import copy
from dataclasses import replace
from functools import partial
import hashlib
import itertools
import json
import logging
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import threading
from types import ModuleType
from typing import Any

from deeptutor.learning import knowledge_documents, reading_documents, whole_documents
from deeptutor.learning.models import TopicSource, TopicSourceKind
from deeptutor.services.workspace.context import current_workspace_id
from integration import awake

logger = logging.getLogger(__name__)

MAX_DOCUMENT_CHARS = 24_000
MAX_DOCUMENT_UNITS = 8
#: A whole textbook chapter by chapter, about 150 pages of dense print.
MAX_WHOLE_CHARS = 400_000
#: As much as the reader gives at once.
_REQUEST_CHARS = 100_000
_REQUEST_UNITS = 40
#: Pages whose text has to be recognized take seconds each. The learner sees the
#: number of pages grow, and another scan gets its turn, after this many of them.
_REQUEST_RECOGNIZED = 3
#: Two pages that somebody chose are read with one request up to this distance.
_NEAR_PAGES = 12
#: The share of a request for one of them that is spent on the page itself. The
#: rest is the start of the reader, which the pages of a longer one have in common.
_FIRST_SHARE = 0.75
#: The parts that stand for a document too long for one lesson.
_PART_CHARS = 60_000
#: What unit_header and the lines around it add to a unit.
_HEADER_CHARS = 90
_UNSEEN_NOTE = re.compile(r"; \d+ picture\(s\) here were not looked at(?=\]$)", re.M)
_FLOWING = (
    ".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".rst", ".log", ".docx", ".xlsx",
)  # fmt: skip
_LOCATOR_KEYS = {
    "page",
    "page_kind",
    "slide",
    "paragraph",
    "table",
    "line_start",
    "line_end",
    "paragraph_end",
    "row_end",
    "unit",
    "sheet",
    "row",
    "image",
    "part",
    "section",
}


def _trusted_workspace_id() -> str:
    current = current_workspace_id()
    if current:
        return current
    from deeptutor.services.workspace import get_content_workspace_service

    return get_content_workspace_service().general_binding().workspace_id


def _locator(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - _LOCATOR_KEYS:
        raise ValueError("workspace_document_locator_invalid")
    result = {}
    for key, item in value.items():
        if key == "page_kind":
            if item != "pdf_physical":
                raise ValueError("workspace_document_locator_invalid")
        elif key in {"sheet", "part", "section"}:
            if not isinstance(item, str) or not item or len(item) > 200:
                raise ValueError("workspace_document_locator_invalid")
        elif type(item) is not int or item < 1:
            raise ValueError("workspace_document_locator_invalid")
        result[key] = item
    return result


def validate_workspace_source(source: TopicSource) -> dict[str, Any]:
    """Resolve identity from the active trusted context, never source origins.

    A document of the reading library or of a knowledge base may be in any
    workspace of the account: like a notebook, it names its own, and the library
    or the base checks it.
    """
    metadata = source.metadata or {}
    if elsewhere := _keeper_of(metadata):
        return _with_version(elsewhere.identify(metadata), metadata)
    trusted = _trusted_workspace_id()
    if metadata.get("workspace_id") != trusted:
        raise ValueError("workspace_document_scope_mismatch")
    if metadata.get("content_workspace_id", trusted) not in {trusted, current_workspace_id()}:
        raise ValueError("workspace_document_scope_mismatch")
    if any(key in metadata for key in ("root", "workspace_root", "absolute_path")):
        raise ValueError("workspace_document_root_not_allowed")
    path = metadata.get("path")
    if not isinstance(path, str) or not path or len(path) > 2048 or "\x00" in path:
        raise ValueError("workspace_document_path_invalid")
    windows = PureWindowsPath(path)
    if windows.drive or windows.root or ".." in windows.parts or ":" in path:
        raise ValueError("workspace_document_path_invalid")
    path = PurePosixPath(path.replace("\\", "/")).as_posix()
    if path == ".":
        raise ValueError("workspace_document_path_invalid")
    return _with_version(
        {
            "workspace_id": trusted,
            "content_workspace_id": current_workspace_id(),
            "path": path,
        },
        metadata,
    )


def _keeper_of(metadata: dict[str, Any]) -> ModuleType | None:
    """Who opens a document that is not a file of the workspace."""
    if metadata.get("material_id"):
        return reading_documents
    return knowledge_documents if metadata.get("kb_name") else None


def _with_version(identity: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    digest = metadata.get("document_sha256")
    if digest is not None and (
        not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest)
    ):
        raise ValueError("workspace_document_hash_invalid")
    return {
        **identity,
        **({"document_sha256": digest.lower()} if digest else {}),
        **({"locator": _locator(metadata["locator"])} if metadata.get("locator") else {}),
    }


def file_source(path: str, label: str) -> TopicSource:
    """A file of the workspace that is open, for the functions below."""
    return TopicSource(
        id=path,
        kind=TopicSourceKind.WORKSPACE_FILE,
        source_id=path,
        label=label,
        metadata={"workspace_id": _trusted_workspace_id(), "path": path},
    )


def reading_source(material_id: str) -> TopicSource:
    """A document of the reading library that is open, for the functions below."""
    metadata = {"material_id": material_id, "content_workspace_id": _trusted_workspace_id()}
    title = reading_documents.identify(metadata)["path"]
    return TopicSource(
        id=f"rd-{material_id}",
        kind=TopicSourceKind.WORKSPACE_FILE,
        source_id=material_id,
        label=title[:200],
        metadata=metadata,
    )


def readable_id(identity: dict[str, Any]) -> str:
    """The id under which ``read_source`` finds this version of the document."""
    document = whole_documents.document_key(identity)
    key = f"{identity.get('workspace_id')}:{document}:{identity.get('document_sha256')}"
    return "wf-" + hashlib.sha256(key.encode()).hexdigest()[:24]


async def _ask_reader(identity: dict[str, Any], **request) -> dict[str, Any]:
    if elsewhere := _keeper_of(identity):
        return await elsewhere.answer(identity, "read", **request)
    return await _read_document(identity["workspace_id"], **request)


async def picture_of(identity: dict[str, Any], **request) -> dict[str, Any]:
    """One picture of the document that *identity* names, as the reader gives it."""
    if elsewhere := _keeper_of(identity):
        return await elsewhere.answer(identity, "asset", **request)
    from integration.workspace_documents import document_request

    return await document_request(
        identity["workspace_id"], "asset", path=identity["path"], **request
    )


async def _read_document(workspace_id: str, **request) -> dict[str, Any]:
    from integration.workspace_documents import document_request

    return await document_request(workspace_id, "read", **request)


async def _list_documents(workspace_id: str) -> dict[str, Any]:
    from integration.workspace_documents import document_request

    return await document_request(workspace_id, "list", path=".", depth=2, limit=24)


async def workspace_inventory() -> dict[str, Any]:
    """Name a small custom-workspace inventory without claiming bodies were read."""
    workspace_id = current_workspace_id()
    if not workspace_id:
        return {}
    inventory: dict[str, Any] = {
        "kind": "workspace_inventory",
        "workspace_id": workspace_id,
        "documents": [],
        "document_bodies_read": False,
        "partial": True,
        "note": "No workspace documents were selected or read. File names alone are not evidence. Ask the learner to select files before teaching from their local documents; do not describe or quote unread contents.",
    }
    try:
        result = await _list_documents(workspace_id)
        if not result.get("ok"):
            return inventory
        entries = result.get("entries") or []
        names = []
        for entry in entries[:24]:
            path = entry.get("path")
            if entry.get("is_dir") or not isinstance(path, str):
                continue
            windows = PureWindowsPath(path)
            if (
                windows.drive
                or windows.root
                or ".." in windows.parts
                or ":" in path
                or "\x00" in path
            ):
                continue
            names.append(path[:2048])
        inventory["documents"] = names
        inventory["inventory_truncated"] = bool(result.get("truncated") or len(entries) > 24)
    except Exception:
        # A missing local reader is explicit, never permission to invent text.
        inventory["inventory_unavailable"] = True
    return inventory


async def ground_workspace_source(
    source: TopicSource,
    *,
    max_chars: int = 4_000,
    whole: bool = False,
    library: bool = False,
    wait: float = whole_documents.TURN_SECONDS,
) -> TopicSource:
    """Read the document that *source* names; never trust its excerpt or flags.

    The plain call reads the beginning, up to *max_chars*. With *whole* it is
    the entire document, or, when *max_chars* cannot hold it, evenly spread
    parts of it. A document that nobody has asked for before is read behind the
    call: after *wait* seconds the call goes on with what has been read so far.
    A source with a locator is the place the learner picked, and only that place
    is read.

    *library* is for a caller that searches the text and never sends all of it:
    the whole document is returned, whatever its length.
    """
    grounded = source.model_copy(deep=True)
    grounded.excerpt = ""
    grounded.available = False
    metadata: dict[str, Any] = {}
    try:
        metadata = validate_workspace_source(source)
        grounded.source_id = metadata.get("material_id") or metadata["path"]
        limit = max(0, min(int(max_chars), MAX_WHOLE_CHARS if whole else MAX_DOCUMENT_CHARS))
        if limit < 512:
            raise ValueError("workspace_document_budget_exhausted")
        whole = whole and not metadata.get("locator")
        if whole:
            document = await _whole_document(metadata, limit=0 if library else limit, wait=wait)
        else:
            document = await _read_here(metadata, limit=min(limit, MAX_DOCUMENT_CHARS))
        units = document["units"]
        if any(len(unit["assets"]) > 64 for unit in units):
            raise ValueError("workspace_document_visual_limit_select_smaller_range")
        digest, partial_text = document["sha256"], document["partial"]
        excerpt = render_units(metadata["path"], digest, units, partial=partial_text)
        if len(excerpt) > limit and not (whole and library):
            excerpt = render_units(metadata["path"], digest, units, partial=True)[:limit]
            partial_text = True
        # Scanned pages/figures remain usable evidence even when OCR has no
        # reliable text. The generation entrypoints must transmit these assets
        # to a vision model, not mistake this locator header for their content.
        has_visuals = any(row["assets"] for row in units)
        grounded.excerpt = (
            excerpt if has_visuals or any(row["text"].strip() for row in units) else ""
        )
        grounded.available = bool(grounded.excerpt)
        grounded.metadata = {
            **metadata,
            "document_sha256": digest,
            "document": document["document"],
            "format": document["format"],
            "units": units,
            "partial": partial_text,
            "truncated": partial_text,
            "next_cursor": document["next_cursor"],
            "warnings": document["warnings"],
            "coverage": document["coverage"],
            "requires_visual_input": has_visuals,
            "grounded_for_route": grounded.available,
            "documents": [metadata["path"]],
            **{key: document[key] for key in ("units_read", "stopped") if key in document},
        }
        if not grounded.available:
            grounded.metadata["read_error"] = "workspace_document_no_readable_text"
    except Exception as error:
        grounded.metadata = {
            **metadata,
            "partial": True,
            "unavailable_during_generation": True,
            "read_error": _told(error),
        }
    return grounded


def _told(error: Exception) -> str:
    """The code for the learner. The words of the system itself go to the log instead."""
    code = failure_code(str(error))
    if code != str(error):
        logger.warning("A document was not opened. %s: %s", type(error).__name__, error)
    return code


def failure_code(message: str) -> str:
    """What is said about a failure: a code of ours, never the words of the system."""
    known = message.startswith("workspace_document_") and len(message) <= 100
    return message if known else "workspace_document_unavailable"


def render_units(path: str, digest: str, units: list[dict[str, Any]], *, partial: bool) -> str:
    """The text of *units*, each below the place it comes from."""
    state = "partial excerpt; not the entire document" if partial else "read excerpt"
    body = "\n\n".join(f"{unit_header(row)}\n{row['text']}" for row in units)
    return f"[Workspace document: {path}; sha256={digest}; {state}]\n{body}"


def unit_header(row: dict[str, Any]) -> str:
    unseen = int(row.get("pictures_not_shown") or 0)
    note = f"; {unseen} picture(s) here were not looked at" if unseen else ""
    return f"{_unit_place(row)}{row.get('extraction', 'text')}{note}]"


def _unit_place(row: dict[str, Any]) -> str:
    return f"[locator={json.dumps(row['locator'], ensure_ascii=False)}; extraction="


def units_in(text: str, units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The units whose place *text* names, with the pictures the whole had no room for."""
    named = []
    for unit in units:
        if _unit_place(unit) not in text:
            continue
        if unit.get("spare_assets"):
            unit = {**unit, "assets": unit["spare_assets"], "pictures_not_shown": 0}
        named.append(unit)
    return named


def without_unseen_notes(text: str) -> str:
    """*text* for a reader who gets the pictures of these places after all."""
    return _UNSEEN_NOTE.sub("", text)


def overview_of_source(source: TopicSource, *, limit: int) -> TopicSource:
    """A grounded source cut down to what a plan needs: every part of it, briefly."""
    metadata = source.metadata or {}
    units = metadata.get("units") or []
    if not source.available or len(source.excerpt) <= limit:
        return source
    from deeptutor.learning.document_pieces import overview

    path, digest = metadata["path"], metadata["document_sha256"]
    room = max(256, limit - 200 - len(path))
    shown = overview(units, limit=room, overhead=_HEADER_CHARS)
    excerpt = render_units(path, digest, shown, partial=True)
    if any(row.get("headline") for row in shown):
        excerpt = excerpt.replace("\n", "\n(Beginning, then one line about each later part.)\n", 1)
    brief = source.model_copy(deep=True)
    brief.excerpt = excerpt[:limit]
    brief.metadata = {**metadata, "units": shown, "partial": True}
    return brief


def _unit_of(row: dict[str, Any]) -> dict[str, Any]:
    # The reader names the picture of every PDF page. Only a page that text does
    # not cover has to be looked at; for the others the picture is a spare copy,
    # and asking for a vision model to read plain text shut out every other one.
    covered = row.get("kind") == "page" and str(row.get("text") or "").strip()
    must_look = row.get("visual_pending") or row.get("status") == "needs_ocr" or not covered
    assets = [
        {key: item[key] for key in ("id", "mime_type", "locator") if key in item}
        for item in (row.get("assets") or [])
        if must_look and isinstance(item, dict)
    ]
    return {
        "kind": str(row.get("kind") or "text"),
        "text": str(row.get("text") or ""),
        "locator": _locator(row.get("locator")),
        "assets": assets,
        **{
            key: row[key]
            for key in (
                "extraction",
                "status",
                "char_start",
                "char_end",
                "total_chars",
                "truncated_unit",
                "coverage",
                "equations",
                "table",
            )
            if key in row
        },
    }


class _Text:
    """What the reader has given of one version of a document."""

    def __init__(self, metadata: dict[str, Any], *, limit: int) -> None:
        self.metadata = metadata
        self.sha256 = str(metadata.get("document_sha256") or "")
        self.limit = self.room = limit
        self.units: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.answer: dict[str, Any] = {}
        self.cut = False
        self._places: set[str] = set()

    def rest(self) -> dict[str, Any]:
        """What another reading needs to go on with the unit where this one stopped.

        Not the cursor: a later version of the reader may not understand it.
        """
        cut = bool(self.units and self.units[-1].get("truncated_unit"))
        return {
            "units": self.units[: len(self.units) - cut],
            "start_unit": self.answer.get("next_start_unit"),
        }

    def go_on_from(self, kept: dict[str, Any]) -> dict[str, Any]:
        """Take over what an earlier reading of this version has, and say where to go on."""
        self.sha256 = kept["sha256"]
        self.units = list(kept["rest"]["units"])
        self.room -= sum(len(unit["text"]) for unit in self.units)
        self.warnings = list(kept["warnings"])
        start = kept["rest"]["start_unit"]
        return {"start_unit": start} if start else {}

    async def ask(self, chars: int, **position: Any) -> dict[str, Any]:
        """One request, whose answer is the next part of the text.

        An answer about another file or another version is refused.
        """
        path = self.metadata["path"]
        request = {"path": path, "max_chars": chars, **position}
        # Lines and paragraphs are not pages; there max_chars is the only limit.
        if path.lower().endswith(_FLOWING):
            request.pop("max_units", None)
        if self.sha256:
            request["document_sha256"] = self.sha256
        answer = await _ask_reader(self.metadata, **request)
        if not answer.get("ok"):
            refused = ValueError(await asyncio.to_thread(_refusal, self.metadata, answer))
            refused.retryable = bool((answer.get("error") or {}).get("retryable"))
            raise refused
        workspace_id = self.metadata["workspace_id"]
        if answer.get("workspace_id", workspace_id) != workspace_id or answer.get("path") != path:
            raise ValueError("workspace_document_identity_mismatch")
        digest = (answer.get("document") or {}).get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise ValueError("workspace_document_hash_unavailable")
        if digest.lower() != (self.sha256 or digest.lower()):
            raise ValueError("workspace_document_changed_reselect_source")
        self.sha256 = digest.lower()
        self.answer = answer
        return answer

    def take(self) -> int:
        """Add the units of the last answer, as far as there is room for them."""
        notes = self.answer.get("warnings") or []
        self.warnings.extend(note for note in notes if note not in self.warnings)
        taken = 0
        for row in self.answer.get("units") or []:
            unit = _unit_of(row)
            text = unit["text"][: self.room]
            last = self.units[-1] if self.units else unit
            if row.get("char_start") and last is not unit and last["locator"] == unit["locator"]:
                # The previous request ended inside this unit.
                self.units[-1] = {
                    **last,
                    "text": last["text"] + text,
                    "assets": last["assets"] or unit["assets"],
                    "truncated_unit": unit.get("truncated_unit", False),
                }
            else:
                place = json.dumps([unit["locator"], row.get("char_start") or 0], sort_keys=True)
                if place in self._places:
                    continue
                self._places.add(place)
                self.units.append({**unit, "text": text})
            self.cut = self.cut or len(text) < len(unit["text"])
            self.room -= len(text)
            taken += 1
        return taken

    def document(self, *, start: int = 1) -> dict[str, Any]:
        """The units so far, in pieces of a useful size, with what is known about them."""
        from deeptutor.learning.document_pieces import pieces_of

        answer = self.answer
        about = answer["document"]
        count = about.get("unit_count")
        return {
            "sha256": self.sha256,
            "document": {
                key: about[key] for key in ("sha256", "bytes", "unit_count") if key in about
            },
            "format": answer.get("format"),
            "units": pieces_of(self.units),
            "partial": bool(
                self.cut
                or answer.get("truncated")
                or answer.get("next_cursor")
                or answer.get("status") == "partial"
                and not _only_pictures_missing(answer)
                or type(count) is int
                and count > len(self.units)
                or start > 1
            ),
            "next_cursor": answer.get("next_cursor"),
            "warnings": list(self.warnings),
            "coverage": answer.get("coverage") or {},
        }


class _Pace:
    """How long the rest of a document takes, judged by the requests so far."""

    def __init__(self) -> None:
        #: Whether the document is a scan. The reader tells with its first answer,
        #: before it recognizes anything: a cover, or the page that a library puts
        #: before a scan, does not.
        self.scanned: bool | None = None
        #: About how many units have text that must still be recognized.
        self.to_recognize = 0
        #: Seconds for one of them or, when there is none, for any unit.
        self.seconds: float | None = None
        self._of_pictures = False
        self._measured = False

    def go_on_from(self, kept: dict[str, Any]) -> None:
        self.scanned = kept["recognized"]
        self.to_recognize, self.seconds = kept["to_recognize"], kept["pace"]
        self._of_pictures = bool(self.to_recognize)

    def pictures(self) -> int:
        """How many pages the next request may recognize.

        None, until the reader has come to such a page: with none, a request does
        not wait behind those that may. Then one, to tell how long the others
        take; a first message waits for no more than that.
        """
        if not self.to_recognize:
            return 0
        return 1 if self.seconds is None else _REQUEST_RECOGNIZED

    def learn(self, answer: dict[str, Any], taken: int, *, read: int, elapsed: float) -> None:
        """An answer with *taken* more units, *read* in all, came after *elapsed* seconds."""
        coverage = answer.get("coverage") or {}
        count = (answer.get("document") or {}).get("unit_count") or 0
        recognized = coverage.get("ocr_pages") or 0
        alone = self.pictures() == 1
        self.to_recognize = coverage.get("to_recognize", max(0, self.to_recognize - recognized))
        if self.scanned is None:
            self.scanned = 2 * (recognized + self.to_recognize) > count
        if answer.get("engine") == "mineru":  # The learner's own engine looks at every page.
            recognized, self.to_recognize = taken, max(0, count - read)
        if self._of_pictures != bool(self.to_recognize):
            self.seconds, self._measured = None, False
            self._of_pictures = bool(self.to_recognize)
        if not taken or self._of_pictures != bool(recognized):
            return  # Pages of one kind say nothing about those of the other.
        seconds = elapsed / (recognized or taken)
        if alone and recognized:
            self.seconds = seconds * _FIRST_SHARE
            return
        self.seconds = 0.7 * self.seconds + 0.3 * seconds if self._measured else seconds
        self._measured = True

    def known(self) -> dict[str, Any]:
        return {
            "recognized": bool(self.scanned),
            "to_recognize": self.to_recognize,
            "pace": self.seconds,
        }


async def _read_here(metadata: dict[str, Any], *, limit: int) -> dict[str, Any]:
    """The beginning of a document, or the place that the learner picked in it."""
    requested = metadata.get("locator", {})
    start = next(
        (requested[key] for key in ("unit", "page", "slide", "line_start") if key in requested),
        None,
    )
    # DOCX paragraphs and tables have separate counters, not page numbers.
    if requested and start is None:
        raise ValueError("workspace_document_locator_requires_unit")
    text = _Text(metadata, limit=limit)
    await text.ask(limit, max_units=MAX_DOCUMENT_UNITS, **({"start_unit": start} if start else {}))
    text.take()
    seen: set[str] = set()
    # A place the learner picked is one place, not the rest of the book.
    while not requested and len(seen) < 3 and text.room >= 256:
        follow = text.answer.get("next_cursor")
        if not follow or follow in seen:
            break
        seen.add(follow)
        await text.ask(text.room, max_units=MAX_DOCUMENT_UNITS, cursor=follow)
        if not text.take():
            break
    document = text.document(start=start or 1)
    _spare_pictures(document["units"])
    return document


async def begin_reading(
    sources: Sequence[TopicSource], *, goal: str = "", taught: Collection[str] = ()
) -> None:
    """Have the files among some materials read to their end, behind what comes next.

    *goal* and *taught* say which ones of a large knowledge base are read
    (:func:`~deeptutor.learning.knowledge_documents.files_of`).
    """
    await materials_progress(sources, whole=True, goal=goal, taught=taught, wait=0.0)


async def end_reading(
    sources: Sequence[TopicSource],
    *,
    others: Sequence[TopicSource],
    goal: str = "",
    taught: Collection[str] = (),
) -> None:
    """These materials left a goal: their files are not read to the end for it any more.

    A scanned textbook would keep half of the processor busy for an hour. What the
    *others*, the materials of all goals that are left, name as well is read on. A
    conversation that needs such a file asks for it again with its next question.
    """

    def files(of: Sequence[TopicSource]) -> dict[str, dict[str, Any]]:
        found = {}
        for one in knowledge_documents.files_of(of, goal=goal, taught=taught):
            for document in one.documents:
                try:
                    metadata = validate_workspace_source(document)
                except Exception:  # The file is gone. Reading it ends by itself.
                    continue
                found[whole_documents.document_key(metadata)] = metadata
        return found

    left, still = await asyncio.to_thread(lambda: (files(sources), files(others)))
    for key in left.keys() - still.keys():
        await whole_documents.drop(left[key])


async def materials_progress(
    sources: Sequence[TopicSource],
    *,
    whole: bool,
    goal: str = "",
    taught: Collection[str] = (),
    wait: float = whole_documents.NOTE_SECONDS,
) -> list[whole_documents.Progress]:
    """How far each of some materials has been read. Asking begins the reading.

    What is no file has nothing to wait for and counts as ready. So does a base
    that the learner is only looking at: nobody reads dozens of documents for that.
    """
    found = await asyncio.to_thread(
        knowledge_documents.files_of, sources, goal=goal, taught=taught
    )

    async def of(source: TopicSource, files: knowledge_documents.Files) -> Any:
        in_base = source.kind == TopicSourceKind.KNOWLEDGE_BASE
        if not files.documents or in_base and not whole:
            return whole_documents.Progress("ready")
        rows = await asyncio.gather(
            *(reading_progress(document, whole=whole, wait=wait) for document in files.documents)
        )
        return _of_all(rows) if in_base else rows[0]

    return list(await asyncio.gather(*map(of, sources, found)))


def _of_all(rows: Sequence[whole_documents.Progress]) -> whole_documents.Progress:
    """How far the documents of a base have been read. One that cannot be read is done with."""
    under_way = [row for row in rows if row.state in {"reading", "waiting"}]
    known = [row.seconds_left for row in under_way if row.seconds_left is not None]
    failed = [row.error for row in rows if row.state == "failed" and not row.units_read]
    state = "reading" if under_way else "failed" if len(failed) == len(rows) else "ready"
    return whole_documents.Progress(
        state,
        units_read=len(rows) - len(under_way),
        unit_count=len(rows),
        format="documents",
        recognized=any(row.recognized for row in under_way),
        # Those that have not begun say nothing about their time yet.
        seconds_left=sum(known) if known and len(known) == len(under_way) else None,
        error=failed[0] if state == "failed" else "",
    )


async def reading_progress(
    source: TopicSource, *, whole: bool, wait: float = whole_documents.NOTE_SECONDS
) -> whole_documents.Progress:
    """How far the text of *source* has been read. Asking begins the reading.

    See :func:`~deeptutor.learning.whole_documents.progress_of` for *whole*.
    """
    try:
        metadata = validate_workspace_source(source)
        if metadata.get("locator"):  # One place is read when it is needed.
            return whole_documents.Progress("ready")
        progress = await whole_documents.progress_of(
            *await way_to_read(metadata), whole=whole, wait=wait
        )
    except Exception as error:
        progress = whole_documents.Progress("failed", error=str(error))
    return replace(progress, error=failure_code(progress.error)) if progress.error else progress


async def way_to_read(metadata: dict[str, Any]) -> tuple[Any, Any, Any]:
    """What :mod:`~deeptutor.learning.whole_documents` has to know about a document."""
    looks = await asyncio.to_thread(_looks_of, metadata)
    return (
        metadata,
        lambda kept: looks["file"] is not None and kept["looks"] == looks,
        partial(_read_on, {key: metadata[key] for key in metadata if key != "document_sha256"}),
    )


async def _whole_document(metadata: dict[str, Any], *, limit: int, wait: float) -> dict[str, Any]:
    """All of a document, or evenly spread parts that fit into *limit* characters."""
    document = await whole_documents.text_of(*await way_to_read(metadata), wait=wait)
    if metadata.get("document_sha256", document["sha256"]) != document["sha256"]:
        raise ValueError("workspace_document_changed_reselect_source")
    if limit and sum(len(row["text"]) + _HEADER_CHARS for row in document["units"]) > limit:
        document["units"], document["partial"] = _spread(document["units"], limit), True
    _spare_pictures(document["units"])
    return document


async def _read_on(
    metadata: dict[str, Any], kept: dict[str, Any] | None
) -> AsyncIterator[dict[str, Any]]:
    """Read a document to its end and yield all of it so far after each request.

    What is *kept* of the same version is not read again, unless the learner has
    chosen another way of reading since then. Neither is a file whose content was
    read in another place.
    """
    number = next(_numbers)
    looks = await asyncio.to_thread(_looks_of, metadata)
    text = _Text(metadata, limit=whole_documents.MAX_LIBRARY_CHARS)
    position: dict[str, Any] = {}
    pace = _Pace()
    version, form = await asyncio.to_thread(_version_of, metadata)
    if kept and version is None:
        about = (await text.ask(512, max_units=1, max_recognized=0))["document"]
        version = about["sha256"].lower()
    if kept and version != kept["sha256"]:
        kept = None
    if kept:
        same_way = kept["looks"]["read"] == looks["read"]
        if same_way or kept["complete"]:
            yield {**kept, "looks": looks if same_way else kept["looks"]}
        if same_way and kept["complete"]:
            return
        kept = kept if same_way else None
    if form:
        async for other in whole_documents.read_elsewhere(version + form):
            if other["looks"]["read"] != looks["read"] or kept and not _further(other, kept):
                continue
            kept = {**other, "looks": looks}
            yield kept
            if kept["complete"]:
                return
    if kept:
        position = text.go_on_from(kept)
        pace.go_on_from(kept)
    while True:
        pictures = pace.pictures()
        began = awake.seconds()
        async with _in_turn(metadata, pictures, number):
            await text.ask(
                min(text.room, _REQUEST_CHARS),
                max_units=_REQUEST_UNITS,
                max_recognized=pictures,
                **position,
            )
        elapsed = awake.seconds() - began
        taken, follow = text.take(), {"cursor": text.answer.get("next_cursor")}
        pace.learn(text.answer, taken, read=len(text.units), elapsed=elapsed)
        # A request that brought nothing is repeated only if more may be recognized.
        stuck = (follow, pace.pictures()) == (position, pictures)
        complete = not follow["cursor"] or stuck or text.room < 256
        position = follow
        if complete and looks != await asyncio.to_thread(_looks_of, metadata):
            looks = {**looks, "file": None}  # It was changed meanwhile, or is being changed.
        so_far = {**text.document(), "complete": complete, "looks": looks}
        so_far["content"] = text.sha256 + form if form else ""
        if complete and follow["cursor"]:
            # It ends here, but the document does not. Nobody may take this for all of it.
            so_far |= {"units_read": len(text.units), "stopped": True}
        if complete:
            yield so_far
            return
        yield {**so_far, "units_read": len(text.units), "rest": text.rest(), **pace.known()}


async def read_pages(
    source: TopicSource, wanted: Callable[[], Sequence[int]]
) -> AsyncIterator[tuple[dict[int, str], dict[str, Any]]]:
    """The text of some pages of a PDF, and what :class:`_Pace` knows about the others.

    Whoever chose page 250 of a scan does not wait for the 249 before it. *wanted*
    is asked before each request which pages are still missing, in their order.
    """
    text, pace = _Text(validate_workspace_source(source), limit=0), _Pace()
    while pages := wanted():
        pictures = pace.pictures()
        # A request takes as long as a dozen pages with a text of their own: it
        # brings the ones between two of them along. A scanned page takes seconds.
        near = 1 if pictures else _NEAR_PAGES
        last = first = pages[0]
        for page in pages[1:]:
            if page - last > near or page - first >= _REQUEST_UNITS:
                break
            last = page
        began = awake.seconds()
        async with _in_turn({}, pictures):
            answer = await text.ask(
                _REQUEST_CHARS,
                start_unit=first,
                max_units=last - first + 1,
                max_recognized=pictures,
            )
        found: dict[int, str] = {}
        for row in answer.get("units") or []:
            page = _locator(row.get("locator")).get("page")
            # One that did not fit in begins the next request.
            if page and (page == first or not row.get("truncated_unit")):
                found[page] = str(row.get("text") or "").strip()
        pace.learn(answer, len(found), read=last, elapsed=awake.seconds() - began)
        if first not in found and pace.pictures() == pictures:
            raise ValueError("workspace_document_no_readable_text")
        yield found, pace.known()


async def pages_read_before(source: TopicSource) -> dict[int, str]:
    """The pages of a PDF whose text is kept already, wherever the same file was read."""
    metadata = validate_workspace_source(source)
    looks, (version, form) = await asyncio.gather(
        asyncio.to_thread(_looks_of, metadata), asyncio.to_thread(_version_of, metadata)
    )
    kept = await asyncio.to_thread(whole_documents.kept_for, f"{version}{form}") if form else None
    if kept is None or kept["looks"]["read"] != looks["read"]:
        return {}
    pages: dict[int, list[str]] = {}
    for unit in kept["units"]:
        if page := unit["locator"].get("page"):
            pages.setdefault(page, []).append(unit["text"])
    if not kept["complete"]:  # The last one may go on with the next request.
        pages.pop(max(pages, default=0), None)
    return {page: "\n\n".join(parts).strip() for page, parts in pages.items()}


def _further(one: dict[str, Any], other: dict[str, Any]) -> bool:
    return one["complete"] or one["units_read"] > other["units_read"]


class _Queue:
    """Lets so many through at once; whoever has the lowest number goes next."""

    def __init__(self, places: int) -> None:
        self._places = places
        self._inside: set[tuple[int, int]] = set()
        self._line: list[tuple[int, int]] = []
        self._moved = threading.Condition()

    def line_up(self, number: tuple[int, int]) -> None:
        with self._moved:
            bisect.insort(self._line, number)
            self._move()

    def wait(self, number: tuple[int, int]) -> None:
        with self._moved:
            self._moved.wait_for(lambda: number not in self._line)

    def leave(self, number: tuple[int, int]) -> None:
        """Out of the queue, also for one who has not been let through yet."""
        with self._moved:
            if number in self._line:
                self._line.remove(number)
            self._inside.discard(number)
            self._move()

    def _move(self) -> None:
        while self._line and len(self._inside) < self._places:
            self._inside.add(self._line.pop(0))
        self._moved.notify_all()


#: The reader recognizes for one request after the other. Scanned textbooks take
#: turns here, because a request that waits there has a process of its own.
_recognizing = _Queue(1)
#: Every request is a process. The dozens of documents of a knowledge base would
#: start as many at once, and nothing else on the computer would move.
_opening = _Queue(2)
_numbers = itertools.count()


@contextlib.asynccontextmanager
async def _in_turn(
    metadata: dict[str, Any], pictures: int, number: int = 0
) -> AsyncIterator[None]:
    """Until it is the turn of a request that may recognize so many *pictures*.

    What the learner chose by itself goes before the documents of a base, and
    these are read one after the other, by the *number* that each reading has.
    """
    in_base = bool(metadata.get("kb_name"))
    queue = _recognizing if pictures else _opening if in_base else None
    if queue is None:
        yield
        return
    turn = (1, number) if in_base else (0, next(_numbers))
    queue.line_up(turn)
    try:
        await asyncio.to_thread(queue.wait, turn)
        yield
    finally:
        queue.leave(turn)


def _spread(units: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Parts from all over a document say more about it than its first chapters do."""
    parts = max(1, limit // _PART_CHARS)
    chosen: list[dict[str, Any]] = []
    at = 0
    for part in range(parts):
        at, room = max(at, part * len(units) // parts), limit // parts
        while at < len(units) and room > _HEADER_CHARS:
            text = units[at]["text"][: room - _HEADER_CHARS]
            chosen.append({**units[at], "text": text})
            room -= len(text) + _HEADER_CHARS
            at += 1
    return chosen


def present_original(source: TopicSource) -> dict[str, Any]:
    """The file itself for the file preview, whether or not its text could be read."""
    from deeptutor.services.workspace import get_content_workspace_service

    metadata = validate_workspace_source(source)
    if metadata.get("material_id"):  # The library has a reader of its own.
        raise ValueError("workspace_document_path_invalid")
    if metadata.get("kb_name"):
        return knowledge_documents.present(metadata)
    service = get_content_workspace_service()
    binding = service.binding_by_id(metadata["workspace_id"])
    if not service.resolve(binding, metadata["path"]).is_file():
        raise ValueError("workspace_document_gone")
    return service.publish(binding, [{"path": metadata["path"]}])[0].to_dict()


def _original(metadata: dict[str, Any]) -> Path | str:
    """The file of a document, or the version of one that was cut up at its import."""
    if elsewhere := _keeper_of(metadata):
        return elsewhere.original(metadata)
    from deeptutor.services.workspace import get_content_workspace_service

    service = get_content_workspace_service()
    return service.resolve(service.binding_by_id(metadata["workspace_id"]), metadata["path"])


def _refusal(metadata: dict[str, Any], answer: dict[str, Any]) -> str:
    """Why the reader does not open a document: a code for what can be done about it."""
    from deeptutor.reading.extract import READER_REASONS

    error = answer.get("error")
    reason = READER_REASONS.get(str(error.get("code"))) if isinstance(error, dict) else None
    if reason is None:
        try:
            original = _original(metadata)
            gone = isinstance(original, Path) and not original.exists()
        except Exception:
            gone = True
        reason = "gone" if gone else "unavailable"
        # What the learner is told does not say why, so the log has to.
        logger.warning("A document was not opened. The reader says: %s", error)
    return f"workspace_document_{reason}"


def _looks_of(metadata: dict[str, Any]) -> dict[str, Any]:
    """How a document looks without opening it, and how it would be read now.

    As long as both are the same, so is its text. ``file`` is ``None`` when
    nothing can be told about it: then the reader has to be asked.
    """
    from integration.workspace_documents import reading_choices

    try:
        file: Any = _original(metadata)
        if not isinstance(file, str):
            stat = file.stat()
            file = [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino]
    except Exception:
        file = None
    return {"file": file, "read": reading_choices()}


def _version_of(metadata: dict[str, Any]) -> tuple[str | None, str]:
    """The hash of a document as it is now, without a place in the reader's queue.

    With it comes the form of the file, as the reader goes by the end of its name.
    Two files with the same content and form have the same text.
    """
    try:
        original = _original(metadata)
        if isinstance(original, str):
            return original, ""
        with original.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest(), original.suffix.lower()
    except Exception:
        return None, ""


def _only_pictures_missing(result: dict[str, Any]) -> bool:
    """Whether the text was read to its end, with pictures left to look at."""
    coverage = result.get("coverage") or {}
    return bool(coverage.get("text_layer_complete")) and set(
        coverage.get("unresolved") or []
    ) <= {"visual_content_requires_model"}


def _spare_pictures(units: list[dict[str, Any]]) -> None:
    """Keep the pictures a model can be shown at once, and name the others.

    Pages without any text come first: nothing else says what is on them.
    """
    from deeptutor.learning.workspace_visuals import MAX_VISUAL_IMAGES

    room = MAX_VISUAL_IMAGES
    for unit in sorted(units, key=lambda row: bool(row["text"].strip())):
        if not unit["assets"]:
            continue
        if len(unit["assets"]) <= room or room == MAX_VISUAL_IMAGES:
            room -= len(unit["assets"])
            continue
        unit["pictures_not_shown"] = len(unit["assets"])
        unit["spare_assets"], unit["assets"] = unit["assets"], []
