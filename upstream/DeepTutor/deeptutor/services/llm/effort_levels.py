"""The order of the thinking strengths, for every provider that has such levels."""

from __future__ import annotations

from collections.abc import Sequence

LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
#: What a request may need for thinking on top of its answer. Providers count
#: both against one output limit, and an answer that never began is an error.
_ROOM = {"low": 8_000, "medium": 16_000, "high": 32_000, "xhigh": 96_000, "max": 96_000}


def nearest_effort(levels: Sequence[str], effort: str) -> str:
    """The level of *levels* nearest to *effort*, the lower one when two are."""
    wanted = effort.strip().lower()
    if not levels or wanted in levels or wanted not in LEVELS:
        return effort
    place = LEVELS.index(wanted)
    return min(levels, key=lambda level: (abs(LEVELS.index(level) - place), LEVELS.index(level)))


def thinking_room(effort: str | None) -> int:
    """How many output tokens to add to a limit that was meant for the answer."""
    return _ROOM.get((effort or "").strip().lower(), 0)


__all__ = ["LEVELS", "nearest_effort", "thinking_room"]
