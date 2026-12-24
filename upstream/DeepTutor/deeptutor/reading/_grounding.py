"""Shared text-window helpers for source-grounded reading extensions."""

from __future__ import annotations

from functools import lru_cache
import json
import logging
import re
from typing import TYPE_CHECKING
import unicodedata

if TYPE_CHECKING:
    from deeptutor.reading.extensions import ReadingContext
    from deeptutor.reading.models import MaterialManifest
    from deeptutor.reading.store import ReadingStore

MAX_GROUNDING_CONTEXT_CHARS = 6_000

_PLAIN_EXPONENTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁽⁾ⁿⁱˣʸ−–", "0123456789+-()nixy--")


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


@lru_cache(maxsize=1)
def _signs_for_copied() -> tuple[dict[str, tuple[str, ...]], frozenset[str]]:
    """The signs that a page can show for a copied character, and all signs together."""
    from scripts.workspace_document_reader import copied_signs

    signs = {
        character: tuple(sorted({plain_exponents(sign) for sign in shown}))
        for character, shown in copied_signs().items()
    }
    every = frozenset(
        sign
        for shown in signs.values()
        for sign in shown
        if len(sign) == 1 and not (sign.isascii() and sign.isalnum())
    )
    return signs, every


#: More steps than this are no passage of a page, but a row of the same sign.
_MOST_STEPS = 200_000


def _range_by_signs(text: str, selection: str) -> tuple[int, int] | None:
    """Where a passage stands whose signs the browser copied as other letters.

    The characters of many papers say something else than the page shows. A browser
    copies "10 mg/mL" where it shows "10 μg/mL", and nothing at all, or a control
    character, for the signs of older papers (ADR 0103).
    """
    signs, every = _signs_for_copied()
    # A word can be broken with a soft hyphen, which is copied as a plain one or not at all.
    page = [
        (plain_exponents(character), index)
        for index, character in enumerate(text.replace("\u00ad", "-"))
        if not character.isspace()
    ]
    letters = "".join(character for character, _ in page)
    # For each copied character: what the page can show, and how many signs can miss before it.
    wanted: list[tuple[tuple[str, ...], int]] = []
    missing = 0
    for character in unicodedata.normalize("NFKC", re.sub("(?:ffi|ﬃ){2,}", "", selection)):
        if character.isspace():
            continue
        if unicodedata.category(character) in {"Cc", "Cf", "Co", "Cn"} or character == "\ufffd":
            missing += 1
            continue
        character = plain_exponents(character)
        wanted.append(((character, *signs.get(character, ())), missing + 2))
        missing = 0
    if not wanted:
        return None
    (first, before), *others = wanted
    found: dict[str, tuple[int, int]] = {}
    steps = 0
    for match in re.finditer("(?=(" + "|".join(map(re.escape, first)) + "))", letters):
        places = {match.end(1)}
        for shown, most in others:
            reached = set()
            for place in places:
                for _ in range(most + 1):
                    reached.update(
                        place + len(sign) for sign in shown if letters.startswith(sign, place)
                    )
                    if letters[place : place + 1] not in every:
                        break
                    place += 1
            places = reached
            steps += 1 + len(places)
            if not places or steps > _MOST_STEPS:
                break
        if steps > _MOST_STEPS:
            return None
        if places:
            start, end = match.start(), min(places)
            # Signs that were marked in front of the first letter, and behind the last one.
            for _ in range(before - 2):
                start -= letters[max(0, start - 1) : start] in every
            for _ in range(missing):
                end += letters[end : end + 1] in every
            found.setdefault(letters[start:end], (page[start][1], page[end - 1][1] + 1))
            if len(wanted) >= 12:
                break
    # "mM" can be more than one thing on a page; a longer passage stands there once.
    return next(iter(found.values())) if len(found) == 1 else None


def shown_passage(text: str, selection: str) -> str:
    """The marked passage with the signs that the page shows, or as it was copied."""
    if _range_of_words(text, selection) is not None:
        return selection
    bounds = _range_by_signs(text, selection)
    return " ".join(text[bounds[0] : bounds[1]].split()) if bounds else selection


def shown_pdf_passage(
    store: ReadingStore, material: MaterialManifest, locator: int, selection: str
) -> str:
    """Check the quote against one authorized page without starting an extraction job."""
    from deeptutor.reading.models import MAX_TEXT_SELECTOR_CHARS
    from deeptutor.reading.pdf_on_demand import EXTRACTOR, page_text_layer

    if (
        material.extractor != EXTRACTOR
        or not 1 <= locator <= material.unit_count
        or not selection.strip()
        or len(selection) > MAX_TEXT_SELECTOR_CHARS
    ):
        return selection
    try:
        text = page_text_layer(store, material.material_id, locator)
        return shown_passage(text, selection)
    except Exception:
        logging.getLogger(__name__).info("Could not check the selected signs against the PDF page")
        return selection


def selection_range(text: str, selection: str) -> tuple[int, int] | None:
    return _range_of_words(text, selection) or _range_by_signs(text, selection)


def _range_of_words(text: str, selection: str) -> tuple[int, int] | None:
    if not selection:
        return None
    exact = text.find(selection)
    if exact >= 0:
        return exact, exact + len(selection)

    normalized_text, positions = normalized_with_map(text)
    normalized_selection, _ = normalized_with_map(selection)
    if not normalized_selection:
        return None
    found = normalized_text.find(normalized_selection)
    if found < 0 or found + len(normalized_selection) > len(positions):
        return None
    start = positions[found]
    end = positions[found + len(normalized_selection) - 1] + 1
    return start, end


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
    "shown_passage",
    "shown_pdf_passage",
]
