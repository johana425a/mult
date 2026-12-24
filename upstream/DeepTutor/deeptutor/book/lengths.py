"""How long the text of a chapter is to be, counted the way its readers count (ADR 0109).

A learner who asks for "600 to 800 characters in every chapter" counts characters
in Chinese and Japanese and words in most other languages. The number belongs to
the whole chapter: its parts share it, and what was written is counted.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import re
from typing import Any

from deeptutor.services.prompt.language import is_chinese, normalize_language

#: A chapter shorter than this is a heading, one longer than this a book.
_SHORTEST, _LONGEST = 40, 60_000
#: How far a text may be from "about 800 words".
_ABOUT = 0.1
#: The longest text that is written in one go, without a plan of its parts. One that is
#: read in a row, such as a story, holds together better when it is not taken apart.
_IN_ONE_GO = {"characters": 700, "words": 450}
_IN_A_ROW = 3

_NUMBER = re.compile(r"\d[\d,]*")
_SAYS_A_NUMBER = re.compile(r"\d|[一二三四五六七八九十百千万两]|hundred|thousand", re.IGNORECASE)
_HEADING = re.compile(r"^[ \t]*#{1,6}[ \t].*$", re.MULTILINE)
_LIST_MARK = re.compile(r"^[ \t]*(?:[-*+]|\d{1,3}[.)])[ \t]+", re.MULTILINE)
_LINK = re.compile(r"!?\[([^\]\n]*)\]\([^)\n]*\)")
_TEX = re.compile(r"\\[A-Za-z]+|\\.")
_MARKS = re.compile(r"[*_`$|{}~]+|^[ \t]*>+", re.MULTILINE)
_LATIN = re.compile(r"[A-Za-z0-9\u00c0-\u024f]+(?:[.'’-][A-Za-z0-9\u00c0-\u024f]+)*")


def counts_characters(language: str | None) -> bool:
    """Whether readers of *language* count characters, not words."""
    return normalize_language(language).startswith(("zh", "ja"))


def unit(language: str | None) -> str:
    """The unit in the words of the prompts, which are Chinese or English."""
    if is_chinese(language):
        return "字"
    return "characters" if counts_characters(language) else "words"


def in_unit(words: float, language: str | None) -> int:
    """The length of a template in the unit of *language*.

    The templates are written for English words, and the same numbers have always
    been read as characters in Chinese. What takes one English word takes about two
    characters in Japanese.
    """
    return round(words * (2 if normalize_language(language).startswith("ja") else 1))


def longest_in_one_go(language: str | None, *, runs_on: bool = False) -> int:
    longest = _IN_ONE_GO["characters" if counts_characters(language) else "words"]
    return longest * _IN_A_ROW if runs_on else longest


def says_a_number(request: str) -> bool:
    """Whether *request* can hold a length at all. A model asked for one may invent it."""
    return bool(_SAYS_A_NUMBER.search(request))


def length_of(text: str, language: str | None) -> int:
    """How long *text* is for its readers: no headings, no marks, no spaces."""
    text = _HEADING.sub("", text or "")
    text = _LINK.sub(r"\1", _LIST_MARK.sub("", text))
    text = _MARKS.sub("", _TEX.sub("x", text))
    if is_chinese(language):
        # "ATP" is one, as in every word processor.
        text = _LATIN.sub("x", text)
    return len(re.sub(r"\s+", "", text)) if counts_characters(language) else len(text.split())


@dataclass(frozen=True)
class Length:
    """From *least* to *most*. A side without a limit is 0."""

    least: int = 0
    most: int = 0

    @classmethod
    def read(cls, value: Any) -> Length | None:
        """The length in ``[600, 800]``, ``"600-800 字"``, ``700`` or ``{"from": 600, "to": 800}``."""
        if isinstance(value, dict):
            value = [
                value.get("from", value.get("min", value.get("least"))),
                value.get("to", value.get("max", value.get("most"))),
            ]
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (list, tuple)):
            found = [_number(row) for row in value[:2]]
        else:
            found = [_number(row) for row in _NUMBER.findall(str(value))[:2]]
        if len(found) == 1:
            found *= 2
        if len(found) != 2 or not any(found):
            return None
        least, most = found
        if least and most and least > most:
            least, most = most, least
        return cls(least, most)

    @property
    def row(self) -> list[int]:
        """As it is stored and sent."""
        return [self.least, self.most]

    @property
    def goal(self) -> int:
        """The one number to write for."""
        if self.least and self.most:
            return round((self.least + self.most) / 2)
        return round(self.least * (1 + _ABOUT)) if self.least else round(self.most * (1 - _ABOUT))

    def share(self, goal: int) -> Length:
        """What is left of it for a part that is to be *goal* long."""
        part = goal / max(1, self.goal)
        return Length(round(self.least * part), round(self.most * part))

    def told(self, language: str | None) -> str:
        """In the words of a prompt."""
        name, chinese = unit(language), is_chinese(language)
        if self.least == self.most:
            return f"约 {self.most} {name}" if chinese else f"about {self.most} {name}"
        if not self.least:
            return f"不超过 {self.most} {name}" if chinese else f"at most {self.most} {name}"
        if not self.most:
            return f"不少于 {self.least} {name}" if chinese else f"at least {self.least} {name}"
        joined = f"{self.least} 到 {self.most}" if chinese else f"{self.least} to {self.most}"
        return f"{joined} {name}"

    def missed_by(self, count: int) -> int:
        """How far *count* is outside; 0 inside."""
        around = round(self.most * _ABOUT) if self.least == self.most else 0
        if self.least and count < self.least - around:
            return self.least - around - count
        if self.most and count > self.most + around:
            return count - self.most - around
        return 0


def _number(value: Any) -> int:
    """A number of characters or words; 0 for none and for what cannot be one."""
    if isinstance(value, bool) or value is None:
        return 0
    found = _NUMBER.search(str(value))
    number = int(found.group().replace(",", "")) if found else 0
    return number if _SHORTEST <= number <= _LONGEST else 0


async def kept_to(
    wanted: Length | None,
    text: str,
    language: str | None,
    write_again: Callable[[str, int], Awaitable[str]],
) -> str:
    """*text*, or a second version when it is not as long as the learner asked for.

    Models cannot count what they write. Told how long it became, they get close.
    """
    count = length_of(text, language)
    if wanted is None or not wanted.missed_by(count):
        return text
    second = await write_again(text, count)
    if not second.strip():
        return text
    return min((second, text), key=lambda row: wanted.missed_by(length_of(row, language)))


__all__ = [
    "Length",
    "counts_characters",
    "in_unit",
    "kept_to",
    "length_of",
    "longest_in_one_go",
    "says_a_number",
    "unit",
]
