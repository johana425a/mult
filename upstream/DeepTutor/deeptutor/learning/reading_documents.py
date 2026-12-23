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
from functools import lru_cache
import hashlib
import io
from pathlib import Path
from typing import Any

from deeptutor.learning.cut_documents import Row, about, passage, rows_of
from deeptutor.learning.document_pieces import PIECE_CHARS

_KEPT_DOCUMENTS = 4
_MAX_IMAGE_PIXELS = 40_000_000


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


def _rows(store: Any, manifest: Any) -> tuple[Row, ...]:
    return _rows_of(str(store.root), manifest.material_id, _version(manifest))


@lru_cache(maxsize=_KEPT_DOCUMENTS)
def _rows_of(root: str, material_id: str, _version: str) -> tuple[Row, ...]:
    from deeptutor.reading.service import unit_timestamps
    from deeptutor.reading.store import ReadingStore

    store = ReadingStore(root)
    manifest = store.manifest(material_id)
    if manifest.unit == "segment":
        return tuple(_spoken(store.iter_units(material_id), unit_timestamps(store, manifest)))
    pictures: dict[int, list[str]] = {}
    for item in store.media_items(material_id):
        pictures.setdefault(int(item.get("locator") or 0), []).append(str(item["name"]))
    return rows_of(
        store.iter_units(material_id),
        manifest.unit,
        outline=store.outline(material_id),
        pictures=pictures,
    )


def _spoken(cues: Any, times: dict[int, str]) -> list[Row]:
    """What was said, in passages that carry the time they begin at."""
    rows: list[Row] = []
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


def _known(manifest: Any, rows: tuple[Row, ...]) -> dict[str, Any]:
    suffix = Path(manifest.filename).suffix.lstrip(".").lower()
    return about(
        rows, version=_version(manifest), size=manifest.byte_size, form=suffix or manifest.unit
    )


def _passage(store: Any, manifest: Any, **request: Any) -> dict[str, Any]:
    rows = _rows(store, manifest)
    return passage(rows, _known(manifest, rows), **request)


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
    result = _known(manifest, rows)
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
