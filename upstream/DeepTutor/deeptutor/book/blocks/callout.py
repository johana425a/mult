"""Callout block – key idea / common pitfall / summary highlight.

Prompts live in ``deeptutor/book/prompts/{en,zh}/callout.yaml``.
"""

from __future__ import annotations

from typing import Any

from ..fixed_words import fixed_words
from ..models import BlockType, SourceAnchor
from ._llm_writer import llm_prose
from ._prompts import get_book_prompt, load_book_prompts
from ._rag_helpers import SHORT_TOKENS, came_from, optional_rag_lookup, told
from .base import BlockContext, BlockGenerator, GenerationFailure


class CalloutGenerator(BlockGenerator):
    block_type = BlockType.CALLOUT

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        params = ctx.block.params
        variant = str(params.get("variant") or "key_idea")
        labels = fixed_words(ctx.language)["callout"]
        label = labels.get(variant, labels["key_idea"])

        chapter_title = params.get("chapter_title", ctx.chapter.title)
        chapter_summary = params.get("chapter_summary", ctx.chapter.summary)
        objectives = params.get("objectives") or ctx.chapter.learning_objectives

        prompts = load_book_prompts("callout", ctx.language)
        none_label = "(无)" if ctx.language == "zh" else "(none)"
        user_prompt = get_book_prompt(prompts, "user_template").format(
            chapter_title=chapter_title,
            chapter_summary=chapter_summary or none_label,
            objectives_inline="; ".join(objectives) or none_label,
            variant=variant,
            label=label,
        )
        found = await optional_rag_lookup(query=ctx.about, ctx=ctx, room=SHORT_TOKENS)
        body = await llm_prose(
            user_prompt=ctx.request(user_prompt, told=told(found, ctx.language)),
            system_prompt=get_book_prompt(prompts, "system"),
            max_tokens=250,
            temperature=0.5,
            language=ctx.language,
        )
        if not body.strip():
            raise GenerationFailure("LLM returned no visible callout content.")
        return (
            {"variant": variant, "label": label, "body": body},
            came_from(ctx, [found]),
            {"used_rag": found.used},
        )


__all__ = ["CalloutGenerator"]
