"""What a report has read in the learner's own documents, place by place.

Every page that a report uses gets one number, whichever sub-topic read it, and
the reference list names the file and the page (ADR 0089).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Any

from deeptutor.agents._shared.turn_sources import Passage, TurnSources
from deeptutor.learning.corpus_index import place_of
from deeptutor.learning.lesson_brief import place_label
from deeptutor.tools.source_pages import units_read

#: The tools that show the text of the learner's documents. The model gets it as
#: it stands: a summary by another model call would lose the exact words.
READING_TOOLS = frozenset({"read_source", "workspace_read", "workspace_document_read"})


@dataclass(frozen=True)
class Reading:
    """The text of one place in one document."""

    #: What tells two files with the same name apart: the id or the path.
    document: str
    name: str
    #: As in :class:`~deeptutor.learning.corpus_index.Chunk`.
    place: tuple[str, ...]
    text: str

    def where(self, language: str) -> str:
        """``《讲义.pdf》第 12 页``"""
        chinese = language.startswith("zh")
        place = place_label(self.place, chinese=chinese)
        name = f"《{self.name}》" if chinese else f"“{self.name}”"
        return f"{name}{'' if chinese or not place else ', '}{place}"


def of_passages(passages: Iterable[Passage]) -> list[Reading]:
    """The passages that a sub-topic starts from, a page as one."""
    return _by_place(
        Reading(row.source.id, row.source.name, row.place, row.text) for row in passages
    )


def of_result(
    tool_name: str,
    content: str,
    metadata: Mapping[str, Any] | None,
    rows: Sequence[Mapping[str, Any]],
    sources: TurnSources,
) -> list[Reading]:
    """What one call of a reading tool has shown.

    Nothing for a document that is still being recognized: there is no text yet
    that a report could rest on. *rows* are the sources that the tool named.
    """
    metadata = metadata or {}
    if tool_name == "read_source":
        source = next((s for s in sources.all if s.id == metadata.get("source_id")), None)
        if source is None:
            return []
        shown = units_read(source.text, dict(metadata))
        return _by_place(Reading(source.id, source.name, *unit) for unit in shown)
    if file := metadata.get("workspace_read"):
        return _by_place([Reading(*_named(file["path"], sources), (), content)])
    from integration.workspace_documents import joined_units

    path = next((str(row["path"]) for row in rows if row.get("path")), "")
    if not path:
        return []
    named = _named(path, sources)
    units = (metadata.get("workspace_document") or {}).get("units") or []
    return _by_place(
        Reading(*named, place_of(unit.get("locator") or {}), str(unit.get("text") or ""))
        for unit in joined_units(units)
    )


#: A file attached to a conversation lies in the workspace, under its upload number.
_UPLOAD_RE = re.compile(r"\A(?:.*/)?chat/attachments/[^/]+/(?:[^/_]+_)?")


def _named(path: str, sources: TurnSources) -> tuple[str, str]:
    """What tells the file at *path* apart, and what the learner calls it.

    A file of this turn is the same document whichever tool opened it.
    """
    source = next((source for source in sources.all if source.file == path), None)
    return (source.id, source.name) if source else (path, _UPLOAD_RE.sub("", path) or path)


def _by_place(rows: Iterable[Reading]) -> list[Reading]:
    """One reading for each place, in the order in which they were read."""
    found: dict[tuple[str, tuple[str, ...]], Reading] = {}
    for row in rows:
        if not row.text.strip():
            continue
        key = (row.document, row.place)
        before = found.get(key)
        text = f"{before.text}\n{row.text}" if before else row.text
        found[key] = Reading(row.document, row.name, row.place, text)
    return list(found.values())


__all__ = ["READING_TOOLS", "Reading", "of_passages", "of_result"]
