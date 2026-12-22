"""Where a unit of an earlier revision of a material is today.

A citation in an old answer, or an old question that is asked again, names a
unit by the number it had then.
"""

from __future__ import annotations

from deeptutor.reading.store import REVISIONS_DIR, ReadingStore, _read_json

# In the folder of a revision whose text was only laid out again: for every
# unit of it, the unit of the next revision that holds the text.
PLACEMENT_NAME = "placement.json"
_LINES_TRIED = 5
_MIN_LINE_CHARS = 12


def placed_locator(
    store: ReadingStore, material_id: str, revision: int, locator: int
) -> int | None:
    """The unit after layout changes only. ``None`` when the content changed too."""
    current = store.manifest(material_id).revision
    while revision < current:
        placement = _read_json(
            store._dir(material_id) / REVISIONS_DIR / f"{revision:06d}" / PLACEMENT_NAME
        )
        if not isinstance(placement, list) or not 1 <= locator <= len(placement):
            return None
        locator, revision = int(placement[locator - 1]), revision + 1
    return locator if revision == current else None


def current_locator(
    store: ReadingStore, material_id: str, revision: int, locator: int
) -> int | None:
    """The unit that has the text now, found by its longest lines if need be."""
    placed = placed_locator(store, material_id, revision, locator)
    if placed is not None:
        return placed
    manifest = store.manifest(material_id)
    if manifest.render_mode != "text":
        return None
    old = store.revision_unit_text(material_id, revision, locator)
    units = [
        store.unit_text(material_id, number) for number in range(1, manifest.unit_count + 1)
    ]
    lines = sorted({line.strip() for line in old.splitlines()}, key=len, reverse=True)
    for line in lines[:_LINES_TRIED]:
        homes = [number for number, text in enumerate(units, start=1) if line in text]
        if len(line) >= _MIN_LINE_CHARS and len(homes) == 1:
            return homes[0]
    return None


__all__ = ["PLACEMENT_NAME", "current_locator", "placed_locator"]
