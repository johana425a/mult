"""
Section block generator
=======================

The long-form text of a chapter. One that fits into a single reply is written as one
text. A longer one takes two passes:

1. **Outline pass** — single LLM call returns a JSON ``{intro, subsections,
   key_takeaway}`` plan. ``subsections`` is a list of
   ``{heading, role, focus, target_words}`` items. It sees the notes on the
   pages of the chapter and the passages about the focus of the section.
2. **Fill pass** — every subsection looks up its own passages in the sources. Those
   that explain something are written in parallel, each with the list of the others. A
   text that runs on, such as a story, is written in its order (ADR 0109).

The targets of the parts add up to the length of the section, and where the learner
said how long a chapter is to be, what was written is counted.

The final payload combines intro + filled subsections + key takeaway, ready
for ``SectionBlock.tsx`` on the frontend (see Phase 4.d).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from deeptutor.services.prompt.language import is_chinese
from deeptutor.utils.model_replies import first_value, passage, whole_number, words

from ..fixed_words import fixed_words
from ..lengths import Length, in_unit, kept_to, length_of, longest_in_one_go
from ..models import BlockType, SourceAnchor
from ._llm_writer import llm_json, llm_prose
from ._prompts import get_book_prompt, load_book_prompts
from ._rag_helpers import (
    SHORT_TOKENS,
    RagLookup,
    came_from,
    noted,
    optional_rag_lookup,
    told,
)
from .base import BlockContext, BlockGenerator, GenerationFailure
from .text import FIRST_LINE_HEADING, letters_only, token_budget, write_text

logger = logging.getLogger(__name__)

#: What a part gets when the plan does not say, as its share of the section.
_DEFAULT_SUBSECTION_WORDS = 320


def _none_label(language: str) -> str:
    return "(无)" if is_chinese(language) else "(none)"


# ─────────────────────────────────────────────────────────────────────────────
# Generator
# ─────────────────────────────────────────────────────────────────────────────


class SectionGenerator(BlockGenerator):
    block_type = BlockType.SECTION

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        params = ctx.block.params
        focus = str(
            params.get("focus")
            or params.get("topic")
            or params.get("chapter_title", ctx.chapter.title)
        )
        role = str(params.get("role") or "core")
        length = ctx.wanted or _about(params.get("target_words"), ctx.language)

        found = await optional_rag_lookup(query=ctx.about, ctx=ctx)
        outline = _as_one(focus, role, length)
        if length.goal > longest_in_one_go(ctx.language, runs_on=ctx.runs_on):
            outline = await self._make_outline(
                ctx=ctx, focus_topic=focus, section_role=role, length=length, found=found
            )
        parts = outline["subsections"]
        looked_up = [found]
        failed = 0
        if len(parts) == 1:
            bodies = [await write_text(ctx, role=role, length=length, found=found)]
        elif ctx.runs_on:
            bodies, looked_up = await self._one_after_another(ctx, parts, length)
        else:
            bodies, looked_up, failed = await self._side_by_side(ctx, focus, outline, length)
        if not any(bodies):
            raise GenerationFailure("LLM returned no visible section content.")

        payload = {
            "format": "section",
            "intro": outline["intro"],
            "subsections": [{**part, "body": body} for part, body in zip(parts, bodies)],
            "key_takeaway": outline["key_takeaway"],
            "focus": focus,
            "role": role,
        }
        metadata = {
            "subsection_count": len(parts),
            "unwritten_subsections": failed,
            "outline_target_words": length.goal,
            "length": sum(
                length_of(text, ctx.language)
                for text in (outline["intro"], *bodies, outline["key_takeaway"])
            ),
            "used_rag": any(row.used for row in looked_up),
            "kb": ctx.primary_kb,
        }
        return payload, came_from(ctx, looked_up), metadata

    # ------------------------------------------------------------------ #
    # Pass 1
    # ------------------------------------------------------------------ #

    async def _make_outline(
        self,
        *,
        ctx: BlockContext,
        focus_topic: str,
        section_role: str,
        length: Length,
        found: RagLookup,
    ) -> dict[str, Any]:
        """The parts of the section, whose targets add up to its *length*."""
        params = ctx.block.params
        prompts = load_book_prompts("section", ctx.language)
        none_label = _none_label(ctx.language)
        objectives: list[str] = params.get("objectives") or ctx.chapter.learning_objectives or []
        notes = await noted(
            ctx.sources, about=focus_topic, room=SHORT_TOKENS, language=ctx.language
        )
        user_prompt = get_book_prompt(prompts, "outline_user").format(
            chapter_title=params.get("chapter_title", ctx.chapter.title),
            chapter_summary=params.get("chapter_summary", ctx.chapter.summary) or none_label,
            objectives_block="\n".join(f"- {o}" for o in objectives) or none_label,
            focus_topic=focus_topic,
            section_role=section_role,
            length=_about_goal(length).told(ctx.language),
        )
        if ctx.runs_on:
            user_prompt += "\n" + get_book_prompt(prompts, "outline_running")
        material = ctx.wishes() + notes + told(found, ctx.language) + ctx.page_plan()
        try:
            payload = await llm_json(
                user_prompt=material + user_prompt,
                system_prompt=get_book_prompt(prompts, "outline_system"),
                max_tokens=900,
                temperature=0.4,
                language=ctx.language,
                expected_key="subsections",
                reasoning_effort="none",
            )
        except Exception as exc:
            logger.warning(f"SectionGenerator outline LLM failed: {exc}")
            payload = None

        outline = _read_outline(payload, runs_on=ctx.runs_on)
        if outline is None:
            # Without a usable plan the section is still worth reading.
            return _as_one(focus_topic, section_role, length)
        # The first and the last line are read as well.
        around = f"{outline['intro']}\n\n{outline['key_takeaway']}"
        _share_out(outline["subsections"], length.goal - length_of(around, ctx.language))
        return outline

    # ------------------------------------------------------------------ #
    # Pass 2
    # ------------------------------------------------------------------ #

    async def _one_after_another(
        self, ctx: BlockContext, parts: list[dict[str, Any]], length: Length
    ) -> tuple[list[str], list[RagLookup]]:
        """The parts of a text that runs on: each one goes on where the last one stopped."""
        bodies: list[str] = []
        looked_up: list[RagLookup] = []
        for part in parts:
            found = await optional_rag_lookup(query=part["focus"] or part["heading"], ctx=ctx)
            body = await write_text(
                ctx,
                role=part["role"],
                length=length.share(part["target_words"]),
                found=found,
                written=bodies,
                stretch=_parts_block(parts, part),
            )
            if not body:
                # A story with a hole in it is worse than one that is written again.
                raise GenerationFailure("LLM returned no visible text for a part of the section.")
            bodies.append(body)
            looked_up.append(found)
        return bodies, looked_up

    async def _side_by_side(
        self, ctx: BlockContext, focus: str, outline: dict[str, Any], length: Length
    ) -> tuple[list[str], list[RagLookup], int]:
        """The parts of an explanation, and how many of them could not be written."""
        parts = outline["subsections"]
        written = await asyncio.gather(
            *(
                self._fill_subsection(
                    ctx=ctx, section_focus=focus, outline=outline, sub=part, length=length
                )
                for part in parts
            ),
            return_exceptions=True,
        )
        failures = [part for part in written if isinstance(part, BaseException)]
        for failure in failures:
            if not isinstance(failure, Exception):
                raise failure
        if len(failures) * 2 > len(written):
            raise failures[0]
        # One part that could not be written does not cost the reader the others.
        bodies = [
            f"### {part['heading']}\n\n*{fixed_words(ctx.language)['unwritten']}*"
            if isinstance(row, Exception)
            else row[0]
            for part, row in zip(parts, written)
        ]
        looked_up = [row[1] for row in written if not isinstance(row, Exception)]
        return bodies, looked_up, len(failures)

    async def _fill_subsection(
        self,
        *,
        ctx: BlockContext,
        section_focus: str,
        outline: dict[str, Any],
        sub: dict[str, Any],
        length: Length,
    ) -> tuple[str, RagLookup]:
        heading, focus = sub["heading"], sub["focus"]
        own = length.share(sub["target_words"])

        found = await optional_rag_lookup(query=f"{heading} {focus or section_focus}", ctx=ctx)

        prompts = load_book_prompts("section", ctx.language)
        none_label = _none_label(ctx.language)
        same_as_heading = "(同标题)" if is_chinese(ctx.language) else "(same as heading)"
        request = (
            ctx.wishes()
            + told(found, ctx.language)
            + get_book_prompt(prompts, "subsection_user").format(
                chapter_title=ctx.block.params.get("chapter_title", ctx.chapter.title),
                section_focus=section_focus,
                outline_intro=outline["intro"] or none_label,
                parts_block=_parts_block(outline["subsections"], sub),
                heading=heading,
                role=sub["role"],
                focus=focus or same_as_heading,
                length=own.told(ctx.language),
            )
        )

        async def ask(user_prompt: str) -> str:
            body = await llm_prose(
                user_prompt=user_prompt,
                system_prompt=get_book_prompt(prompts, "subsection_system"),
                max_tokens=token_budget(own.goal, ctx.language),
                temperature=0.5,
                language=ctx.language,
            )
            return _with_heading(body.strip(), heading)

        async def again(text: str, count: int) -> str:
            return await ask(request + ctx.brief.again(text, count, own))

        try:
            body = await ask(request)
        except Exception as exc:
            logger.warning(f"SectionGenerator subsection LLM failed: {exc}")
            raise GenerationFailure(f"subsection could not be written: {exc}") from exc
        if not body:
            raise GenerationFailure("LLM returned no visible subsection content.")
        if ctx.wanted:
            body = await kept_to(own, body, ctx.language, again)
        return body, found


def _about(words_wanted: Any, language: str) -> Length:
    """The length of a section in the words of a template or of the planner."""
    target = in_unit(whole_number(words_wanted, 1800, 120, 6000), language)
    return Length(target, target)


def _about_goal(length: Length) -> Length:
    """One number for the planner of the parts, which has to share it out."""
    return Length(length.goal, length.goal)


def _as_one(focus: str, role: str, length: Length) -> dict[str, Any]:
    """The plan of a section that is written in one go."""
    only = {"heading": "", "role": role, "focus": focus, "target_words": length.goal}
    return {"intro": "", "subsections": [only], "key_takeaway": ""}


def _read_outline(payload: Any, *, runs_on: bool) -> dict[str, Any] | None:
    items = payload.get("subsections") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return None
    parts: list[dict[str, Any]] = []
    for item in items[:6]:
        if not isinstance(item, dict):
            item = {"heading": item}
        heading = words(first_value(item, ("heading", "title", "name", "标题")), 80)
        heading = heading.lstrip("# ").strip() or heading
        focus = words(first_value(item, ("focus", "summary", "聚焦点")), 240)
        if not heading and not (runs_on and focus):
            continue
        parts.append(
            {
                "heading": "" if runs_on else heading,
                "role": str(item.get("role") or "core").strip().lower(),
                "focus": focus or heading,
                "target_words": whole_number(
                    item.get("target_words"), _DEFAULT_SUBSECTION_WORDS, 40, 6000
                ),
            }
        )
    if len(parts) < 2:
        return None
    return {
        "intro": "" if runs_on else passage(payload.get("intro"), 600),
        "subsections": parts,
        "key_takeaway": "" if runs_on else words(payload.get("key_takeaway"), 400),
    }


def _share_out(parts: list[dict[str, Any]], goal: int) -> None:
    """Make the targets of *parts* add up to *goal*. Models do not add."""
    whole = sum(part["target_words"] for part in parts)
    for part in parts:
        part["target_words"] = max(1, round(goal * part["target_words"] / whole))


def _parts_block(parts: list[dict[str, Any]], own: dict[str, Any]) -> str:
    """All parts of a section in their order, with the one to write now marked."""
    return "\n".join(
        f"{'→' if part is own else '-'} "
        + ": ".join(dict.fromkeys(filter(None, (part["heading"], part["focus"]))))
        for part in parts
    )


def _with_heading(body: str, heading: str) -> str:
    """*body* below its own heading, at the one level a section uses.

    Models open with "# 米氏方程" or "**米氏方程**" as often as with "###". The
    page then showed the heading twice, once as large as the chapter's title.
    """
    match = FIRST_LINE_HEADING.match(body)
    if match:
        first = (match["marked"] or match["bold"]).strip()
        rest = body[match.end() :].strip()
        if match["marked"] or letters_only(first) == letters_only(heading):
            return f"### {first}\n\n{rest}" if rest else ""
    return f"### {heading}\n\n{body}" if body else ""


__all__ = ["SectionGenerator"]
