"""A web page that the learner has as a file: what it says, not how it is built (ADR 0099).

Of 73 real pages about 7 percent were their text, and the rest was code: a knowledge base took in
twenty times as much as the learner had put there, and hardly found the text in it.
"""

from __future__ import annotations

import unicodedata

from deeptutor.services.web_source.page_text import page_markdown

PAGE_FILES = frozenset({".html", ".htm"})
#: A file as short as this fits into a message with its code, and the question may be about that.
SHORT_PAGE = 20_000
#: What tells a page to read from a program with its labels: so much text ...
_A_TEXT = 1_000
#: ... or so much of it in long lines, a Chinese character being as wide as two others.
_SENTENCES = 400
_LONG_LINE = 80


def page_to_read(source: str) -> str:
    """The text of the page in *source* as Markdown, or nothing when it is a file of code."""
    _title, text = page_markdown(source)
    if len(text) >= _A_TEXT:
        return text
    long_lines = (line for line in map(_width, text.splitlines()) if line >= _LONG_LINE)
    return text if sum(long_lines) >= _SENTENCES else ""


def _width(line: str) -> int:
    return sum(2 if unicodedata.east_asian_width(sign) in "WF" else 1 for sign in line)
