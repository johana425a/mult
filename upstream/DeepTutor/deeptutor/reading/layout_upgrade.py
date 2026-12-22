"""Lay out again a file that an earlier version cut badly.

Word, Excel and picture files had one unit for every paragraph, row or picture,
headed by a machine label, and a saved web page showed its tags. Everything the
learner added has to follow the text: highlights, notes, bookmarks and the place
where they stopped are kept by unit number.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
import json
import logging
from pathlib import Path
import shutil
from typing import Any
import uuid

from deeptutor.reading.extract import extract_material, synthesise_outline
from deeptutor.reading.models import MaterialManifest, ReadingError
from deeptutor.reading.moved_units import PLACEMENT_NAME
from deeptutor.reading.office_layout import LEGACY_OFFICE_EXTRACTOR
from deeptutor.reading.store import (
    ANNOTATIONS_DIR,
    ANNOTATIONS_NAME,
    BOOKMARKS_DIR,
    MANIFEST_NAME,
    MEDIA_DIR,
    MEDIA_INDEX_NAME,
    OUTLINE_NAME,
    POSITION_NAME,
    POSITIONS_DIR,
    REVISIONS_DIR,
    UNIT_REFS_NAME,
    UNITS_DIR,
    ReadingStore,
    _atomic_write,
    _publish_material,
    _read_json,
)

logger = logging.getLogger(__name__)

_REPLACED = {UNITS_DIR, MEDIA_DIR, MEDIA_INDEX_NAME, OUTLINE_NAME, UNIT_REFS_NAME, MANIFEST_NAME}
_STATE = {ANNOTATIONS_DIR, POSITIONS_DIR, BOOKMARKS_DIR, ANNOTATIONS_NAME, POSITION_NAME}
_CONTEXT_CHARS = 32


def upgrade_layout(store: ReadingStore, material_id: str) -> bool:
    """Give the material its present layout. ``False`` leaves everything as it was."""
    if not _outdated(store.manifest(material_id)):
        return False
    try:
        with store.ingestion_lock(material_id):
            directory = store._dir(material_id)
            before = MaterialManifest.from_dict(_read_json(directory / MANIFEST_NAME) or {})
            source = _outdated(before) and _source(store.root, before)
            return bool(source) and _upgrade(store, material_id, before, source)
    except (OSError, ReadingError, ValueError):
        logger.warning("Could not lay out %s again", material_id, exc_info=True)
        return False


def _outdated(manifest: MaterialManifest) -> bool:
    if manifest.render_mode != "text":
        return False
    if Path(manifest.filename).suffix.lower() in {".html", ".htm"}:
        return manifest.extractor == "text"
    return manifest.extractor == LEGACY_OFFICE_EXTRACTOR


def _source(root: Path, manifest: MaterialManifest) -> Path | None:
    """The retained original, filed under its full hash; a manifest has the start of it."""
    suffix = Path(manifest.filename).suffix.lower()
    if not manifest.source_hash:
        return None
    return next(
        (
            path
            for path in sorted((root / ".document-sources").glob(f"{manifest.source_hash}*/*"))
            if path.is_file() and path.suffix.lower() == suffix
        ),
        None,
    )


def _upgrade(
    store: ReadingStore, material_id: str, before: MaterialManifest, source: Path
) -> bool:
    extraction = extract_material(source)
    if extraction.placement and len(extraction.placement) != before.unit_count:
        # The old rows cannot be followed, so neither can the learner's marks.
        return False
    directory = store._dir(material_id)
    old_units = [
        store._unit_file(directory, locator).read_text(encoding="utf-8")
        for locator in range(1, before.unit_count + 1)
    ]
    count = len(extraction.units)
    placement = extraction.placement or tuple(
        1 + index * count // len(old_units) for index in range(len(old_units))
    )
    move = _Move(tuple(extraction.units), placement, _starts(old_units, extraction.units, placement),
                 before.revision + 1)
    token = uuid.uuid4().hex[:8]
    stage = store.root / f".{directory.name}.{token}.staging"
    backup = store.root / f".{directory.name}.{token}.backup"
    try:
        shutil.copytree(directory, stage, ignore=lambda folder, names: (
            (_REPLACED | _STATE) & set(names) if Path(folder) == directory else set()
        ))
        archive = stage / REVISIONS_DIR / f"{before.revision:06d}"
        _archive(directory, archive)
        _write(archive / PLACEMENT_NAME, list(placement))
        (stage / UNITS_DIR).mkdir()
        for locator, unit in enumerate(extraction.units, start=1):
            store._unit_file(stage, locator).write_text(unit, encoding="utf-8")
        rows = []
        for item in extraction.media:
            (stage / MEDIA_DIR).mkdir(exist_ok=True)
            (stage / MEDIA_DIR / item.name).write_bytes(item.data)
            rows.append({"name": item.name, "locator": item.locator, "mime": item.mime_type,
                         "bytes": len(item.data)})
        if rows:
            _write(stage / MEDIA_INDEX_NAME, rows)
        outline = extraction.outline or synthesise_outline(extraction.units)
        _write(stage / OUTLINE_NAME, [entry.to_dict() for entry in outline])
        _write(stage / UNIT_REFS_NAME, [])
        _write(stage / MANIFEST_NAME, replace(
            before, unit=extraction.unit, unit_count=count, extractor=extraction.extractor,
            char_count=extraction.char_count, content_format=extraction.content_format,
            media_count=len(rows), notes=extraction.notes, revision=move.revision,
        ).to_dict())
        with store._state_lock(material_id):
            _carry_state(directory, stage, move)
            _publish_material(directory, stage, backup)
    finally:
        if stage.exists() and directory.exists():
            shutil.rmtree(stage, ignore_errors=True)
    return True


def _write(path: Path, value: Any) -> None:
    _atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2))


def _archive(directory: Path, revision: Path) -> None:
    revision.mkdir(parents=True, exist_ok=True)
    for name in (MANIFEST_NAME, OUTLINE_NAME, UNIT_REFS_NAME):
        if (directory / name).is_file():
            shutil.copy2(directory / name, revision / name)
    shutil.copytree(directory / UNITS_DIR, revision / UNITS_DIR, dirs_exist_ok=True)


# -- what the learner added -------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Move:
    units: tuple[str, ...]
    # For every old unit: the unit that holds it now, and where it starts there.
    placement: tuple[int, ...]
    starts: tuple[int, ...]
    revision: int

    def row(self, row: Mapping[str, Any]) -> dict[str, Any]:
        old = min(max(int(row.get("locator") or 1), 1), len(self.placement)) - 1
        moved = {**row, "locator": self.placement[old]}
        if "annotation_id" not in row:
            return moved
        moved["material_revision"] = self.revision
        selectors = [dict(item) for item in row.get("selectors") or [] if isinstance(item, dict)]
        if not selectors:
            return moved
        quote = next((str(item.get("exact") or "") for item in selectors), "") or str(
            row.get("quote") or ""
        )
        found = self._find(quote, old) if quote else None
        if found is None:
            moved["resolution"] = "unresolved"
            return moved
        moved["locator"], start = found
        text, end = self.units[moved["locator"] - 1], start + len(quote)
        for item in selectors:
            if item.get("type") == "TextPositionSelector":
                item.update(start=start, end=end)
            else:
                item.update(prefix=text[max(0, start - _CONTEXT_CHARS) : start],
                            suffix=text[end : end + _CONTEXT_CHARS])
        moved["selectors"] = selectors
        return moved

    def _find(self, quote: str, old: int) -> tuple[int, int] | None:
        """The quote in the text it was marked in, then anywhere else."""
        home = self.placement[old]
        places = [(home, self.starts[old]), (home, 0)]
        places += [(locator, 0) for locator in range(1, len(self.units) + 1) if locator != home]
        for locator, start in places:
            found = self.units[locator - 1].find(quote, start)
            if found >= 0:
                return locator, found
        return None


def _starts(
    old_units: Sequence[str], units: Sequence[str], placement: Sequence[int]
) -> tuple[int, ...]:
    reached: dict[int, int] = {}
    starts = []
    for old, locator in zip(old_units, placement, strict=True):
        # The first line of an old unit was its machine label.
        line = next((line for line in old.split("\n")[1:] if line.strip()), "")
        start = units[locator - 1].find(line, reached.get(locator, 0)) if line else -1
        starts.append(max(start, reached.get(locator, 0)))
        reached[locator] = starts[-1]
    return tuple(starts)


def _carry_state(directory: Path, stage: Path, move: _Move) -> None:
    files = [directory / ANNOTATIONS_NAME, directory / POSITION_NAME]
    for name in (ANNOTATIONS_DIR, POSITIONS_DIR, BOOKMARKS_DIR):
        if (directory / name).is_dir():
            files += sorted((directory / name).glob("*.json"))
    for path in files:
        value = _read_json(path) if path.is_file() else None
        if value is None:
            continue
        target = stage / path.relative_to(directory)
        target.parent.mkdir(exist_ok=True)
        if isinstance(value, dict):
            _write(target, move.row(value))
            continue
        rows = [move.row(row) for row in value if isinstance(row, dict)]
        if path.parent.name == BOOKMARKS_DIR:
            rows = _one_bookmark_per_unit(rows)
        _write(target, rows)


def _one_bookmark_per_unit(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The reader keeps one bookmark for a section; it carries the names of all."""
    kept: dict[int, dict[str, Any]] = {}
    for row in rows:
        first = kept.setdefault(row["locator"], row)
        label = str(row.get("label") or "")
        if first is not row and label and label not in str(first.get("label") or ""):
            first["label"] = " · ".join(filter(None, [first.get("label"), label]))[:200]
    return list(kept.values())


__all__ = ["upgrade_layout"]
