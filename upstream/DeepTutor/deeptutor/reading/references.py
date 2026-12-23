"""Stable, revision-bound reading-unit references for ordinary chat turns.

The browser sends only material_id, content revision, and numeric locators.
Text, titles and source labels are always re-resolved from the current user's
ReadingStore at turn start. This keeps a persisted chat reference small,
prevents a client from smuggling arbitrary text through a trusted source field,
and makes deleted materials or unknown revisions fail closed.

What was chosen of one document is one source with the places in its text, like
an attached file. It used to be a source for every page, and a quiz then named
"Scan — Page 7" as if that were a document (ADR 0089).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import re
from typing import Any

from deeptutor.learning.corpus_index import place_of
from deeptutor.learning.document_pieces import PIECE_CHARS
from deeptutor.learning.lesson_brief import places_label
from deeptutor.learning.topic_materials import STILL_BEING_READ
from deeptutor.reading.chosen_pages import ChosenPages, is_read_by_page
from deeptutor.reading.models import MaterialManifest
from deeptutor.reading.page_words import without_pictures
from deeptutor.reading.service import unit_timestamps
from deeptutor.reading.store import MAX_READ_CHARS, REVISIONS_DIR, ReadingStore

logger = logging.getLogger(__name__)

MAX_READING_REFERENCE_MATERIALS = 8
#: Two long chapters. More of a book is a material for a course.
MAX_READING_REFERENCE_UNITS = 100
#: More headings than this are named by the first and the last of them.
_LISTED_NAMES = 4
# Same shape the store accepts: content hashes and catalog-minted rm_ ids.
_MATERIAL_ID_RE = re.compile(r"^(?:[0-9a-f]{8,64}|rm_[0-9a-f]{12})$")


@dataclass(frozen=True, slots=True)
class ResolvedReadingSource:
    """What a message names of one stored document."""

    source_id: str
    name: str
    #: The chosen places, as the learner reads them: "第 3–5 页".
    place: str
    #: Each place below a line that names it.
    full_text: str
    #: Which of them have no text, and why.
    note: str = ""


def normalize_reading_references(value: Any) -> list[dict[str, Any]]:
    """Return a bounded, deduplicated wire representation.

    Malformed rows are ignored rather than partially trusted. Repeated rows for
    the same material are merged in first-seen order.
    """

    if not isinstance(value, list):
        return []

    by_reference: dict[tuple[str, int], list[int]] = {}
    material_ids: set[str] = set()
    total = 0
    for raw in value:
        if not isinstance(raw, dict):
            continue
        material_id = str(raw.get("material_id") or "").strip().lower()
        if not _MATERIAL_ID_RE.fullmatch(material_id):
            continue
        revision = _positive_integer(raw.get("revision"))
        if revision is None:
            continue
        locators = raw.get("locators")
        if not isinstance(locators, list):
            continue
        key = (material_id, revision)
        target = by_reference.get(key)
        if target is None and (
            material_id not in material_ids and len(material_ids) >= MAX_READING_REFERENCE_MATERIALS
        ):
            continue
        for candidate in locators:
            locator = _positive_integer(candidate)
            if locator is None or (target is not None and locator in target):
                continue
            if total >= MAX_READING_REFERENCE_UNITS:
                break
            if target is None:
                target = []
                by_reference[key] = target
                material_ids.add(material_id)
            target.append(locator)
            total += 1

    return [
        {"material_id": material_id, "revision": revision, "locators": locators}
        for (material_id, revision), locators in by_reference.items()
        if locators
    ]


def resolve_reading_sources(
    value: Any,
    *,
    store: ReadingStore | None = None,
    language: str = "en",
) -> list[ResolvedReadingSource]:
    """Resolve canonical references against the active user's reading store.

    Only what the library has by now: see :func:`pages_to_read` for the rest.
    """
    chinese = str(language or "").lower().startswith("zh")
    resolved = (_resolved(chosen, chinese) for chosen in _opened(value, store))
    return [source for source in resolved if source is not None]


def pages_to_read(value: Any, *, store: ReadingStore | None = None) -> list[ChosenPages]:
    """The chosen pages of every PDF of which some have no text yet."""
    return [
        chosen.pages for chosen in _opened(value, store) if chosen.pages and chosen.pages.missing()
    ]


@dataclass(frozen=True)
class _Chosen:
    """A reference and what it names, in the version that it names."""

    reference: dict[str, Any]
    manifest: MaterialManifest
    current: bool
    folder: Path
    #: What stands above a unit: its heading, or the time at which it is said.
    names: dict[int, str]
    #: Set for a PDF whose pages are read when somebody wants them.
    pages: ChosenPages | None

    def text(self, locator: int) -> str | None:
        """None when it has not been read."""
        if self.pages:
            return self.pages.text(locator)
        file = ReadingStore._unit_file(self.folder, locator)
        return without_pictures(file.read_text(encoding="utf-8")) if file.is_file() else ""

    def locator(self, number: int) -> dict[str, Any]:
        """As :mod:`~deeptutor.learning.corpus_index` and the document reader write it."""
        if self.manifest.unit in {"page", "slide"}:
            return {self.manifest.unit: number}
        name = self.names.get(number)
        return {"unit": number, **({"section": name} if name else {})}


def _opened(value: Any, store: ReadingStore | None) -> list[_Chosen]:
    """What the references name, without what is gone or not this learner's."""
    from deeptutor.multi_user.learning_access import learning_material_allowed

    active_store = store or ReadingStore()
    found = []
    for reference in normalize_reading_references(value):
        material_id, revision = reference["material_id"], reference["revision"]
        # A saved turn or historical source may outlive a learner's assignment.
        # Check the current grant before even opening a stored revision.
        if not learning_material_allowed(material_id):
            continue
        try:
            manifest = active_store.manifest(material_id)
            folder = active_store._dir(material_id)
            current = manifest.revision == revision
            if not current:
                earlier = active_store.revisions(material_id)
                manifest = next(row for row in earlier if row.revision == revision)
                folder = folder / REVISIONS_DIR / f"{revision:06d}"
            by_page = current and is_read_by_page(manifest)
            found.append(
                _Chosen(
                    reference,
                    manifest,
                    current,
                    folder,
                    _names(active_store, manifest) if current else {},
                    ChosenPages(active_store, manifest, reference["locators"]) if by_page else None,
                )
            )
        except Exception:
            # Missing, deleted, corrupt, or unknown revisions are not sources.
            logger.debug("A chosen document could not be opened", exc_info=True)
    return found


def _names(store: ReadingStore, manifest: MaterialManifest) -> dict[int, str]:
    if manifest.unit in {"page", "slide"}:
        return {}
    if times := unit_timestamps(store, manifest):
        return times
    names: dict[int, str] = {}
    rows = [*store.outline(manifest.material_id), *store.unit_references(manifest.material_id)]
    for row in rows:
        title = " ".join(row.title.split())
        # A line of the text that stands in for a heading is not one.
        if title and not getattr(row, "synthesised", False):
            names.setdefault(row.locator, title[:200])
    return names


def _resolved(chosen: _Chosen, chinese: bool) -> ResolvedReadingSource | None:
    manifest, reference = chosen.manifest, chosen.reference
    locators = sorted(n for n in reference["locators"] if n <= manifest.unit_count)
    if not locators:
        return None
    parts, silent, unread = [], [], []
    before = 0
    for number in locators:
        text = chosen.text(number)
        if not text:
            (unread if text is None else silent).append(number)
            continue
        if len(text) > MAX_READ_CHARS:
            text = (
                text[:MAX_READ_CHARS].rstrip()
                + f"\n… [reading unit truncated at {MAX_READ_CHARS:,} characters]"
            )
        # What was said in a video comes in pieces of a few words.
        goes_on = manifest.unit == "segment" and number == before + 1
        if goes_on and parts and len(parts[-1]) < PIECE_CHARS:
            parts[-1] += f"\n{text}"
        else:
            parts.append(f"{_place_line(chosen.locator(number))}\n{text}")
        before = number

    def named(numbers: Iterable[int], in_chinese: bool = False) -> str:
        places = list(dict.fromkeys(place_of(chosen.locator(number)) for number in numbers))
        if len(places) > _LISTED_NAMES and places[0][0] == "section":
            return f"{places[0][1]} … {places[-1][1]}"
        return places_label(places, chinese=in_chinese)

    notes = []
    if unread and chosen.pages:
        failed = chosen.pages.progress().state == "failed"
        why = "not all of it could be read" if failed else STILL_BEING_READ
        notes.append(f"{why}; {named(unread)} without text so far")
    if silent:
        notes.append(f"no text layer and no recognized text on {named(silent)}")
    place = named(locators, chinese)
    if not chosen.current:
        place += "（较早的版本）" if chinese else " (an earlier version)"
    selection = f"{reference['material_id']}:{reference['revision']}:{locators}"
    return ResolvedReadingSource(
        source_id=f"rd-{hashlib.sha256(selection.encode()).hexdigest()[:16]}",
        name=(manifest.title or manifest.filename or reference["material_id"]).strip(),
        place=place,
        full_text="\n\n".join(parts),
        note="; ".join(notes),
    )


def _place_line(locator: dict[str, Any]) -> str:
    """The line that a passage is found by: see ``announced_place`` in the corpus index."""
    for kind in ("page", "slide"):
        if kind in locator:
            return f"--- {kind.capitalize()} {locator[kind]} ---"
    return f"[locator={json.dumps(locator, ensure_ascii=False)}; extraction=text]"


def _positive_integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    return None


__all__ = [
    "MAX_READING_REFERENCE_MATERIALS",
    "MAX_READING_REFERENCE_UNITS",
    "ResolvedReadingSource",
    "normalize_reading_references",
    "pages_to_read",
    "resolve_reading_sources",
]
