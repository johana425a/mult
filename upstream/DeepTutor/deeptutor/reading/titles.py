"""The title a file carries inside, when it is one a reader would know it by."""

from __future__ import annotations

import re

# What programs write when nobody gave the document a title.
_LEFT_BY_A_PROGRAM = re.compile(
    r"""
    untitled(\s+document)?|no\s+title|title|unknown|document|slide|none
    |无标题|無標題|未命名|文档|標題|标题|無題|無題のプレゼンテーション
    |(microsoft\s+)?powerpoint\s*(presentation|演示文稿|簡報|プレゼンテーション)
    |(document|presentation|book|slide|folie|文档|文檔|文件|演示文稿|幻灯片|幻燈片|简报|簡報|工作簿|スライド)\s*\d+
    |microsoft\s+(word|excel|powerpoint)\s+-\s.*
    |.+\.(docx?|pptx?|xlsx?|wps|dps|et|pages|key|tex|dvi|indd|qxd|cdr|pdf|ps|eps|rtf|txt|html?|jpe?g|png|tiff?)
    """,
    re.IGNORECASE | re.VERBOSE,
)


def own_title(value: object) -> str:
    """The title stored in a file, or "" when its file name says more.

    Many files carry the name of the program ("PowerPoint 演示文稿"), of an
    earlier file ("Microsoft Word - 3.doc") or text in a broken encoding.
    """
    title = " ".join(str(value or "").split())
    letters = [char for char in title if char.isalpha()]
    if not letters or "\ufffd" in title or _LEFT_BY_A_PROGRAM.fullmatch(title):
        return ""
    # Chinese stored in an old encoding comes out as "µÚ¶þ½²".
    broken = sum("\x80" <= char <= "\xff" for char in title)
    return "" if broken * 3 > len(letters) else title


__all__ = ["own_title"]
