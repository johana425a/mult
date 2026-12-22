"""Lines the document import writes into a unit for the model, not the learner.

``web/lib/reading-service-lines.ts`` keeps the same lines out of sight on the
page. Here they are left out of what is read aloud.
"""

from __future__ import annotations

import re

_NOTES_START = "[Document reading notes]"
_SERVICE_LINE = re.compile(
    r"--- (?:Page|Slide) \d+ ---"
    r"|\[Source location: [^\]]*\]"
    r"|\[Source image pending: .*\]"
    r"|\[(?:图片|Image) \d+: [^\]\s]+\]"
    r"|\[Speaker notes\]"
)


def spoken_text(unit: str) -> str:
    """The document's own words in one unit."""
    kept: list[str] = []
    in_notes = False
    for line in unit.split("\n"):
        value = line.strip()
        if in_notes and value.startswith("- "):
            continue
        in_notes = value == _NOTES_START
        if in_notes or _SERVICE_LINE.fullmatch(value):
            continue
        kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


__all__ = ["spoken_text"]
