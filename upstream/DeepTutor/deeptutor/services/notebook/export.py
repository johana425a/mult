"""A whole notebook as one Markdown document, in the learner's language."""

from __future__ import annotations

import re
import time
from typing import Any

from deeptutor.services.i18n import current_language
from deeptutor.services.notebook.record_text import ROLE_HEADING, plain_summary, role_of

_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "untitled": "Untitled",
        "user": "Question",
        "assistant": "Answer",
        "system": "System",
        "chat": "Chat",
        "tutorbot": "Partner",
        "research": "Research",
        "co_writer": "Co-Writer",
        "solve": "Solve",
        "question": "Quiz",
        "reading": "Reading",
        "video_learning": "Video Learning",
        "note": "Note",
    },
    "zh": {
        "untitled": "未命名",
        "user": "提问",
        "assistant": "回答",
        "system": "系统",
        "chat": "聊天",
        "tutorbot": "伙伴",
        "research": "研究",
        "co_writer": "智能写作",
        "solve": "解题",
        "question": "测验",
        "reading": "阅读",
        "video_learning": "视频学习",
        "note": "笔记",
    },
}
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?=\s)")


def _quoted(text: str) -> str:
    """Every line of *text* in the quote, not only the first."""
    return "\n".join(f"> {line}".rstrip() for line in text.splitlines())


def _is_heading(lines: list[str]) -> list[bool]:
    """Which lines are headings. A comment in a program begins with ``#`` too."""
    found: list[bool] = []
    fence = ""
    for line in lines:
        mark = _FENCE.match(line)
        if mark and not fence:
            fence = mark.group(1)
        elif mark and mark.group(1).startswith(fence) and not line.strip(" `~"):
            fence = ""
        found.append(not fence and not mark and bool(_HEADING.match(line)))
    return found


def _under_a_title(text: str, words: dict[str, str]) -> str:
    """A record's text with its headings below ``##``, the level of its title."""
    lines = text.splitlines()
    headings = _is_heading(lines)
    levels = [
        len(_HEADING.match(line).group(1))  # type: ignore[union-attr]
        for line, heading in zip(lines, headings, strict=True)
        if heading
    ]
    down = max(0, 3 - min(levels, default=3))
    out: list[str] = []
    for line, heading in zip(lines, headings, strict=True):
        if heading:
            role = role_of(line) if ROLE_HEADING.match(line) else ""
            marks, _, rest = line.strip().partition(" ")
            level = min(6, len(marks.rstrip()) + down)
            line = f"{'#' * level} {words[role] if role else rest.strip()}"
        out.append(line)
    return "\n".join(out)


def _repeats(summary: str, output: str) -> bool:
    """Whether *summary* is only the beginning of the text below it."""
    begins = plain_summary(summary, limit=80).rstrip("…")
    return plain_summary(output, limit=2_000).startswith(begins)


def render_notebook_markdown(notebook: dict[str, Any], language: str | None = None) -> str:
    words = _WORDS.get(language or current_language()) or _WORDS["en"]
    parts = [f"# {notebook.get('name') or notebook.get('id') or words['untitled']}"]
    description = str(notebook.get("description") or "").strip()
    if description:
        parts.append(_quoted(description))

    for record in notebook.get("records", []):
        title = " ".join(str(record.get("title") or "").split()) or words["untitled"]
        parts += ["---", f"## {title}"]
        kind = str(record.get("type") or "")
        created_at = record.get("created_at")
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(created_at)) if created_at else ""
        about = " · ".join(bit for bit in (words.get(kind, kind), stamp) if bit)
        if about:
            parts.append(f"*{about}*")

        output = str(record.get("output") or "").strip()
        summary = str(record.get("summary") or "").strip()
        if summary and not _repeats(summary, output):
            parts.append(_quoted(summary))
        # A saved conversation holds its questions already.
        asked = str(record.get("user_query") or "").strip()
        if asked and kind != "chat" and asked not in (title, output):
            parts += [f"**{words['user']}**", asked]
        if output:
            parts.append(_under_a_title(output, words))
    return "\n\n".join(parts) + "\n"


__all__ = ["render_notebook_markdown"]
