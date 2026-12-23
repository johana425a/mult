"""Documents of the reading library as material of a course or a book (ADR 0069).

What the learner put into Immersive Reading is material like a file in the
folder of a workspace: the same version check, the same places, the same
pictures. Only the way to its text differs.

A PDF is opened by the document reader, as if it lay in the folder. Everything
else was cut into units when it was imported. Those units are what the reader
shows, so a lesson names places that the learner finds there.

Every answer has the form of ``integration.workspace_documents``, so
:mod:`~deeptutor.learning.workspace_sources` treats both alike.
"""

from __future__ import annotations

import asyncio
import base64
from collections import Counter
from functools import lru_cache
import hashlib
import io
from pathlib import Path
import re
from typing import Any

from deeptutor.learning.document_pieces import PIECE_CHARS

#: A chapter of an e-book is far too long to be one passage.
_MAX_PIECE_CHARS = 2 * PIECE_CHARS
_KEPT_DOCUMENTS = 4
_MAX_IMAGE_PIXELS = 40_000_000
_MARKER = re.compile(r"[ \t]*\[(?:图片|Image) \d+: ([^\]\s]+)\]\n?")


def _library(workspace_id: str) -> Any:
    from deeptutor.reading.store import ReadingStore
    from deeptutor.services.workspace.context import workspace_context

    # The store keeps the place it was made in. Another account's workspace, or
    # one that is gone, is refused here.
    with workspace_context(workspace_id):
        return ReadingStore()


def _opened(workspace_id: str, material_id: str) -> tuple[Any, Any]:
    from deeptutor.multi_user.learning_access import learning_material_allowed
    from deeptutor.reading.models import ReadingError

    if not learning_material_allowed(material_id):
        raise ValueError("workspace_document_scope_mismatch")
    store = _library(workspace_id)
    try:
        return store, store.manifest(material_id)
    except ReadingError as error:
        raise ValueError("workspace_document_gone") from error


def identify(metadata: dict[str, Any]) -> dict[str, Any]:
    """Which document of which library this is, and what the library calls it.

    A library that was moved is found where the course or the book is now.
    """
    from deeptutor.services.workspace.context import current_workspace_id

    material_id = metadata.get("material_id")
    named = metadata.get("content_workspace_id") or ""
    if not isinstance(material_id, str) or not isinstance(named, str):
        raise ValueError("workspace_document_path_invalid")
    workspace_id, manifest = named, None
    for workspace_id in dict.fromkeys((named, current_workspace_id())):
        try:
            _, manifest = _opened(workspace_id, material_id)
            break
        except ValueError as error:
            refused = error
    if manifest is None:
        known = str(refused).startswith("workspace_document_")
        raise ValueError(str(refused) if known else "workspace_document_gone") from refused
    name = " ".join((manifest.title or manifest.filename or material_id).split())
    return {
        "workspace_id": workspace_id,
        "content_workspace_id": workspace_id,
        "material_id": manifest.material_id,
        "path": name[:300],
    }


def original(identity: dict[str, Any]) -> Path | str:
    """The PDF that the document reader opens, or else the version of the units."""
    store, manifest = _opened(identity["workspace_id"], identity["material_id"])
    return _pdf(store, manifest) or _version(manifest)


def _pdf(store: Any, manifest: Any) -> Path | None:
    return store.raw_path(manifest.material_id) if manifest.render_mode == "pdf" else None


async def answer(identity: dict[str, Any], action: str, **request: Any) -> dict[str, Any]:
    """Read text (``read``) or one picture (``asset``) of the document."""
    request.pop("path", None)
    store, manifest = await asyncio.to_thread(
        _opened, identity["workspace_id"], identity["material_id"]
    )
    pdf = _pdf(store, manifest)
    if pdf is not None:
        from integration.workspace_documents import read_managed_document

        result = await read_managed_document(pdf.parent, pdf.name, action=action, **request)
    else:
        result = await asyncio.to_thread(
            _picture if action == "asset" else _passage, store, manifest, **request
        )
    return {**result, "workspace_id": identity["workspace_id"], "path": identity["path"]}


# -- what was cut into units at the import ---------------------------------


def _version(manifest: Any) -> str:
    seed = f"{manifest.source_hash or manifest.material_id}:{manifest.revision}"
    return hashlib.sha256(seed.encode()).hexdigest()


def _rows(store: Any, manifest: Any) -> tuple[dict[str, Any], ...]:
    return _rows_of(str(store.root), manifest.material_id, _version(manifest))


@lru_cache(maxsize=_KEPT_DOCUMENTS)
def _rows_of(root: str, material_id: str, _version: str) -> tuple[dict[str, Any], ...]:
    from deeptutor.reading.service import unit_timestamps
    from deeptutor.reading.store import ReadingStore

    store = ReadingStore(root)
    manifest = store.manifest(material_id)
    if manifest.unit == "segment":
        return tuple(_spoken(store.iter_units(material_id), unit_timestamps(store, manifest)))
    names = {} if manifest.unit in {"page", "slide"} else _names(store.outline(material_id))
    pictures: dict[int, list[str]] = {}
    for item in store.media_items(material_id):
        pictures.setdefault(int(item.get("locator") or 0), []).append(str(item["name"]))
    rows: list[dict[str, Any]] = []
    for number, text in store.iter_units(material_id):
        place: dict[str, Any] = (
            {manifest.unit: number} if manifest.unit in {"page", "slide"} else {"unit": number}
        )
        if number in names:
            place["section"] = names[number]
        parts = _parts(_MARKER.sub("", text).strip())
        for index, part in enumerate(parts, 1):
            locator = {**place, **({"part": str(index)} if len(parts) > 1 else {})}
            rows.append(
                {
                    "kind": manifest.unit,
                    "text": part,
                    "locator": locator,
                    "extraction": "text",
                    # Shown with the first part: nothing says where in it they are.
                    "assets": [
                        {"id": f"{number}/{name}", "mime_type": "image/png", "locator": locator}
                        for name in dict.fromkeys(pictures.get(number, []))
                        if index == 1
                    ],
                }
            )
    return tuple(rows)


def _names(outline: Any) -> dict[int, str]:
    """The heading of each unit. One that several chapters have goes by its chapter too."""
    # A line of the text that stands in for a heading is not one.
    entries = [
        (entry.locator, entry.level, title[:200])
        for entry in outline
        if not entry.synthesised and (title := " ".join(entry.title.split()))
    ]
    often = Counter(title for _, _, title in entries)
    names: dict[int, str] = {}
    above: list[tuple[int, str]] = []
    for locator, level, title in entries:
        while above and above[-1][0] >= level:
            above.pop()
        chapter = above[-1][1] if above and often[title] > 1 else ""
        names.setdefault(locator, f"{chapter} · {title}"[-200:] if chapter else title)
        above.append((level, title))
    return names


def _parts(text: str) -> list[str]:
    """A long unit at its paragraphs, or where that is not enough, at any place."""
    parts = [""]
    for block in re.split(r"(?<=\n)(?=\s*\S)", text):
        if parts[-1] and len(parts[-1]) + len(block) > _MAX_PIECE_CHARS:
            parts.append("")
        parts[-1] += block
    return [
        part[start : start + _MAX_PIECE_CHARS].strip()
        for part in parts
        for start in range(0, max(1, len(part)), _MAX_PIECE_CHARS)
    ]


def _spoken(cues: Any, times: dict[int, str]) -> list[dict[str, Any]]:
    """What was said, in passages that carry the time they begin at."""
    rows: list[dict[str, Any]] = []
    for number, text in cues:
        text = text.strip()
        if not text:
            continue
        if rows and len(rows[-1]["text"]) + len(text) <= PIECE_CHARS:
            rows[-1]["text"] += "\n" + text
            continue
        place = {"unit": number, **({"section": times[number]} if times.get(number) else {})}
        rows.append(
            {
                "kind": "segment",
                "text": text,
                "locator": place,
                "extraction": "text",
                "assets": [],
            }
        )
    return rows


def _envelope(manifest: Any, rows: tuple[dict[str, Any], ...]) -> dict[str, Any]:
    document = {
        "sha256": _version(manifest),
        "bytes": manifest.byte_size,
        "unit_count": len(rows),
    }
    suffix = Path(manifest.filename).suffix.lstrip(".").lower()
    return {"ok": True, "document": document, "format": suffix or manifest.unit}


def _passage(
    store: Any,
    manifest: Any,
    *,
    max_chars: int,
    start_unit: int = 1,
    cursor: str = "",
    document_sha256: str = "",
    **_page_budget: Any,
) -> dict[str, Any]:
    """*max_chars* is the only limit: these units cost nothing to open."""
    rows = _rows(store, manifest)
    result = _envelope(manifest, rows)
    if document_sha256 and document_sha256 != result["document"]["sha256"]:
        return {"ok": False, "error": {"code": "SOURCE_CHANGED"}}
    index, offset = (int(part) for part in cursor.split(":")) if cursor else (start_unit - 1, 0)
    units: list[dict[str, Any]] = []
    room = max_chars
    while index < len(rows) and room > 0:
        row = rows[index]
        end = min(len(row["text"]), offset + room)
        part = {**row, "text": row["text"][offset:end]}
        if offset or end < len(row["text"]):
            part.update(char_start=offset, char_end=end, total_chars=len(row["text"]))
        units.append(part)
        room -= end - offset
        if end < len(row["text"]):
            offset = end
            break
        index, offset = index + 1, 0
    more = index < len(rows)
    return {
        **result,
        "units": units,
        "truncated": more,
        "next_cursor": f"{index}:{offset}" if more else None,
        "next_start_unit": index + 1 if more else None,
        "warnings": [],
        "coverage": {"text_layer_complete": True, "unresolved": []},
    }


def _picture(
    store: Any,
    manifest: Any,
    *,
    asset_id: str,
    document_sha256: str,
    max_dimension: int = 1600,
) -> dict[str, Any]:
    from PIL import Image

    rows = _rows(store, manifest)
    result = _envelope(manifest, rows)
    asset = next(
        (item for row in rows for item in row["assets"] if item["id"] == asset_id), None
    )
    place = store.media_path(manifest.material_id, asset_id.partition("/")[2]) if asset else None
    if place is None or document_sha256 != result["document"]["sha256"]:
        return {"ok": False, "error": {"code": "ASSET_NOT_FOUND"}}
    with Image.open(place) as image:
        if image.width * image.height > _MAX_IMAGE_PIXELS:
            return {"ok": False, "error": {"code": "IMAGE_TOO_LARGE"}}
        image.thumbnail((max_dimension, max_dimension))
        target = io.BytesIO()
        image.convert("RGBA" if "A" in image.getbands() else "RGB").save(target, "PNG")
    return {**result, "asset": {**asset, "base64": base64.b64encode(target.getvalue()).decode()}}


__all__ = ["answer", "identify", "original"]
