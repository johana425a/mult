"""What an outline conversation knows about the learner's materials.

The notes themselves come from :mod:`deeptutor.learning.outline_materials`. A
conversation remembers which materials it has had them on, because the letters in
``A12-14`` go by that list, and because no outline is stored before the tutor has
seen all of them (ADR 0099).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
import logging
from typing import Any

from deeptutor.capabilities.mastery.binding import materials_given, remember_materials
from deeptutor.core.tool_protocol import ToolResult
from deeptutor.learning.models import LearningModule, SourcePlace
from deeptutor.learning.outline_materials import GoalPages, Tell, begin, hand_out

logger = logging.getLogger(__name__)

#: How long the first answer waits for the headings. The reading goes on behind it.
_HEADINGS_SECONDS = 6.0
_IN_THE_MATERIALS = """\
[The learner's materials are being read]
The program is reading all of them now, to their last page, and takes notes. By their headings \
they are about:
{headings}
Ask the learner first what no material can tell you. When they have answered, or at once when \
there is nothing to ask, call mastery_materials for the notes, and design the outline from them. \
Do not open the materials one after another to get an overview."""
_NOT_STORED = """\
Nothing has been stored yet: that outline was designed without the notes on these materials. \
They are below. Design it again from all of them and call mastery_build once more. When the \
notes raise something that only the learner can decide, ask that first.

"""
_NOTHING_TO_READ = (
    "None of the materials of this goal has a text that can be read here. Design the outline from "
    "the learner's goal. Look up its topics with rag where a knowledge base is listed under "
    "[Topic Materials], or in the files of the open folder, and tell the learner what it rests on."
)
#: What the tutor is told when it ends the turn without storing the outline again.
OUTLINE_OWED = (
    "The outline has not been stored: mastery_build answered with the notes on the materials "
    "instead. Design it from these notes and call mastery_build now. If you still need something "
    "from the learner first, ask only that."
)


async def read_ahead(path_id: str, *, language: str) -> str:
    """Begin to read the materials of a goal without an outline, and say what comes next."""
    ahead = asyncio.create_task(begin(path_id, language=language))
    done, _ = await asyncio.wait({ahead}, timeout=_HEADINGS_SECONDS)
    if not done:
        ahead.add_done_callback(_noticed)
        return ""
    _noticed(ahead)
    headings = "" if ahead.exception() else ahead.result()
    return _IN_THE_MATERIALS.format(headings=headings) if headings else ""


def _noticed(ahead: asyncio.Task[str]) -> None:
    if not ahead.cancelled() and (error := ahead.exception()):
        logger.warning("The materials of the goal could not be read ahead", exc_info=error)


async def notes_for(kwargs: dict[str, Any], path_id: str, *, before: str = "") -> ToolResult:
    """The notes on all materials of the goal, as the answer of a tool."""
    handout = await hand_out(
        path_id, language=_language(kwargs), tell=_teller(kwargs.get("event_sink"))
    )
    if handout is None:
        return ToolResult(content=_NOTHING_TO_READ)
    _state(kwargs)["materials_given"] = {path_id: handout.names}
    await remember_materials(_session(kwargs), path_id, handout.names)
    # Who has the notes may say what the materials are about (ADR 0024).
    return ToolResult(content=before + handout.text, metadata={"evidence_tool": "read_source"})


class OutlineCall:
    """A call that stores an outline, beside the materials that it has to come from."""

    def __init__(self, kwargs: dict[str, Any], path_id: str, pages: GoalPages | None) -> None:
        self._kwargs = kwargs
        self._path_id = path_id
        self._pages = pages

    @classmethod
    async def of(cls, kwargs: dict[str, Any], path_id: str) -> OutlineCall:
        given = _state(kwargs).get("materials_given", {}).get(path_id)
        if given is None:
            given = await materials_given(_session(kwargs), path_id)
        try:
            pages = await asyncio.to_thread(
                GoalPages, path_id, given, language=_language(kwargs)
            )
        except Exception:
            # An outline without pages is worth more than none.
            logger.warning("The pages of an outline could not be found", exc_info=True)
            pages = None
        return cls(kwargs, path_id, pages)

    async def notes_first(self) -> ToolResult | None:
        """The notes in place of an outline that was designed without them.

        Once in a turn. A model that goes on without them gets its outline
        stored, because the learner is worse off with none.
        """
        state = self._kwargs.get("_mastery_loop_state")
        if not isinstance(state, dict) or "outline_owed" in state:
            return None
        if not self._pages or not self._pages.unseen:
            return None
        state["outline_owed"] = True
        try:
            return await notes_for(self._kwargs, self._path_id, before=_NOT_STORED)
        except Exception:
            logger.warning("The notes for an outline could not be made", exc_info=True)
            return None

    def places(self, said: object) -> list[SourcePlace]:
        """The places that pages such as ``["A12-14"]`` stand for."""
        return self._pages.places(said) if self._pages else []

    async def stored(self, modules: Iterable[LearningModule]) -> dict[str, Any]:
        """What the tutor has to know once the outline is there."""
        _state(self._kwargs)["outline_owed"] = False
        left_out = await asyncio.to_thread(self._pages.left_out, modules) if self._pages else []
        if not left_out:
            return {}
        return {
            "pages_without_a_knowledge_point": left_out,
            "about_these_pages": (
                "No knowledge point names them. Add what serves the goal, with mode='append' for "
                "new modules, and tell the learner which parts you leave out and why."
            ),
        }


def outline_owed(state: dict[str, Any]) -> bool:
    """Whether the tutor got the notes in place of its outline and has not stored one since."""
    return bool(state.get("outline_owed"))


def _state(kwargs: dict[str, Any]) -> dict[str, Any]:
    state = kwargs.get("_mastery_loop_state")
    return state if isinstance(state, dict) else {}


def _session(kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("_session_id") or "")


def _language(kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("_language") or "en")


def _teller(event_sink: Any) -> Tell | None:
    """The page shows how far the reading is, on the line under the conversation."""
    if event_sink is None:
        return None

    async def tell(read: int | None, count: int | None, recognizing: bool) -> None:
        await event_sink(
            "materials_reading",
            "Reading the materials",
            {
                "call_state": "complete" if read is None else "running",
                "units_read": read or 0,
                "unit_count": count or 0,
                "recognizing": recognizing,
            },
        )

    return tell


__all__ = ["OUTLINE_OWED", "OutlineCall", "notes_for", "outline_owed", "read_ahead"]
