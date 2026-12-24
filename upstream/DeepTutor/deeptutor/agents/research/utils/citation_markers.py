"""The markers of a report, however a model writes them.

DeepSteam: the writer copies ``[CIT-1-01]`` from the evidence. Models put the
page inside the brackets, name two sources in one pair, or link the marker
themselves. Only the bare form becomes a link, so the others were shown as typed.
"""

from __future__ import annotations

from collections.abc import Callable
import re

_ID = r"(?:CIT-\d+-\d+|PLAN-\d+)"
_ID_RE = re.compile(_ID)
_MARKER_LIKE_RE = re.compile(r"(?:CIT|PLAN)-\d")
#: ``[CIT-1-01](...)``: a link the model made itself, or the page in brackets.
_LINKED_RE = re.compile(rf"`?\[(?P<id>{_ID})\]`?\((?P<target>[^)\n]*)\)")
#: Everything in square brackets that starts like a marker, with the page, with
#: several numbers, or with a number that was never given out.
_GROUP_RE = re.compile(r"[ \t]*`?\[(?P<body>(?:CIT|PLAN)-\d[^\[\]\n]{0,200})\]`?(?!\()")
#: The marker as the instructions spell it, copied by a writer that had no evidence.
_WITHOUT_NUMBER_RE = re.compile(
    r"[ \t]*`?\[(?:CIT|PLAN)(?:-(?:\.{2,}|…+|[xXnN?*]+(?:-[xXnN?*]+)?)?)?\]`?(?:\([^)\n]*\))?"
)
_PARTS_RE = re.compile(r"\s*(?:[,，;；、&]|\band\b|和|与)\s*")
_PAGES_RE = re.compile(
    r"(?:第|pp?\.?|pages?|页码?)?\s*(\d+)\s*(?:[-–—~～至到]\s*(?:第|pp?\.?)?\s*(\d+)\s*)?页?", re.I
)
#: The list of references names the file.
_FILE_NAME_RE = re.compile(r"《[^》]*》|“[^”]*”")


def _page(text: str, *, chinese: bool) -> str:
    match = _PAGES_RE.fullmatch(text)
    if match is None:
        return text
    first, last = match.groups()
    if last and last != first:
        return f"第 {first}–{last} 页" if chinese else f"pp. {first}–{last}"
    return f"第 {first} 页" if chinese else f"p. {first}"


def tidy_markers(
    text: str,
    is_known: Callable[[str], bool],
    *,
    chinese: bool,
    place_of: Callable[[str], str] = lambda _citation_id: "",
) -> str:
    """Every marker as ``[CIT-1-01]``, with the page beside it.

    A marker without a number, or with one that was never given out, has no
    source and is dropped. *place_of* says which page a number stands for: that
    page is not said a second time.
    """

    def beside(citation_id: str, places: list[str]) -> str:
        own = _page(place_of(citation_id), chinese=chinese)
        said = [_page(place, chinese=chinese) for place in places]
        said = [place for place in said if place != own]
        if not said:
            return ""
        listed = ("、" if chinese else ", ").join(said)
        return f"（{listed}）" if chinese else f" ({listed})"

    def linked(match: re.Match[str]) -> str:
        target = match.group("target").strip()
        is_place = _PAGES_RE.fullmatch(target) or re.match(r"第\s*\d", target)
        return f"[{match.group('id')} {target}]" if is_place else f"[{match.group('id')}]"

    def grouped(match: re.Match[str]) -> str:
        found: list[tuple[str, list[str]]] = []
        for part in _PARTS_RE.split(_FILE_NAME_RE.sub("", match.group("body"))):
            named = _ID_RE.match(part)
            if named:
                found.append((named.group(0), []))
            elif _MARKER_LIKE_RE.match(part):
                continue
            rest = (part[named.end() :] if named else part).strip(" \t:：.。")
            rest = re.sub(r"\A[(（](.*)[)）]\Z", r"\1", rest).strip()
            if rest and found:
                found[-1][1].append(rest)
        written = "".join(
            f"[{citation_id}]{beside(citation_id, places)}"
            for citation_id, places in found
            if is_known(citation_id)
        )
        if not written:
            return ""
        lead = match.group(0)[: len(match.group(0)) - len(match.group(0).lstrip(" \t"))]
        return lead + written

    return _GROUP_RE.sub(grouped, _LINKED_RE.sub(linked, _WITHOUT_NUMBER_RE.sub("", text)))


__all__ = ["tidy_markers"]
