"""What stands around the text of an extracted document: page lines, marks, notes.

The extractors and the document reader write them for the model that reads the
whole text. Whoever cuts a text into passages has to know them: a remark about
the file is no sentence of its last page.
"""

from __future__ import annotations

import re

from deeptutor.utils.document_images import find_markers, marker_text

_PAGE_LINE = re.compile(r"--- Page (\d+) ---")
_ANY_PLACE = re.compile(r"^--- (?:(?:Page|Slide) \d+|Sheet: .+) ---$", re.MULTILINE)
_NOTES = r"\[(?:Document reading notes|Embedded image locations in original PDF)\]"
_NOTES_TO_THE_END = re.compile(rf"\s*^{_NOTES}$.*\Z", re.MULTILINE | re.DOTALL)
_NEXT_PART = re.compile(rf"^(?=--- Page \d+ ---$|{_NOTES}$)", re.MULTILINE)
_ABOUT_PICTURES = re.compile(r"\n\[本文件(?:还有|内嵌) \d+ 张图片[^\n]*\]")
_NOT_LOOKED_AT = re.compile(r"\[Source image pending:[^\]\n]*\]")
#: What stands where a text was cut, because the file or the message had more than fits.
CUT = re.compile(r"\.\.\. ?\(truncated, (\d+) chars total(?:; \w+ quota hit)?\)")


def own_text(text: str) -> str:
    """*text* without the notes about it, or nothing when no words are left."""
    text = _NOTES_TO_THE_END.sub("", _ABOUT_PICTURES.sub("", _NOT_LOOKED_AT.sub("", text)))
    words = CUT.sub("", _ANY_PLACE.sub("", text))
    for index, name in find_markers(words):
        words = words.replace(marker_text(index, name), "")
    return text if words.strip() else ""


def pictures_by_page(text: str) -> dict[int, list[str]]:
    """The marks of the embedded pictures on each page of *text*."""
    found: dict[int, list[str]] = {}
    page = 0
    for line in text.splitlines():
        if start := _PAGE_LINE.fullmatch(line.strip()):
            page = int(start[1])
        elif page and (markers := find_markers(line)):
            marks = [marker_text(index, name) for index, name in markers]
            found[page] = list(dict.fromkeys([*found.get(page, []), *marks]))
    return found


def with_pictures(text: str, quick_text: str) -> str:
    """*text* with the marks that *quick_text*, an earlier extraction, has on the same pages.

    The pictures themselves came out of that one.
    """
    pictures = pictures_by_page(quick_text)
    parts = _NEXT_PART.split(text) if pictures else []
    for at, part in enumerate(parts):
        page = _PAGE_LINE.match(part)
        marks = pictures.get(int(page[1]), []) if page else []
        if missing := [mark for mark in marks if mark not in part]:
            end = "\n\n" if at + 1 < len(parts) else ""
            parts[at] = "\n".join([part.rstrip(), *missing]) + end
    return "".join(parts) or text
