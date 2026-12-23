"""A drawing of a book as a picture that can be read outside the app.

On the page a figure takes its colours and text sizes from the app's style sheet
(web/components/visualize/svg-theme.css); the drawing itself only names classes such
as "c-teal". In an exported book nothing knew those classes, so every shape was black
and so were the letters on it.
"""

from __future__ import annotations

from html import unescape
import re
from xml.sax.saxutils import escape

from deeptutor.utils.plain_math import plain_math

#: Fill, line and text of the colour groups: what the app shows on a light page.
COLOURS = {
    "gray": ("#f1efe8", "#5f5e5a", "#2c2c2a"),
    "blue": ("#e6f1fb", "#185fa5", "#0c447c"),
    "teal": ("#e1f5ee", "#0f6e56", "#085041"),
    "coral": ("#faece7", "#993c1d", "#712b13"),
    "pink": ("#fbeaf0", "#993556", "#72243e"),
    "purple": ("#eeedfe", "#534ab7", "#3c3489"),
    "green": ("#eaf3de", "#3b6d11", "#27500a"),
    "amber": ("#faeeda", "#854f0b", "#633806"),
    "red": ("#fcebeb", "#a32d2d", "#791f1f"),
}

_GROUPS = ":is(" + ",".join(f".c-{name}" for name in COLOURS) + ")"
_CLOSED = ":is(rect,circle,ellipse,polygon)"
# Rules inside a picture reach what <use> shows only through what is inherited, so
# text and shapes ask for the colours of their group and never name the group.
_STYLE = "\n".join(
    (
        ':root{background:#fff;font-family:system-ui,"Segoe UI","Microsoft YaHei",'
        '"PingFang SC","Noto Sans CJK SC",sans-serif}',
        "text{dominant-baseline:central;fill:var(--text,#1f1e1d)}",
        ".t,.th{font-size:14px}.th{font-weight:500}",
        ".ts{font-size:12px;fill:var(--text,#6b6a64)}",
        ".box{fill:#f5f4ee;stroke:#d8d5c9;stroke-width:.5}",
        ".arr{stroke:#6b6a64;stroke-width:1.5;fill:none}",
        ".leader{stroke:#6b6a64;stroke-width:.5;stroke-dasharray:3 3;fill:none}",
        *(
            f".c-{name}{{--fill:{fill};--stroke:{line};--text:{text};--line-fill:none}}"
            for name, (fill, line, text) in COLOURS.items()
        ),
        f"{_GROUPS}>{_CLOSED},{_CLOSED}{_GROUPS}{{fill:var(--fill);stroke:var(--stroke)}}",
        ":where(:is(rect,circle,ellipse,polygon,path,line,polyline):not([stroke]))"
        "{stroke:var(--stroke)}",
        ":where(:is(path,polyline):not([fill])){fill:var(--line-fill)}",
        ':where(:is(rect,circle,ellipse,polygon,path[d$="z" i]):not([fill])){fill:var(--fill)}',
        f'{_CLOSED}[fill="none"]{{fill:none}}',
    )
)

_OPENING = re.compile(r"""<svg\b(?:[^>"']|"[^"]*"|'[^']*')*(?<!/)>""")
_WORDS = re.compile(r">([^<>]*\$[^<>]*)<")


def picture_to_read_anywhere(svg: str) -> str:
    """*svg* with the app's colours in it, and its labels without maths signs."""

    def label(match: re.Match[str]) -> str:
        return f">{escape(plain_math(unescape(match.group(1))))}<"

    # A function, because a backslash in the replacement would be read as a group.
    styled = _OPENING.sub(lambda tag: f"{tag.group(0)}<style>{_STYLE}</style>", svg, count=1)
    return _WORDS.sub(label, styled)
