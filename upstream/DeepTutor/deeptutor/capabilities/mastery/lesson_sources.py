"""What a lesson is taught from, and the note on its card that names it.

Before the tutor's first word the program looks up the current objective in the
materials of the course, then in the text files of the workspace. What the
tutor reads later in the turn is remembered as well. The note on the card is
written from these two and from nothing else (ADR 0006, ADR 0060): it never
names a passage the tutor did not have, and no file is opened to write it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from deeptutor.core.context import UnifiedContext
from deeptutor.learning.corpus_index import (
    CorpusManifest,
    build_corpus_manifest,
    build_materials_manifest,
    material_gap,
    material_path,
    units_of,
    unread_first,
)
from deeptutor.learning.lesson_brief import (
    LessonBrief,
    brief_of_everything,
    build_lesson_brief,
    expand_lesson_brief,
    place_label,
    render_lesson_brief,
    tokens_of,
)
from deeptutor.learning.topic_materials import material_names

_STATE_KEY = "lesson_passages"
#: Of one turn. A tutor that reads more than this has read a whole book.
_MAX_KEPT_CHARS = 400_000
_MAX_UNREAD_NAMES = 12
_MAX_NAMED = 8
#: A passage counts as used when it shares this much of its wording.
_MIN_SHARED = 5
_MIN_SHARE = 0.15


@dataclass(frozen=True)
class Passage:
    source: str
    place: tuple[str, ...]
    text: str


def _look_up(
    materials: Mapping[str, str],
    names: Mapping[str, str],
    workspace_root: str,
    objective: Mapping[str, str],
) -> tuple[LessonBrief, CorpusManifest | None]:
    """The chosen materials first; the rest of the workspace when they are silent.

    Short materials that are silent are handed over whole: the tutor reads them.
    """

    def look_in(manifest: CorpusManifest) -> LessonBrief:
        brief = build_lesson_brief(
            manifest,
            objective_id=objective["id"],
            objective_name=objective["name"],
            context=objective["module"],
        )
        return expand_lesson_brief(manifest, brief) if brief.coverage == "partial" else brief

    chosen = build_materials_manifest(materials, names)
    brief = look_in(chosen)
    workspace = build_corpus_manifest(workspace_root) if workspace_root else None
    if brief.coverage == "none" and workspace:
        brief = look_in(workspace)
    if brief.coverage == "none" and not any(map(material_gap, materials.values())):
        whole = brief_of_everything(
            chosen, objective_id=objective["id"], objective_name=objective["name"]
        )
        brief = whole or brief
    return brief, workspace


async def prepare_brief(
    context: UnifiedContext, *, objective_id: str, objective_name: str, module_name: str = ""
) -> tuple[LessonBrief, str]:
    """Look the objective up and remember what the tutor is about to be given."""
    materials = context.metadata.get("mastery_topic_source_index") or {}
    names = material_names(context.source_manifest)
    root = str(getattr(getattr(context.runtime, "workspace", None), "root", "") or "")
    objective = {"id": objective_id, "name": objective_name, "module": module_name}
    # Reading and ranking a library takes long enough to stop other turns.
    brief, workspace = await asyncio.to_thread(_look_up, materials, names, root, objective)
    chosen = {material_path(text) for text in materials.values()}
    gaps = [
        f"{material_path(text)} ({gap})" for text in materials.values() if (gap := material_gap(text))
    ]
    unread = [path for path in workspace.unread if path not in chosen] if workspace else []
    named = unread_first(
        unread, [*tokens_of(objective_name), *tokens_of(module_name)], limit=_MAX_UNREAD_NAMES
    )
    _remember(
        context, [Passage(row.path, row.place or _heading(row), row.text) for row in brief.excerpts]
    )
    return brief, render_lesson_brief(
        brief,
        chosen_gaps=gaps[:_MAX_UNREAD_NAMES],
        unread_documents=named,
        more_unread=len(unread) - len(named),
        searchable=bool(context.knowledge_bases),
        complete=workspace is None or workspace.complete,
    )


def _heading(row: Any) -> tuple[str, ...]:
    return ("section", row.chapter) if row.chapter else ()


def _remember(context: UnifiedContext, passages: Iterable[Passage]) -> None:
    kept = context.extension("mastery").setdefault(_STATE_KEY, [])
    room = _MAX_KEPT_CHARS - sum(len(passage.text) for passage in kept)
    for passage in passages:
        room -= len(passage.text)
        if room < 0:
            return
        if passage.source and passage.text.strip() and passage not in kept:
            kept.append(passage)


def remember_reading(context: UnifiedContext, dispatch: Any) -> None:
    """Remember what the tutor just read, so that the card can name it."""
    details = getattr(dispatch, "tool_metadata_by_id", None) or {}
    cited = getattr(dispatch, "sources_by_id", None) or {}
    for message in getattr(dispatch, "tool_messages", None) or []:
        call = message.get("tool_call_id")
        text = str(message.get("content") or "")
        _remember(
            context,
            _read_by(context, message.get("name"), text, details.get(call) or {}, cited.get(call)),
        )


def _read_by(
    context: UnifiedContext,
    tool: Any,
    text: str,
    details: Mapping[str, Any],
    cited: Iterable[Mapping[str, Any]] | None,
) -> list[Passage]:
    if tool == "read_source" and details.get("source_id"):
        source_id = str(details["source_id"])
        index = context.metadata.get("mastery_topic_source_index") or {}
        name = (
            material_path(str(index.get(source_id) or ""))
            or material_names(context.source_manifest).get(source_id)
            or source_id
        )
        return [Passage(name, place, "\n".join(lines)) for place, lines in units_of(text)]
    document = details.get("workspace_document")
    if isinstance(document, Mapping):
        from deeptutor.learning.corpus_index import place_of

        return [
            Passage(
                str(document.get("path") or ""),
                place_of(unit.get("locator") or {}),
                str(unit.get("text") or ""),
            )
            for unit in document.get("units") or []
            if isinstance(unit, Mapping)
        ]
    note = details.get("workspace_read")
    if isinstance(note, Mapping):
        return [Passage(str(note.get("path") or ""), (), text)]
    if tool == "rag":
        return [
            Passage(
                str(row.get("title") or row.get("source") or row.get("kb_name") or ""),
                ("page", str(row["page"])) if row.get("page") else (),
                str(row.get("content") or ""),
            )
            for row in cited or []
        ]
    return []


def source_note(context: UnifiedContext, lesson: str) -> str:
    """The note under *lesson*: the passages it was taught from, or that there are none."""
    words = set(tokens_of(lesson))
    if not words:
        return ""
    chinese = str(context.language or "").lower().startswith("zh")
    shared: dict[tuple[str, str], int] = {}
    for passage in context.extension("mastery").get(_STATE_KEY) or []:
        own = set(tokens_of(passage.text))
        common = len(words & own)
        if common < _MIN_SHARED or common < _MIN_SHARE * min(len(words), len(own)):
            continue
        key = (passage.source, place_label(passage.place, chinese=chinese))
        shared[key] = max(shared.get(key, 0), common)
    if not shared:
        return (
            "没有找到与这段讲解相符的教材原文，以上内容来自模型的通用知识，请自行核对。"
            if chinese
            else "No passage of your materials matches this lesson. It comes from the model's "
            "general knowledge, so please check it."
        )
    ranked = sorted(shared, key=lambda key: -shared[key])[:_MAX_NAMED]
    lines = [" · ".join(filter(None, key)) for key in ranked]
    closing = (
        "（老师本轮读到、并且与讲解用词相符的段落。没有列出的内容属于模型补充，请自行核对。）"
        if chinese
        else "(Passages the tutor had this turn whose wording matches the lesson. "
        "Anything not listed was added by the model, so please check it.)"
    )
    return "\n".join([*(f"- {line}" for line in lines), closing])


__all__ = ["Passage", "prepare_brief", "remember_reading", "source_note"]
