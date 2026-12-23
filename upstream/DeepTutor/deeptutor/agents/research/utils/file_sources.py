"""Files of the learner's workspace as sources of a report, down to the page.

DeepSteam: a report made from two lectures began with "nothing was found, this
is not verified". Reading a file was not counted as looking something up, so the
writer had no numbers to cite, made some up, and they stayed in the text as they
were typed.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import re
from typing import Any

from deeptutor.learning.corpus_index import place_of
from deeptutor.learning.lesson_brief import place_label

#: Tools that return the text of a workspace file.
WORKSPACE_FILE_TOOLS: frozenset[str] = frozenset({"workspace_read", "workspace_document_read"})
#: A short read is its own best note: nothing to leave out, no extra request.
VERBATIM_NOTE_CHARS = 1500


@dataclass(frozen=True, slots=True)
class FilePassage:
    """What one read brought: the file, and its text under the pages it is on."""

    path: str
    text: str


def file_passage(
    metadata: Mapping[str, Any] | None, answer: str, *, path: str, chinese: bool
) -> FilePassage | None:
    """The text a read returned, or ``None`` when it returned none.

    A read that is still running and a question about coverage succeed as well,
    but there is nothing in them to cite.
    """
    details = metadata or {}
    note = details.get("workspace_read")
    if isinstance(note, Mapping):
        text = answer.strip()
        return FilePassage(str(note.get("path") or path), text) if text else None
    document = details.get("workspace_document")
    if not isinstance(document, Mapping):
        return None
    from integration.workspace_documents import joined_units

    parts: list[str] = []
    for unit in joined_units([u for u in document.get("units") or [] if isinstance(u, dict)]):
        text = str(unit.get("text") or "").strip()
        if not text:
            continue
        place = place_label(place_of(unit.get("locator") or {}), chinese=chinese)
        parts.append(f"[{place}]\n{text}" if place else text)
    if not parts:
        return None
    return FilePassage(str(document.get("path") or path), "\n\n".join(parts))


#: A file attached to a conversation lies in the workspace, under its upload number.
_UPLOAD_RE = re.compile(r"\A(?:.*/)?chat/attachments/[^/]+/(?:[^/_]+_)?")


def shown_name(path: str) -> str:
    """What the learner calls the file: their own path, or the name they attached."""
    return _UPLOAD_RE.sub("", path) or path


_ID = r"(?:CIT-\d+-\d+|PLAN-\d+)"
_ID_RE = re.compile(_ID)
_MARKER_LIKE_RE = re.compile(r"(?:CIT|PLAN)-\d")
#: ``[CIT-1-01](...)``: a link the model made itself, or the page in brackets.
_LINKED_RE = re.compile(rf"`?\[(?P<id>{_ID})\]`?\((?P<target>[^)\n]*)\)")
#: Everything in square brackets that starts like a marker, with the page, with
#: several numbers, or with a number that was never given out.
_GROUP_RE = re.compile(r"[ \t]*`?\[(?P<body>(?:CIT|PLAN)-\d[^\[\]\n]{0,200})\]`?(?!\()")
_PARTS_RE = re.compile(r"\s*(?:[,，;；、&]|\band\b|和|与)\s*")
_PAGES_RE = re.compile(
    r"(?:第|pp?\.?|pages?|页码?)?\s*(\d+)\s*(?:[-–—~～至到]\s*(?:第|pp?\.?)?\s*(\d+)\s*)?页?", re.I
)


def _page(text: str, *, chinese: bool) -> str:
    match = _PAGES_RE.fullmatch(text)
    if match is None:
        return text
    first, last = match.groups()
    if last and last != first:
        return f"第 {first}–{last} 页" if chinese else f"pp. {first}–{last}"
    return f"第 {first} 页" if chinese else f"p. {first}"


def tidy_markers(text: str, is_known: Callable[[str], bool], *, chinese: bool) -> str:
    """Every marker as ``[CIT-1-01]``, with the page beside it.

    The writer copies the number from the evidence. Models put the page inside
    the brackets, name two sources in one pair, or link the marker themselves.
    Only the bare form becomes a link, so the others were shown as typed.
    A number that was never given out has no source and is dropped.
    """

    def beside(places: list[str]) -> str:
        if not places:
            return ""
        listed = ("、" if chinese else ", ").join(places)
        return f"（{listed}）" if chinese else f" ({listed})"

    def linked(match: re.Match[str]) -> str:
        target = match.group("target").strip()
        is_place = _PAGES_RE.fullmatch(target) or re.match(r"第\s*\d", target)
        return f"[{match.group('id')} {target}]" if is_place else f"[{match.group('id')}]"

    def grouped(match: re.Match[str]) -> str:
        found: list[tuple[str, list[str]]] = []
        for part in _PARTS_RE.split(match.group("body")):
            named = _ID_RE.match(part)
            if named:
                found.append((named.group(0), []))
            elif _MARKER_LIKE_RE.match(part):
                continue
            rest = (part[named.end() :] if named else part).strip(" \t:：.。")
            rest = re.sub(r"\A[(（](.*)[)）]\Z", r"\1", rest)
            if rest and found:
                found[-1][1].append(_page(rest, chinese=chinese))
        written = "".join(
            f"[{citation_id}]{beside(places)}" for citation_id, places in found if is_known(citation_id)
        )
        if not written:
            return ""
        lead = match.group(0)[: len(match.group(0)) - len(match.group(0).lstrip(" \t"))]
        return lead + written

    return _GROUP_RE.sub(grouped, _LINKED_RE.sub(linked, text))


__all__ = [
    "VERBATIM_NOTE_CHARS",
    "WORKSPACE_FILE_TOOLS",
    "FilePassage",
    "file_passage",
    "shown_name",
    "tidy_markers",
]
