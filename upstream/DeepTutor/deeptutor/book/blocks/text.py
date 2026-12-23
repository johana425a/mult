"""Text block generator – Markdown body.

Also exposes :func:`generate_bridge_text` so the compiler can attach a short
1-2 sentence transition to *any* block's payload (not as a separate block).

Prompts live in ``deeptutor/book/prompts/{en,zh}/text.yaml``.
"""

from __future__ import annotations

from collections.abc import Sequence
import re
from typing import Any

from deeptutor.services.prompt.language import is_chinese

from ..lengths import Length, counts_characters, in_unit, kept_to, length_of
from ..models import BlockType, SourceAnchor
from ._llm_writer import llm_prose
from ._prompts import get_book_prompt, load_book_prompts
from ._rag_helpers import RagLookup, came_from, optional_rag_lookup, told
from .base import BlockContext, BlockGenerator, GenerationFailure

_NONE_LABEL = {"zh": "(无)", "en": "(none)"}

#: The first line of a text where it is a heading, as models write them.
FIRST_LINE_HEADING = re.compile(
    r"\A(?:#{1,6}[ \t]*(?P<marked>[^\n]+?)[ \t]*#*|\*\*(?P<bold>[^*\n]+)\*\*)[ \t]*(?:\n|\Z)"
)


def _format_objectives(objectives: list[str]) -> str:
    return "\n".join(f"- {o}" for o in objectives) or "(none)"


def _none_label(language: str) -> str:
    return _NONE_LABEL.get(language, _NONE_LABEL["en"])


def token_budget(length: int, language: str) -> int:
    """Output room for a text of *length*, with something to spare."""
    return min(8000, max(1400, round(length * (2.0 if counts_characters(language) else 2.4))))


def letters_only(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _without_heading(body: str, *shown: str) -> str:
    """*body* without a first line that repeats a heading the page shows above it."""
    match = FIRST_LINE_HEADING.match(body)
    if not match or letters_only(match["marked"] or match["bold"]) not in map(letters_only, shown):
        return body
    return body[match.end() :].strip()


async def write_text(
    ctx: BlockContext,
    *,
    role: str,
    length: Length,
    found: RagLookup,
    written: Sequence[str] = (),
    stretch: str = "",
) -> str:
    """One finished text without a plan of its parts, about as long as *length* says.

    A long text that runs on is written in stretches: *stretch* lists them with the
    one to write now, and *written* are those that are done.
    """
    params = ctx.block.params
    title = params.get("chapter_title", ctx.chapter.title)
    chapter_summary = params.get("chapter_summary", ctx.chapter.summary)
    objectives: list[str] = params.get("objectives") or ctx.chapter.learning_objectives
    prompts = load_book_prompts("text", ctx.language)
    task = ctx.page_plan()
    if ctx.runs_on:
        task += ctx.brief.story_around(ctx.page, ctx.block, written)
    task += get_book_prompt(prompts, "user_template").format(
        chapter_title=title,
        chapter_summary=chapter_summary or _none_label(ctx.language),
        objectives_block=_format_objectives(objectives),
        role=role,
        length=length.told(ctx.language),
    )
    if stretch:
        task += "\n" + get_book_prompt(prompts, "stretch").format(parts_block=stretch)
    if ctx.runs_on:
        task += "\n" + get_book_prompt(prompts, "running_text")
    request = ctx.request(task, told=told(found, ctx.language))

    async def ask(user_prompt: str) -> str:
        body = await llm_prose(
            user_prompt=user_prompt,
            system_prompt=get_book_prompt(prompts, "system"),
            max_tokens=token_budget(length.most or length.goal, ctx.language),
            temperature=0.45,
            language=ctx.language,
        )
        return _without_heading(body.strip(), title, ctx.block.title)

    async def again(text: str, count: int) -> str:
        return await ask(request + ctx.brief.again(text, count, length))

    body = await ask(request)
    return await kept_to(length, body, ctx.language, again) if ctx.wanted and body else body


class TextGenerator(BlockGenerator):
    block_type = BlockType.TEXT

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        role: str = str(ctx.block.params.get("role") or "explanation")
        found = await optional_rag_lookup(query=ctx.about, ctx=ctx)
        body = await write_text(
            ctx,
            role=role,
            length=ctx.wanted or _usual_length(ctx.language),
            found=found,
        )
        if not body:
            raise GenerationFailure("LLM returned no visible text content.")

        return (
            {
                "format": "markdown",
                "body": body,
                "role": role,
            },
            came_from(ctx, [found]),
            {
                "used_rag": found.used,
                "kb": ctx.primary_kb,
                "length": length_of(body, ctx.language),
            },
        )


def _usual_length(language: str) -> Length:
    """A short text where the learner has not said how long it is to be."""
    least, most = (200, 400) if is_chinese(language) else (150, 300)
    return Length(in_unit(least, language), in_unit(most, language))


async def generate_bridge_text(
    *,
    chapter_title: str,
    previous_block_summary: str,
    next_block_hint: str,
    language: str,
) -> str:
    """Produce 1-2 short Markdown sentences that bridge two adjacent blocks.

    Used by :class:`deeptutor.book.compiler.BookCompiler` to attach a plain
    transition paragraph onto a target block's ``payload['bridge_text']``,
    instead of materialising a dedicated bridge block.
    """
    prompts = load_book_prompts("text", language)
    none_label = _none_label(language)
    user_prompt = get_book_prompt(prompts, "bridge_user_template").format(
        chapter_title=chapter_title,
        previous_block_summary=previous_block_summary or none_label,
        next_block_hint=next_block_hint or none_label,
    )
    body = await llm_prose(
        user_prompt=user_prompt,
        system_prompt=get_book_prompt(prompts, "bridge_system"),
        max_tokens=300,
        temperature=0.5,
        language=language,
    )
    return body.strip()


__all__ = [
    "FIRST_LINE_HEADING",
    "TextGenerator",
    "generate_bridge_text",
    "letters_only",
    "token_budget",
    "write_text",
]
