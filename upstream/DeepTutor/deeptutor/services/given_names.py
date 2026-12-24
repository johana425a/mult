"""Names that a learner gives and that are also the name of a folder.

An answer style or a skill is called what the learner calls it, in any language.
The page follows the same rule while the name is typed (``web/lib/skill-slug.ts``).
"""

from __future__ import annotations

import unicodedata

MAX_CHARS = 64
#: Windows has no folder with one of these names.
_DEVICES = frozenset(
    ("con", "prn", "aux", "nul", *(f"{port}{n}" for port in ("com", "lpt") for n in range(1, 10)))
)


def is_letter(char: str) -> bool:
    """A letter or a digit of any script, or a mark on one."""
    return unicodedata.category(char)[0] in "LMN"


def folder_name(raw: str) -> str | None:
    """The name as it is stored, or ``None`` when no folder can have it."""
    name = unicodedata.normalize("NFKC", raw or "").strip().lower()
    if not 0 < len(name) <= MAX_CHARS or name in _DEVICES:
        return None
    if unicodedata.category(name[0])[0] not in "LN":
        return None
    return name if all(char == "-" or is_letter(char) for char in name) else None


def as_folder_name(raw: str) -> str:
    """The closest name that a folder can have, for one that comes with a file."""
    name = unicodedata.normalize("NFKC", raw or "").strip().lower()
    words = "".join(char if is_letter(char) else " " for char in name).split()
    return "-".join(words)[:MAX_CHARS].strip("-")


__all__ = ["MAX_CHARS", "as_folder_name", "folder_name", "is_letter"]
