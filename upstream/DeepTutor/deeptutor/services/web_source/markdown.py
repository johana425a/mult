"""Markdown cleanup shared by web-source persistence and reading ingestion."""

from __future__ import annotations

import re

_LEADING_SOURCE_COMMENT = re.compile(
    r"^<!--\s*source:\s*https?://[^>\r\n]+?-->\s*$",
    re.IGNORECASE,
)


_LINK = re.compile(r"\[((?:\\.|[^]\\])*)\]\([^)]*\)")
_ESCAPED = re.compile(r"\\([!-/:-@\[-`{-~])")
_ESCAPE = 0xE000  # Private characters stand for the escaped ones meanwhile.
_MARKED = re.compile(
    r"(\*{1,3}|~~|`+)(?=\S)(.+?)(?<=\S)\1|(?<!\w)(_{1,3})(?=\S)(.+?)(?<=\S)\3(?!\w)"
)


def plain_heading(title: str) -> str:
    """The words of a heading, without links, emphasis and the signs that hide a character."""
    words = _ESCAPED.sub(lambda found: chr(_ESCAPE + ord(found[1])), _LINK.sub(r"\1", title))
    for _ in range(3):
        words = _MARKED.sub(lambda found: found[2] or found[4], words)
    return "".join(
        chr(ord(sign) - _ESCAPE) if _ESCAPE < ord(sign) < _ESCAPE + 0x80 else sign for sign in words
    ).strip()


def strip_leading_snapshot_provenance(markdown: str) -> str:
    """Remove only crawler provenance comments from a snapshot's preamble."""
    lines = markdown.splitlines(keepends=True)
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped:
            index += 1
            continue
        if not _LEADING_SOURCE_COMMENT.fullmatch(stripped):
            break
        index += 1
    return "".join(lines[index:]).lstrip("\r\n")


__all__ = ["plain_heading", "strip_leading_snapshot_provenance"]
