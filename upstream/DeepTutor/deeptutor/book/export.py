"""
Markdown export
===============

Render a compiled book as one self-contained Markdown document.

A generated book that can only be read inside the app it was generated in is
half a deliverable. Markdown is the format that travels: it opens in an editor,
converts to PDF or EPUB with any of the usual tools, and diffs in git.

Every block type gets a text projection. Blocks whose value is inherently
visual (a rendered video, an interactive widget) degrade to their description
plus a pointer rather than being dropped silently — a reader scanning the export
should be able to tell that something was there.
"""

from __future__ import annotations

import base64
import re
from typing import Any

from deeptutor.agents._shared.turn_knowledge import library_name

from .figure_picture import picture_to_read_anywhere
from .models import (
    Block,
    BlockStatus,
    BlockType,
    Book,
    ContentType,
    Page,
    Spine,
    by_material,
)

_SAFE_FILENAME = re.compile(r"[^\w.-]+")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})")
_HEADING = re.compile(r"(#{1,6})(?=\s)")

# The outline of the document: the book is 1 and a chapter 2.
_BLOCK, _PASSAGE = 3, 4

# Structural labels the export adds around generated content. The book's own
# prose is already in its language; these must follow, or a Chinese book exports
# with English scaffolding. Keyed by the same language codes the prompt layer
# uses (deeptutor/services/prompt/language.py), falling back to English.
_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "takeaway": "Key takeaway",
        "answer": "Answer",
        "front": "Front",
        "back": "Back",
        "sources": "Sources",
        "general": "Your materials say nothing about this chapter. It is general knowledge of the model.",
        "comma": ", ",
        "chapters": "Chapters",
        "note": "Note",
        "untitled_book": "Untitled book",
        "untitled_chapter": "Untitled chapter",
        "not_generated": "(This chapter has not been generated yet.)",
        "separator": ": ",
        "figure": "figure",
        "interactive": "interactive figure",
        "animation": "animation",
        "source_code": "Source of the {kind}",
        "omitted": "({kind} omitted — it only works inside the app.)",
        "true": "True",
        "false": "False",
    },
    "zh": {
        "takeaway": "要点",
        "answer": "答案",
        "front": "正面",
        "back": "背面",
        "sources": "来源",
        "general": "你的资料里没有讲到这一章，内容来自模型的通用知识。",
        "comma": "、",
        "chapters": "章节",
        "note": "提示",
        "untitled_book": "未命名书籍",
        "untitled_chapter": "未命名章节",
        "not_generated": "（本章尚未生成。）",
        "separator": "：",
        "figure": "图",
        "interactive": "互动图",
        "animation": "动画",
        "source_code": "{kind}的源代码",
        "omitted": "（此处有{kind}，只能在应用里打开。）",
        "true": "对",
        "false": "错",
    },
}


def _labels(language: str | None) -> dict[str, str]:
    code = (language or "en").strip().lower()
    return _LABELS.get(code) or _LABELS.get(code.split("-", 1)[0]) or _LABELS["en"]


def export_filename(book: Book) -> str:
    """A filesystem- and header-safe ``.md`` name for *book*."""
    stem = _SAFE_FILENAME.sub("-", (book.title or "book").strip()).strip("-")
    return f"{stem or 'book'}.md"


def _payload_text(payload: dict[str, Any], *keys: str) -> str:
    """First non-empty string among *keys*."""
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _headings_from(level: int, text: str) -> str:
    """*text* with its headings moved down until the highest one is at *level*."""
    lines = text.split("\n")
    found: dict[int, int] = {}
    fence = ""
    for index, line in enumerate(lines):
        mark = _FENCE.match(line)
        if mark and not fence:
            fence = mark[1]
        elif mark and mark[1].startswith(fence) and line.strip() == mark[1]:
            fence = ""
        elif not fence and (heading := _HEADING.match(line)):
            # A "# note" inside a program is no heading.
            found[index] = len(heading[1])
    down = level - min(found.values(), default=level)
    if down > 0:
        for index, now in found.items():
            lines[index] = "#" * min(down, 6 - now) + lines[index]
    return "\n".join(lines)


def _quoted(label: str, text: str) -> str:
    """A labelled block quote. A bare first line would leave the rest outside it."""
    first, *_ = text.split("\n", 1)
    # A heading, a list or a table only works at the start of its own line.
    inline = not re.match(r"\s*(?:#|[-*+] |\d+[.)] |\||>|```|\$\$)", first)
    whole = f"**{label}** — {text}" if inline else f"**{label}**\n\n{text}"
    return "\n".join(f"> {line}".rstrip() for line in whole.split("\n"))


def _details(summary: str, *parts: str) -> str:
    body = "\n\n".join(part for part in parts if part)
    return f"<details><summary>{summary}</summary>\n\n{body}\n\n</details>"


def _render_section(payload: dict[str, Any], labels: dict[str, str], level: int) -> str:
    parts: list[str] = []
    intro = _payload_text(payload, "intro")
    if intro:
        parts.append(intro)

    subsections = payload.get("subsections")
    if isinstance(subsections, list):
        for sub in subsections:
            if not isinstance(sub, dict):
                continue
            heading = _payload_text(sub, "heading")
            body = _payload_text(sub, "body")
            # A passage is stored together with its heading.
            if heading and not body.startswith("#"):
                body = f"# {heading}\n\n{body}".rstrip()
            if body:
                parts.append(_headings_from(level, body))

    body = _payload_text(payload, "body")
    if body and not subsections:
        parts.append(body)

    takeaway = _payload_text(payload, "key_takeaway")
    if takeaway:
        parts.append(_quoted(labels["takeaway"], takeaway))
    return "\n\n".join(parts)


def _render_quiz(payload: dict[str, Any], labels: dict[str, str]) -> str:
    questions = payload.get("questions")
    if not isinstance(questions, list) or not questions:
        return ""
    parts: list[str] = []
    for index, question in enumerate(questions, start=1):
        if not isinstance(question, dict):
            continue
        kind = str(question.get("question_type") or "").strip().lower()
        true_or_false = kind in {"concept", "true_false"}
        text = _payload_text(question, "question")
        # Bold does not reach over a line break.
        parts.append(f"**{index}.** {text}" if "\n" in text else f"**{index}. {text}**")
        options = question.get("options")
        if true_or_false:
            parts.append(f"- {labels['true']}\n- {labels['false']}")
        elif isinstance(options, dict) and options:
            parts.append(
                "\n".join(f"- **{key.upper()}.** {value}" for key, value in options.items())
            )
        answer = _payload_text(question, "correct_answer")
        if true_or_false:
            answer = labels.get(answer.lower(), answer)
        # The explanation gives the answer away as well.
        explanation = _payload_text(question, "explanation")
        if answer or explanation:
            parts.append(_details(labels["answer"], answer, explanation))
    return "\n\n".join(parts)


def _table_cell(text: str) -> str:
    return re.sub(r"\s*\n\s*", "<br>", text.replace("|", "\\|"))


def _render_flash_cards(payload: dict[str, Any], labels: dict[str, str]) -> str:
    cards = payload.get("cards")
    if not isinstance(cards, list) or not cards:
        return ""
    rows = [f"| {labels['front']} | {labels['back']} |", "| --- | --- |"]
    for card in cards:
        if not isinstance(card, dict):
            continue
        front = _table_cell(_payload_text(card, "front"))
        back = _table_cell(_payload_text(card, "back"))
        rows.append(f"| {front} | {back} |")
    return "\n".join(rows) if len(rows) > 2 else ""


def _render_timeline(payload: dict[str, Any]) -> str:
    events = payload.get("events")
    if not isinstance(events, list) or not events:
        return ""
    lines: list[str] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        date = _payload_text(event, "date")
        title = _payload_text(event, "title")
        description = _payload_text(event, "description")
        head = " — ".join(part for part in (date, title) if part)
        lines.append(f"- **{head}**" + (f"  \n  {description}" if description else ""))
    return "\n".join(lines)


def _fenced_code(code: str, language: str) -> str:
    """Keep literal backtick runs inside the exported code block."""
    longest = max((len(run) for run in re.findall(r"`+", code)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{code}\n{fence}"


def _render_code(payload: dict[str, Any]) -> str:
    code = _payload_text(payload, "code")
    if not code:
        return ""
    language = _payload_text(payload, "language")
    parts = [_fenced_code(code, language)]
    explanation = _payload_text(payload, "explanation")
    if explanation:
        parts.append(explanation)
    return "\n\n".join(parts)


def _render_visual(payload: dict[str, Any], kind: str, labels: dict[str, str]) -> str:
    """Figures, interactives and animations — keep whatever survives.

    An SVG travels as a picture and Mermaid as the code that viewers draw. The
    program of an interactive figure is no reading matter, so it is folded.
    """
    code = payload.get("code") if isinstance(payload.get("code"), dict) else {}
    content = _payload_text(code, "content")
    language = _payload_text(code, "language").lower()
    if not content:
        content, language = _payload_text(payload, "mermaid"), "mermaid"

    if content and language == "svg" and "<svg" in content:
        drawing = picture_to_read_anywhere(content).encode("utf-8")
        picture = base64.b64encode(drawing).decode("ascii")
        shown = [f"![{kind}](data:image/svg+xml;base64,{picture})"]
    elif content and language == "mermaid":
        shown = [_fenced_code(content, language)]
    else:
        # The address of a video inside the app opens nowhere else either.
        shown = [f"_{labels['omitted'].format(kind=kind)}_"]
        if content:
            summary = labels["source_code"].format(kind=kind)
            shown.append(_details(summary, _fenced_code(content, language)))
    # In a book from before there were captions the brief for the drawing stands in.
    told = ("caption",) if "caption" in payload else ("description", "summary")
    return "\n\n".join(part for part in (_payload_text(payload, *told), *shown) if part)


def _render_deep_dive(payload: dict[str, Any]) -> str:
    """Suggested follow-up topics.

    The generator emits ``{"topic", "rationale"}`` dicts — never bare strings —
    so a string-only filter matched nothing and dropped the block entirely.
    """
    suggestions = payload.get("suggestions")
    if not isinstance(suggestions, list):
        return ""
    lines: list[str] = []
    for item in suggestions:
        if isinstance(item, str) and item.strip():
            lines.append(f"- {item.strip()}")
        elif isinstance(item, dict):
            topic = _payload_text(item, "topic")
            rationale = _payload_text(item, "rationale")
            if not topic:
                continue
            lines.append(f"- **{topic}**" + (f" — {rationale}" if rationale else ""))
    return "\n".join(lines)


def render_block(block: Block, language: str = "en") -> str:
    """Markdown for one block, or ``""`` when it has nothing to contribute."""
    if block.status != BlockStatus.READY:
        return ""

    payload = block.payload or {}
    labels = _labels(language)
    bridge = _payload_text(payload, "bridge_text")

    if block.type in (BlockType.TEXT, BlockType.USER_NOTE):
        body = _headings_from(_BLOCK, _payload_text(payload, "body", "content"))
    elif block.type == BlockType.SECTION:
        body = _render_section(payload, labels, _PASSAGE if block.title else _BLOCK)
    elif block.type == BlockType.CALLOUT:
        label = _payload_text(payload, "label")
        text = _payload_text(payload, "body")
        body = _quoted(label or labels["note"], text) if text else ""
    elif block.type == BlockType.QUIZ:
        body = _render_quiz(payload, labels)
    elif block.type == BlockType.FLASH_CARDS:
        body = _render_flash_cards(payload, labels)
    elif block.type == BlockType.TIMELINE:
        body = _render_timeline(payload)
    elif block.type == BlockType.CODE:
        body = _render_code(payload)
    elif block.type in (BlockType.FIGURE, BlockType.CONCEPT_GRAPH):
        body = _render_visual(payload, labels["figure"], labels)
    elif block.type == BlockType.INTERACTIVE:
        body = _render_visual(payload, labels["interactive"], labels)
    elif block.type == BlockType.ANIMATION:
        body = _render_visual(payload, labels["animation"], labels)
    elif block.type == BlockType.DEEP_DIVE:
        body = _render_deep_dive(payload)
    else:
        body = _payload_text(payload, "body", "content")

    if not body:
        return ""

    parts: list[str] = []
    if bridge:
        parts.append(bridge)
    # The overview intro already opens with its own heading.
    if block.title and block.type != BlockType.TEXT:
        parts.append(f"{'#' * _BLOCK} {block.title}")
    parts.append(body)
    return "\n\n".join(parts)


def _is_general(page: Page) -> bool:
    """Whether the book has materials, and none of them says anything about *page*."""
    looked = any(block.metadata.get("had_sources") for block in page.blocks)
    return looked and not any(block.source_anchors for block in page.blocks)


def render_book_markdown(book: Book, spine: Spine | None, pages: list[Page]) -> str:
    """The whole book as one Markdown document."""
    labels = _labels(book.language)
    out: list[str] = [f"# {book.title or labels['untitled_book']}"]

    if book.description:
        out.append(f"*{book.description}*")

    meta: list[str] = []
    chapters = [
        chapter
        for chapter in (spine.chapters if spine else [])
        if chapter.content_type != ContentType.OVERVIEW
    ]
    sources = [*map(library_name, book.knowledge_bases)]
    sources.extend(by_material(place for chapter in chapters for place in chapter.places))
    if sources:
        names = labels["comma"].join(sources)
        meta.append(f"**{labels['sources']}**{labels['separator']}{names}")
    if chapters:
        meta.append(f"**{labels['chapters']}**{labels['separator']}{len(chapters)}")
    if meta:
        out.append(" · ".join(meta))

    out.append("---")

    for page in sorted(pages, key=lambda p: (p.order, p.created_at)):
        out.append(f"## {page.title or labels['untitled_chapter']}")

        if page.learning_objectives:
            out.append("\n".join(f"- {objective}" for objective in page.learning_objectives))
        chapter = spine.chapter_by_id(page.chapter_id) if spine else None
        if chapter and chapter.places:
            there = by_material(chapter.places, labels["comma"])
            named = " · ".join(f"{name} {at}".rstrip() for name, at in there.items())
            out.append(f"**{labels['sources']}**{labels['separator']}{named}")
        elif _is_general(page):
            out.append(f"_{labels['general']}_")

        rendered = [render_block(block, book.language) for block in page.blocks]
        body = [chunk for chunk in rendered if chunk]
        if body:
            out.extend(body)
        else:
            out.append(f"_{labels['not_generated']}_")

    return "\n\n".join(out).rstrip() + "\n"


__all__ = ["render_block", "render_book_markdown", "export_filename"]
