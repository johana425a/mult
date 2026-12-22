"""Reading what a model wrote for the reading toolbar (ADR 0042).

The four toolbar actions used to accept one exact shape and to throw the whole
reply away for the first thing that differed. Several of the limits counted
characters for English, so ordinary Chinese failed: "什么是 Km？" was too short a
question, "酶" too short a term, "对" too short a choice.

The rule here is the one ADR 0039 set for the other replies: what a reader can
understand counts, an unusable part is left out instead of taking the rest with
it, and a reply that holds too little is asked for once more.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
import re
from typing import Any, TypeVar
import unicodedata

from deeptutor.services.llm.reasoning_params import RETRY_REASONING_EFFORT
from deeptutor.utils.json_parser import parse_json_response

T = TypeVar("T")

_LIST_MARK = re.compile(
    r"^\s*(?:[-*•]\s+|\(?\d{1,2}[.)、）:：]\s*|(?:step|步骤|第)\s*[\d一二三四五]{1,2}\s*步?\s*[.:：、）)]\s*)",
    re.IGNORECASE,
)


async def ask_until_enough(
    ask: Callable[[str | None], Awaitable[str]],
    read: Callable[[str], T],
    *,
    size: Callable[[T], int],
    enough: int = 1,
) -> T:
    """The fuller of at most two replies; the second is asked with less thinking.

    A failed second request does not cost the reader what the first one brought.
    """
    first = read(await ask(None))
    if size(first) >= enough:
        return first
    try:
        second = read(await ask(RETRY_REASONING_EFFORT))
    except Exception:
        if size(first) > 0:
            return first
        raise
    return second if size(second) > size(first) else first


def reply_object(raw: str) -> dict[str, Any]:
    """The reply as an object; a bare list is kept under the empty name."""
    data = parse_json_response(raw, fallback=None)
    if isinstance(data, dict):
        return data
    return {"": data} if isinstance(data, list) else {}


def first_value(data: dict[str, Any], names: Iterable[str]) -> Any:
    """The first of *names* that holds something."""
    for name in names:
        value = data.get(name)
        if value not in (None, "", [], {}):
            return value
    return None


def rows_of(data: dict[str, Any], *names: str) -> list[Any]:
    """The list a reply holds under one of *names*, or as its only content."""
    value = first_value(data, (*names, ""))
    if isinstance(value, dict):
        # {"1": {...}, "2": {...}}, or one row where a list was asked for.
        rows = list(value.values())
        return rows if all(isinstance(row, dict) for row in rows) else [value]
    if isinstance(value, str):
        return [line for line in value.splitlines() if line.strip()]
    return value if isinstance(value, list) else []


def words(value: Any, limit: int) -> str:
    """One text field, on one line and at most *limit* characters long."""
    if isinstance(value, dict):
        value = first_value(value, ("text", "content", "value", "label", "description"))
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def without_list_mark(text: str) -> str:
    """"1. Read the first line" without its number: the page numbers the rows."""
    return _LIST_MARK.sub("", text, count=1).strip() or text


def letters(value: str) -> tuple[str, list[int]]:
    """The letters and digits of *value*, and where each of them stood.

    Two copies of one passage differ in spacing, punctuation width, Markdown
    marks and joined letters ("ﬁ"). None of that is what the passage says.
    """
    kept: list[str] = []
    places: list[int] = []
    for index, character in enumerate(value):
        for form in unicodedata.normalize("NFKC", character).casefold():
            if form.isalnum():
                kept.append(form)
                places.append(index)
    return "".join(kept), places


def unique(texts: Iterable[str]) -> list[str]:
    """*texts* without the empty ones and without repeats, in their order."""
    seen: set[str] = set()
    rows: list[str] = []
    for text in texts:
        key = " ".join(text.casefold().split())
        if key and key not in seen:
            seen.add(key)
            rows.append(text)
    return rows


__all__ = [
    "ask_until_enough",
    "first_value",
    "letters",
    "reply_object",
    "rows_of",
    "unique",
    "without_list_mark",
    "words",
]
