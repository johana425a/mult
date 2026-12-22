"""DeepSteam bounded document grounding within the trusted content workspace.

Source metadata identifies a document; it never authorizes a root or switches
the active workspace. Text and provenance come only from the document reader.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import copy
import json
from pathlib import PurePosixPath, PureWindowsPath
import re
import threading
from typing import Any

from deeptutor.learning import whole_documents
from deeptutor.learning.models import TopicSource
from deeptutor.services.workspace.context import current_workspace_id

MAX_DOCUMENT_CHARS = 24_000
MAX_DOCUMENT_UNITS = 8
#: A whole textbook chapter by chapter, about 150 pages of dense print.
MAX_WHOLE_CHARS = 400_000
_REQUEST_CHARS = 60_000
_MAX_REQUESTS = 40
_KEPT_DOCUMENTS = 4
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
    """Resolve identity from the active trusted context, never source origins."""
    metadata = source.metadata or {}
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
    digest = metadata.get("document_sha256")
    if digest is not None and (
        not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest)
    ):
        raise ValueError("workspace_document_hash_invalid")
    return {
        "workspace_id": trusted,
        "content_workspace_id": current_workspace_id(),
        "path": path,
        **({"document_sha256": digest.lower()} if digest else {}),
        **({"locator": _locator(metadata["locator"])} if metadata.get("locator") else {}),
    }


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
    source: TopicSource, *, max_chars: int = 4_000, whole: bool = False, library: bool = False
) -> TopicSource:
    """Read the document that *source* names; never trust its excerpt or flags.

    The plain call reads the beginning, up to *max_chars*. With *whole* it reads
    to the end, or, when *max_chars* cannot hold the document, evenly spread
    parts of it. A source with a locator is the place the learner picked, and
    only that place is read.

    *library* is for a caller that searches the text and never sends all of it:
    the whole document is returned, whatever its length, once it has been read
    behind an earlier call.
    """
    grounded = source.model_copy(deep=True)
    grounded.excerpt = ""
    grounded.available = False
    metadata: dict[str, Any] = {}
    try:
        metadata = validate_workspace_source(source)
        grounded.source_id = metadata["path"]
        limit = max(0, min(int(max_chars), MAX_WHOLE_CHARS if whole else MAX_DOCUMENT_CHARS))
        if limit < 512:
            raise ValueError("workspace_document_budget_exhausted")
        document = await _read_through(metadata, limit=limit, whole=whole, library=library)
        units = document["units"]
        if any(len(unit["assets"]) > 64 for unit in units):
            raise ValueError("workspace_document_visual_limit_select_smaller_range")
        digest, partial = document["sha256"], document["partial"]
        excerpt = render_units(metadata["path"], digest, units, partial=partial)
        if len(excerpt) > limit and not document.get("in_full"):
            excerpt = render_units(metadata["path"], digest, units, partial=True)[:limit]
            partial = True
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
            "partial": partial,
            "truncated": partial,
            "next_cursor": document["next_cursor"],
            "warnings": document["warnings"],
            "coverage": document["coverage"],
            "requires_visual_input": has_visuals,
            "grounded_for_route": grounded.available,
            "documents": [metadata["path"]],
        }
        if not grounded.available:
            grounded.metadata["read_error"] = "workspace_document_no_readable_text"
    except Exception as error:
        code = str(error)
        if not code.startswith("workspace_document_") or len(code) > 100:
            code = "workspace_document_unavailable"
        grounded.metadata = {
            **metadata,
            "partial": True,
            "unavailable_during_generation": True,
            "read_error": code,
        }
    return grounded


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


#: Turns read in threads of their own, so every use holds the lock.
_whole_documents: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
_whole_lock = threading.Lock()


def _recalled(identity: tuple) -> dict[str, Any] | None:
    with _whole_lock:
        if identity in _whole_documents:
            _whole_documents.move_to_end(identity)
        return _whole_documents.get(identity)


def _remembered(identity: tuple, document: dict[str, Any]) -> dict[str, Any]:
    """Keep *document* and return a copy that the caller may change."""
    with _whole_lock:
        _whole_documents[identity] = document
        _whole_documents.move_to_end(identity)
        while len(_whole_documents) > _KEPT_DOCUMENTS:
            _whole_documents.popitem(last=False)
    return copy.deepcopy(document)


async def _read_through(
    metadata: dict[str, Any], *, limit: int, whole: bool, library: bool = False
) -> dict[str, Any]:
    """Read *metadata*'s document in as many requests as its length needs."""
    requested = metadata.get("locator", {})
    start = next(
        (requested[key] for key in ("unit", "page", "slide", "line_start") if key in requested),
        None,
    )
    # DOCX paragraphs and tables have separate counters, not page numbers.
    if requested and start is None:
        raise ValueError("workspace_document_locator_requires_unit")
    if requested:
        # The pages from there on, not the rest of the book.
        whole, limit = False, min(limit, MAX_DOCUMENT_CHARS)
    library = library and whole
    identity = (metadata["workspace_id"], metadata["path"], limit)
    in_full = (*identity[:2], whole_documents.MAX_LIBRARY_CHARS)
    flowing = metadata["path"].lower().endswith(_FLOWING)

    async def read(chars: int, **position: Any) -> dict[str, Any]:
        request = {"path": metadata["path"], "max_chars": chars, **position}
        # Lines and paragraphs are not pages; there max_chars is the only limit.
        if not flowing:
            request.setdefault("max_units", 40 if whole else MAX_DOCUMENT_UNITS)
        if metadata.get("document_sha256"):
            request["document_sha256"] = metadata["document_sha256"]
        result = await _read_document(metadata["workspace_id"], **request)
        if not result.get("ok"):
            raise ValueError("workspace_document_unavailable")
        if (
            result.get("workspace_id", metadata["workspace_id"]) != metadata["workspace_id"]
            or result.get("path") != metadata["path"]
        ):
            raise ValueError("workspace_document_identity_mismatch")
        digest = (result.get("document") or {}).get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise ValueError("workspace_document_hash_unavailable")
        if metadata.get("document_sha256", digest.lower()) != digest.lower():
            raise ValueError("workspace_document_changed_reselect_source")
        return result

    def read_the_rest(sha256: str) -> None:
        version = {**metadata, "document_sha256": sha256}
        whole_documents.read_behind(
            metadata,
            sha256,
            lambda: _read_through(version, limit=whole_documents.MAX_LIBRARY_CHARS, whole=True),
        )

    kept = _recalled(identity) if whole else None
    full = _recalled(in_full) if library else None
    on_disk = library and whole_documents.may_be_kept(metadata)
    if kept or full or on_disk:
        # Every lesson asks for the whole document again. One short read proves
        # that it is still the same file.
        now = (await read(512, max_units=1))["document"]["sha256"].lower()
        if on_disk and (full is None or full["sha256"] != now):
            full = await asyncio.to_thread(whole_documents.load, metadata, now)
        if full and full["sha256"] == now:
            return _remembered(in_full, full)
        if kept and kept["sha256"] == now:
            if library and kept["cut"]:
                read_the_rest(now)
            return copy.deepcopy(kept)

    begin = {"start_unit": start} if start is not None else {}
    result = await read(min(limit, _REQUEST_CHARS), **begin)
    sha256 = result["document"]["sha256"].lower()
    count = result["document"].get("unit_count")
    total = count if type(count) is int else 0
    units: list[dict[str, Any]] = []
    places: set[str] = set()
    warnings: list[str] = []
    room, omitted, skipped = limit, False, False

    def take(answer: dict[str, Any]) -> int:
        nonlocal room, omitted
        warnings.extend(note for note in answer.get("warnings") or [] if note not in warnings)
        taken = 0
        for row in answer.get("units") or []:
            unit = _unit_of(row)
            if row.get("char_start") and units and units[-1]["locator"] == unit["locator"]:
                # The previous request ended inside this unit.
                text = unit["text"][:room]
                units[-1]["text"] += text
                units[-1]["assets"] = units[-1]["assets"] or unit["assets"]
            else:
                place = json.dumps([unit["locator"], row.get("char_start") or 0], sort_keys=True)
                if place in places:
                    continue
                places.add(place)
                text = unit["text"][:room]
                units.append({**unit, "text": text})
            omitted = omitted or len(text) < len(unit["text"])
            room -= len(text)
            taken += 1
        return taken

    take(result)
    follow = result.get("next_cursor")
    if whole and follow and total and units:
        read_chars = limit - room
        parts = -(-limit // _REQUEST_CHARS)
        if read_chars / len(units) * total > limit * 1.2 and parts > 1:
            # Too long to hold. Parts from all over it say more about it than
            # its first chapters do.
            units.clear(), places.clear()
            room, skipped, follow = limit, True, None
            share = limit // parts
            for part in range(parts):
                position = {"start_unit": 1 + part * total // parts}
                take(await read(share, **position))
                if room < 256:
                    break
    seen: set[str] = set()
    # A place the learner picked is one place; a plain call stays short.
    requests = max(_MAX_REQUESTS, limit // 10_000) if whole else 0 if requested else 3
    while follow and follow not in seen and len(seen) < requests and room >= 256:
        seen.add(follow)
        result = await read(min(room, _REQUEST_CHARS), cursor=follow)
        if not take(result):
            break
        follow = result.get("next_cursor")

    from deeptutor.learning.document_pieces import pieces_of

    _spare_pictures(units)
    document = {
        "sha256": sha256,
        "document": {
            key: result["document"][key]
            for key in ("sha256", "bytes", "unit_count")
            if key in result["document"]
        },
        "format": result.get("format"),
        "units": pieces_of(units),
        "partial": bool(
            omitted
            or skipped
            or result.get("truncated")
            or result.get("next_cursor")
            or result.get("status") == "partial"
            and not _only_pictures_missing(result)
            or total > len(units)
            or start
            and start > 1
        ),
        "next_cursor": result.get("next_cursor"),
        "warnings": warnings,
        "coverage": result.get("coverage") or {},
        "in_full": whole and identity == in_full,
    }
    document["cut"] = bool(
        omitted
        or skipped
        or result.get("next_cursor")
        or limit - room + _HEADER_CHARS * len(document["units"]) > limit
    )
    if not whole:
        return document
    if library and document["cut"]:
        read_the_rest(sha256)
    return _remembered(identity, document)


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
