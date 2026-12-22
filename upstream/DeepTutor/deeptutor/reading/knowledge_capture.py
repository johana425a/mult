"""Turn reading annotations into durable Notebook and Mastery sources."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from deeptutor.learning.document_pieces import overview, text_pieces
from deeptutor.reading.catalog_store import ReadingCatalogStore
from deeptutor.reading.models import ReadingError
from deeptutor.reading.store import ReadingStore
from deeptutor.services.notebook.record_text import plain_summary

#: What the materials of one route may take together.
MAX_ROUTE_CHARS = 60_000
_WORDS = {
    "en": {
        "origin": "Organized from Immersive Reading.",
        "empty": "_No highlights or notes captured yet._",
        "place": "{unit} {locator}",
        "source": "_Source: {title}, locator {locator}_",
        "query": "Organize my Immersive Reading notes",
    },
    "zh": {
        "origin": "由沉浸式阅读的划线和笔记整理而成。",
        "empty": "_还没有划线或笔记。_",
        "place": "第 {locator} {unit}",
        "source": "_出处：{title}，{place}_",
        "query": "整理我的沉浸式阅读笔记",
    },
}
_ZH_UNITS = {"page": "页", "chapter": "章", "slide": "张幻灯片", "section": "节", "segment": "段"}


@dataclass(frozen=True, slots=True)
class OrganizedReadingNotes:
    workspace_id: str
    title: str
    markdown: str
    annotation_count: int
    material_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_id": self.workspace_id,
            "title": self.title,
            "markdown": self.markdown,
            "annotation_count": self.annotation_count,
            "material_ids": list(self.material_ids),
        }


def organize_workspace_notes(
    workspace_id: str,
    *,
    material_ids: Sequence[str] = (),
    catalog: ReadingCatalogStore | None = None,
    reading_store: ReadingStore | None = None,
    language: str = "en",
) -> OrganizedReadingNotes:
    catalog = catalog or ReadingCatalogStore()
    reading_store = reading_store or ReadingStore(catalog.root)
    workspace = catalog.get_workspace(workspace_id)
    if workspace is None:
        raise ReadingError(f"reading workspace {workspace_id!r} not found")
    allowed = {tab.material.material_id for tab in workspace.tabs}
    # In the order of the tabs: a set gave the materials another order each time.
    selected = list(
        dict.fromkeys(material_ids or [tab.material.material_id for tab in workspace.tabs])
    )
    if any(material_id not in allowed for material_id in selected):
        raise ReadingError("note source does not belong to this reading workspace")

    tabs_by_id = {tab.material.material_id: tab for tab in workspace.tabs}
    zh = language.lower().startswith("zh")
    words = _WORDS["zh" if zh else "en"]
    lines = [f"# {workspace.title}", "", words["origin"]]
    annotation_count = 0
    for material_id in selected:
        tab = tabs_by_id[material_id]
        lines.extend(("", f"## {tab.material.title}"))
        annotations = reading_store.annotations(material_id)
        if not annotations:
            lines.extend(("", words["empty"]))
            continue
        unit = reading_store.manifest(material_id).unit
        unit = _ZH_UNITS.get(unit, unit) if zh else unit.title()
        outline = reading_store.outline(material_id)
        headings = {entry.locator: entry.title for entry in outline}
        current_locator = None
        place = ""
        for annotation in annotations:
            annotation_count += 1
            if annotation.locator != current_locator:
                current_locator = annotation.locator
                place = words["place"].format(unit=unit, locator=current_locator)
                lines.extend(("", f"### {headings.get(current_locator) or place}"))
            if annotation.quote:
                lines.extend(("", f"> {annotation.quote.strip()}"))
            if annotation.note:
                lines.extend(("", annotation.note.strip()))
            source = words["source"].format(
                title=tab.material.title, locator=annotation.locator, place=place
            )
            # Without the blank line Markdown runs it into the quote or the note.
            lines.extend(("", source))
    return OrganizedReadingNotes(
        workspace_id=workspace_id,
        title=workspace.title,
        markdown="\n".join(lines).strip() + "\n",
        annotation_count=annotation_count,
        material_ids=tuple(selected),
    )


def send_workspace_to_notebook(
    workspace_id: str,
    notebook_ids: Sequence[str],
    *,
    material_ids: Sequence[str] = (),
    title: str = "",
    summary: str = "",
    catalog: ReadingCatalogStore | None = None,
    reading_store: ReadingStore | None = None,
    notebook_manager=None,
    language: str = "en",
) -> dict[str, Any]:
    notes = organize_workspace_notes(
        workspace_id,
        material_ids=material_ids,
        catalog=catalog,
        reading_store=reading_store,
        language=language,
    )
    if not notebook_ids:
        raise ReadingError("choose at least one notebook")
    if notebook_manager is None:
        from deeptutor.services.notebook import notebook_manager
    result = notebook_manager.add_record(
        notebook_ids=list(notebook_ids),
        record_type="reading",
        title=(title or notes.title).strip(),
        summary=summary.strip() or plain_summary(notes.markdown.partition("\n### ")[2]),
        user_query=_WORDS["zh" if language.lower().startswith("zh") else "en"]["query"],
        output=notes.markdown,
        metadata={
            "reading_workspace_id": workspace_id,
            "reading_material_ids": list(notes.material_ids),
            "annotation_count": notes.annotation_count,
        },
    )
    if not result.get("added_to_notebooks"):
        raise ReadingError("none of the selected notebooks exists")
    return {**result, "notes": notes.to_dict()}


def mastery_source_records(
    workspace_id: str,
    *,
    material_ids: Sequence[str] = (),
    catalog: ReadingCatalogStore | None = None,
    reading_store: ReadingStore | None = None,
    max_chars_per_material: int = 12_000,
) -> list[dict[str, str]]:
    """Build bounded, source-labelled inputs for Mastery Path generation."""
    catalog = catalog or ReadingCatalogStore()
    reading_store = reading_store or ReadingStore(catalog.root)
    workspace = catalog.get_workspace(workspace_id)
    if workspace is None:
        raise ReadingError(f"reading workspace {workspace_id!r} not found")
    allowed = {tab.material.material_id for tab in workspace.tabs}
    selected = (
        list(dict.fromkeys(material_ids))
        if material_ids
        else [tab.material.material_id for tab in workspace.tabs]
    )
    if any(material_id not in allowed for material_id in selected):
        raise ReadingError("Mastery source does not belong to this reading workspace")

    tabs = {tab.material.material_id: tab for tab in workspace.tabs}
    records: list[dict[str, str]] = []
    selected = selected[:20]
    limit = max(500, min(max_chars_per_material, MAX_ROUTE_CHARS // max(1, len(selected))))
    for material_id in selected:
        unit = reading_store.manifest(material_id).unit
        # The beginning in full and the headings of all the rest. A route used to
        # be planned from the first 500 characters: the title page of a book.
        pieces = [
            {**piece, "locator": f"[{unit} {locator}] "}
            for locator, text in reading_store.iter_units(material_id)
            for piece in text_pieces(text)
        ]
        overhead = max((len(piece["locator"]) for piece in pieces), default=0) + 2
        chunks = [
            piece["locator"] + piece["text"].strip()
            for piece in overview(pieces, limit=limit, overhead=overhead)
        ]
        records.append(
            {
                "id": material_id,
                "type": "reading",
                "title": tabs[material_id].material.title,
                "output": "\n\n".join(chunks),
            }
        )
    return records


__all__ = [
    "OrganizedReadingNotes",
    "mastery_source_records",
    "organize_workspace_notes",
    "send_workspace_to_notebook",
]
