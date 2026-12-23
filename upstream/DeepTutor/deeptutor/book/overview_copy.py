"""Reader-facing copy for the engine-injected Overview chapter.

This one page is built **deterministically** — no LLM call — so its wording
cannot come from the model the way every other block's does. It used to live as
``"中文" if book.language == "zh" else "English"`` conditionals scattered through
``engine.py``, which meant the language picker could offer eleven languages
while the book's own front page only ever spoke two.

Collecting it here does not by itself translate the page, but it turns "add a
language" from an edit across two functions into one entry in this table, and
it makes the gap visible instead of implicit: anything not listed falls back to
English, and :func:`missing_languages` reports what is still owed.
"""

from __future__ import annotations

from typing import Any

# Keys every entry must define. Kept explicit so a partial translation fails
# loudly in tests rather than rendering a stray English string mid-page.
REQUIRED_KEYS = frozenset(
    {
        "chapter_title",
        "chapter_summary",
        "objectives",
        "intro_title",
        "intro_body",
        "untitled_book",
        "concept_map_title",
        "chapter_index_title",
        "chapter_index_heading",
        "deep_dive_title",
        "deep_dive_objective",
        "deep_dive_summary",
        "sources_partly",
        "sources_unread",
        "sources_beside",
        "sources_skimmed",
        "sources_left_out",
        "sources_pictures",
        "comma",
    }
)

_COPY: dict[str, dict[str, Any]] = {
    "en": {
        "chapter_title": "How to read this book",
        "chapter_summary": (
            "Auto-generated overview of the book's concept graph and chapter index."
        ),
        "objectives": [
            "See the full chapter map at a glance",
            "Understand how concepts depend on each other",
            "Pick the reading path that fits your goals",
        ],
        "intro_title": "How to read this book",
        "intro_body": (
            "The diagram below shows how the chapters of this book "
            "depend on each other. The chapter index that follows lists "
            "all {chapters} chapters — read top-to-bottom for the recommended "
            "path, or jump straight to whatever you're most curious about."
        ),
        "untitled_book": "This book",
        "concept_map_title": "Concept map",
        "chapter_index_title": "Chapter index",
        "chapter_index_heading": "## Chapter index",
        "deep_dive_title": "{topic} (deep dive)",
        "deep_dive_objective": "Go deeper into {topic}",
        "deep_dive_summary": "Goes deeper into one topic of the chapter “{parent}”.",
        "sources_partly": "Too long to read in full, so only parts from all over it were used: {names}.",
        "sources_unread": "Could not be read and is not part of this book: {names}.",
        "sources_beside": (
            "{count} documents in the knowledge bases were not read through: {names}."
        ),
        "sources_skimmed": "The chapters were planned from the headings alone of: {names}.",
        "sources_left_out": "Pages of the materials that no chapter is written from: {names}.",
        "sources_pictures": (
            "{count} places in the materials with a picture, a table or a formula were not "
            "looked at. What the book says about them comes from their text."
        ),
        "comma": ", ",
    },
    "zh": {
        "chapter_title": "本书导览",
        "chapter_summary": "自动生成的概念图与章节索引，作为本书的入口。",
        "objectives": [
            "了解整本书的章节脉络",
            "掌握各章之间的概念依赖关系",
            "选择最合适的阅读顺序",
        ],
        "intro_title": "如何阅读这本书",
        "intro_body": (
            "下方的概念图展示了各章之间的依赖关系；"
            "再下方是 {chapters} 个章节的入口。"
            "你可以按从上到下的顺序阅读，也可以根据自己的兴趣或先验知识选择切入点。"
        ),
        "untitled_book": "本书",
        "concept_map_title": "概念图",
        "chapter_index_title": "章节索引",
        "chapter_index_heading": "## 章节索引",
        "deep_dive_title": "{topic}（深入）",
        "deep_dive_objective": "深入理解{topic}",
        "deep_dive_summary": "从「{parent}」这一章展开，深入讲一个主题。",
        "sources_partly": "这些资料太长，没有全部读完，用的是从头到尾均匀选取的部分：{names}。",
        "sources_unread": "这些资料没能读出来，书里没有用到：{names}。",
        "sources_beside": "知识库里有 {count} 份文件没有通读：{names}。",
        "sources_skimmed": "规划章节时，这些内容只看了标题，没有通读：{names}。",
        "sources_left_out": "资料里的这些页没有放进任何一章：{names}。",
        "sources_pictures": "资料里有 {count} 处图、表格或公式没有看过原样，书中相关的内容只依据文字。",
        "comma": "、",
    },
}


def overview_copy(language: str | None) -> dict[str, Any]:
    """Copy for *language*, falling back to English (then to the base tag).

    ``zh-tw`` finds no exact entry, tries ``zh``, and only then falls back —
    matching how the prompt layer resolves language tags.
    """
    code = (language or "en").strip().lower()
    return _COPY.get(code) or _COPY.get(code.split("-", 1)[0]) or _COPY["en"]


def missing_languages(supported: list[str]) -> list[str]:
    """Which of *supported* still render the Overview page in English.

    Not a failure — the page stays readable — but a book generated in a
    language listed here has an English front page in front of prose that is
    not English. Used by tests to keep the gap honest and countable.
    """
    return [
        code
        for code in supported
        if code.strip().lower() not in _COPY and code.strip().lower().split("-", 1)[0] not in _COPY
    ]


__all__ = ["REQUIRED_KEYS", "missing_languages", "overview_copy"]
