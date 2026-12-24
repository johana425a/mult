"""Shared text-window helpers for source-grounded reading extensions."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from deeptutor.reading.extensions import ReadingContext

MAX_GROUNDING_CONTEXT_CHARS = 6_000

_PLAIN_EXPONENTS = str.maketrans(
    "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁽⁾ⁿⁱˣʸ−–₀₁₂₃₄₅₆₇₈₉", "0123456789+-()nixy--0123456789"
)


#: A web page is kept as Markdown, and nobody quotes the addresses of its links.
LINK_TARGET = re.compile(r"\]\((?:https?:|/api/)[^()\s]*\)")


def plain_exponents(text: str) -> str:
    """DeepSteam: "10⁻⁷" as a browser copies it and a model quotes it, "10-7".

    Every character stays in its place, so an offset is good for both forms.
    """
    return text.translate(_PLAIN_EXPONENTS)


def normalized_with_map(value: str) -> tuple[str, list[int]]:
    """Collapse whitespace while retaining an index for every output character."""
    value = plain_exponents(value)
    normalized: list[str] = []
    source_positions: list[int] = []
    for index, character in enumerate(value):
        if character.isspace():
            if normalized and normalized[-1] != " ":
                normalized.append(" ")
                source_positions.append(index)
            continue
        normalized.append(character)
        source_positions.append(index)
    if normalized and normalized[-1] == " ":
        normalized.pop()
        source_positions.pop()
    return "".join(normalized), source_positions


def _words_with_map(value: str) -> tuple[str, list[int]]:
    """Letters and digits alone, each with its place."""
    value = LINK_TARGET.sub(lambda target: " " * len(target[0]), plain_exponents(value))
    places = [index for index, character in enumerate(value) if character.isalnum()]
    return "".join(value[index] for index in places), places


def selection_range(text: str, selection: str) -> tuple[int, int] | None:
    if not selection:
        return None
    exact = text.find(selection)
    if exact >= 0:
        return exact, exact + len(selection)

    # At last as a web page shows it, without the signs of its Markdown.
    for reduced in (normalized_with_map, _words_with_map):
        reduced_text, positions = reduced(text)
        wanted, _ = reduced(selection)
        found = reduced_text.find(wanted) if wanted else -1
        if found >= 0:
            return positions[found], positions[found + len(wanted) - 1] + 1
    return None


_LINE_NUMBER = re.compile(r"^[ \t]*\d{1,4}[ \t]*$", re.MULTILINE)
_SPACING = re.compile(r"[\s\-\u00ad\u2010\u2011]+")


def evidence_key(value: str) -> str:
    """A comparison form for "is this quote from the text?".

    Review copies and legal texts number their lines in the margin, and the
    extractor puts each number on a line of its own ("fall short in\n3\n
    delivering"). A model quoting the passage leaves them out, and it rejoins
    a word the line broke with a hyphen ("DeepTu-\n4\ntor"). Neither is a
    difference in what the text says, so the key drops number-only lines,
    spacing and hyphens before comparing.
    """
    return _SPACING.sub("", _LINE_NUMBER.sub(" ", plain_exponents(value).casefold()))


def grounding_context(
    text: str,
    selection: str,
    *,
    max_chars: int = MAX_GROUNDING_CONTEXT_CHARS,
) -> str:
    """Return a bounded source window centered on the verified selection."""
    if max_chars <= 0:
        return ""
    bounds = selection_range(text, selection) if selection else None
    if bounds is None or len(text) <= max_chars:
        return text[:max_chars]
    start, end = bounds
    midpoint = (start + end) // 2
    window_start = max(0, midpoint - max_chars // 2)
    window_end = min(len(text), window_start + max_chars)
    window_start = max(0, window_end - max_chars)
    return text[window_start:window_end]


def grounded_prompt(
    context: ReadingContext, *, max_chars: int = MAX_GROUNDING_CONTEXT_CHARS
) -> str:
    """The user-turn payload every source-grounded reading extension sends.

    All four of them ask the same question of the same two fields — the
    selection, and a bounded window of the page around it — so they ask it
    in one place.
    """
    return json.dumps(
        {
            "selection": context.selection,
            "surrounding_context": grounding_context(
                context.visible_text,
                context.selection,
                max_chars=max_chars,
            ),
        },
        ensure_ascii=False,
    )


__all__ = [
    "MAX_GROUNDING_CONTEXT_CHARS",
    "evidence_key",
    "grounded_prompt",
    "grounding_context",
    "normalized_with_map",
    "plain_exponents",
    "selection_range",
]
