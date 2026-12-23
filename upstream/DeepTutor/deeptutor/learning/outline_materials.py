"""What the outline of a goal is designed from: everything its materials say.

The tutor used to design it from the names of the files and from whatever it
opened. A textbook opened page by page fills the conversation before its second
chapter, and the rest of it was missing from the course without a word. Now the
model reads the materials to their last page, behind the first questions to the
learner, and the tutor gets the notes on all of them before an outline is stored
(ADR 0098, :mod:`~deeptutor.learning.material_notes`).

An outline names the pages that each knowledge point is taught from, and its
lesson opens there.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
import time

from deeptutor.learning.document_pieces import headings_in
from deeptutor.learning.material_notes import (
    Notes,
    PageIndex,
    Reading,
    letter_of,
    read_materials,
)
from deeptutor.learning.models import SourcePlace
from deeptutor.learning.topic_materials import TopicMaterial, materials_of

#: How long the tutor waits for the notes. What is not there by then is left out,
#: and the learner hears of it.
WAIT_SECONDS = 240.0
#: The part of that time in which a scan may still be recognized. The rest is for
#: the notes on the pages that are there by then.
_RECOGNIZING_SHARE = 0.6
_LOOK_AGAIN_SECONDS = 3.0
#: For the first questions to the learner: what the materials are about, by their headings.
_CONTENTS_CHARS = 3_000

#: Pages read and pages in all, and whether they are still being recognized.
#: ``None`` for both numbers when it is over.
Tell = Callable[[int | None, int | None, bool], Awaitable[None]]

_RULES = """\
[Notes on all of the learner's materials]
These notes cover the materials of this goal from the first page to the last. Design the outline \
from all of them, not from the first chapters and not from memory.
- The letter is the material and the numbers are its pages: A12-14 is pages 12 to 14 of material \
A. Give every knowledge point the pages it is taught from, as "pages": ["A12-14", "B3"]. Its \
lesson opens there.
- Everything in the materials that serves the goal belongs in a knowledge point. When you leave a \
chapter out, because it does not serve the goal or the learner has no time for it, tell the \
learner which one and why.
- These are notes and not the text. Open the text with read_source before you quote it.
- Names like A12-14 are for the tools. To the learner, say the title and the page."""


@dataclass(frozen=True)
class Handout:
    """The notes as the tutor gets them."""

    text: str
    #: The materials in the order of their letters, with what the learner calls each.
    names: dict[str, str]


async def begin(path_id: str, *, language: str) -> str:
    """Have the materials of a new goal read while the learner answers the first questions.

    Returns what they are about by their headings, so that these questions fit.
    """
    materials = _readable(await asyncio.to_thread(materials_of, path_id, wait=0.0))
    await _read(materials, language)
    return await asyncio.to_thread(_contents, materials)


async def hand_out(
    path_id: str,
    *,
    language: str,
    goal: str = "",
    tell: Tell | None = None,
    seconds: float = WAIT_SECONDS,
) -> Handout | None:
    """The notes on every page, or None for a goal without a material that has a text."""
    ends = time.monotonic() + seconds
    while True:
        rows = (await asyncio.to_thread(materials_of, path_id, wait=0.0)).materials
        materials = [row for row in rows if row.readable]
        # Full parts of a scan are read while its next pages are recognized.
        reading = await _read(materials, language)
        growing = [row for row in rows if row.growing]
        left = ends - time.monotonic()
        if not growing or left < seconds * (1 - _RECOGNIZING_SHARE):
            break
        if tell:
            pages = [row.pages for row in growing]
            await tell(sum(read for read, _ in pages), sum(count for _, count in pages), True)
        await asyncio.sleep(_LOOK_AGAIN_SECONDS)

    async def told(read: int | None, count: int | None) -> None:
        if tell:
            await tell(read, count, False)

    await reading.wait(left, told)
    if growing and tell:
        await tell(None, None, True)
    if not materials:
        return None
    text = await asyncio.to_thread(_rendered, rows, reading.notes(), goal)
    return Handout(text, {row.sid: row.name for row in materials})


async def not_seen(path_id: str, given: Mapping[str, str]) -> bool:
    """Whether the goal has a material with a text that is not among the *given* ones."""
    rows = await asyncio.to_thread(materials_of, path_id, wait=0.0)
    return any(row.sid not in given for row in _readable(rows))


class NamedPages:
    """Turns the pages that an outline names into places the learner can open."""

    def __init__(
        self, materials: Iterable[TopicMaterial], given: Sequence[str], *, language: str
    ) -> None:
        self._rows = {row.sid: row for row in materials if row.readable}
        self._chinese = _is_chinese(language)
        # A file that is gone since then keeps its letter: the others keep theirs.
        self._index = PageIndex(
            {sid: self._rows[sid].full_text if sid in self._rows else "" for sid in given}
        )

    @classmethod
    async def of(cls, path_id: str, given: Sequence[str], *, language: str) -> NamedPages:
        rows = (await asyncio.to_thread(materials_of, path_id, wait=0.0)).materials
        return await asyncio.to_thread(cls, rows, given, language=language)

    def places(self, said: object) -> list[SourcePlace]:
        """The places of ``["A12-14", "B3"]``; what names no page is left out."""
        rows = said if isinstance(said, list | tuple) else [said or ""]
        return [
            SourcePlace(
                source_id=self._rows[pages.material].source,
                material=pages.material,
                name=self._rows[pages.material].name,
                label=pages.label(chinese=self._chinese),
                first=list(pages.stretches[0].place),
                last=list(pages.stretches[-1].place),
            )
            for pages in self._index.find(map(str, rows))
        ]


def _is_chinese(language: str) -> bool:
    return str(language or "").lower().startswith("zh")


def _readable(materials) -> list[TopicMaterial]:
    return [row for row in materials.materials if row.readable]


async def _read(materials: Sequence[TopicMaterial], language: str) -> Reading:
    return await read_materials(
        {row.sid: row.full_text for row in materials},
        {row.sid: row.name for row in materials},
        language=language,
        growing={row.sid for row in materials if row.growing},
    )


def _contents(materials: Sequence[TopicMaterial]) -> str:
    """The headings of the materials, evenly from their beginning to their end."""
    rows = []
    for row in materials:
        room = _CONTENTS_CHARS // len(materials) - len(row.name)
        headings = headings_in(row.full_text)
        while len(headings) > 1 and sum(len(heading) + 3 for heading in headings) > room:
            headings = headings[::2]
        rows.append(f"- {row.name}{_length(row)}: {' / '.join(headings)[: max(0, room)]}")
    return "\n".join(rows)


def _length(row: TopicMaterial) -> str:
    return f" ({row.pages[1]} pages)" if row.pages[1] else ""


def _rendered(rows: Sequence[TopicMaterial], notes: Notes, goal: str) -> str:
    lines = notes.lines(about=goal)
    readable = [row for row in rows if row.readable]
    parts = [_RULES]
    for at, row in enumerate(readable):
        letter = letter_of(at)
        said = [f"## {letter} = {row.name}{_length(row)}"]
        said.append(
            f"read_source id: {row.sid}"
            + ("" if row.pages[1] else ". Its numbers are passages and not pages.")
        )
        said.extend(lines.get(row.sid, ()))
        if unread := notes.unread(row.sid):
            said.append(
                f"(There are only the headings of {unread}. Open what the goal needs of it with "
                "read_source before you design from it.)"
            )
        parts.append("\n".join(said))
    others = [f"- {row.name}: {row.note or 'cannot be read'}" for row in rows if not row.readable]
    if others:
        parts.append("## Not in these notes\n" + "\n".join(others))
    growing = [f"- {row.name}: {row.note}" for row in rows if row.growing]
    if growing:
        parts.append(
            "## Still on its way\n" + "\n".join(growing) + "\nAn outline made now covers only the "
            "pages above. Say so, and let the learner choose: begin with this part and have the "
            "outline extended later, or wait until the page of the goal shows that all pages have "
            "been read."
        )
    return "\n\n".join(parts)


__all__ = ["Handout", "NamedPages", "Tell", "WAIT_SECONDS", "begin", "hand_out", "not_seen"]
