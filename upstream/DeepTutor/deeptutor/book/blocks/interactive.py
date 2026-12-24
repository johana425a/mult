"""Interactive block – self-contained interactive HTML widget.

Wraps :class:`deeptutor.agents.visualize.pipeline.VisualizePipeline` with
``render_mode="html"``. The payload carries an HTML document the frontend
renders in an isolated iframe.

The draft is checked by the deterministic local ``validate_visualization``.
A page that fails it, mostly one that was cut off, is written once more; after
that ``GenerationFailure`` lets the book engine retry — better than baking a
placeholder page into the book.
"""

from __future__ import annotations

import logging
from typing import Any

from deeptutor.services.keypool import primary_api_key

from ..models import BlockType, SourceAnchor
from ._prompts import get_book_prompt, load_book_prompts
from ._rag_helpers import SHORT_TOKENS, came_from, optional_rag_lookup, told
from .base import BlockContext, BlockGenerator, GenerationFailure

logger = logging.getLogger(__name__)


class InteractiveGenerator(BlockGenerator):
    block_type = BlockType.INTERACTIVE

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        params = ctx.block.params
        chapter_title = params.get("chapter_title", ctx.chapter.title)
        chapter_summary = params.get("chapter_summary", ctx.chapter.summary)
        objectives = params.get("objectives") or ctx.chapter.learning_objectives
        focus = str(params.get("focus") or params.get("topic") or "")
        interaction = str(params.get("interaction") or "interactive")
        prompts = load_book_prompts("interactive", ctx.language)

        history_lines: list[str] = []
        if chapter_summary:
            history_lines.append(
                get_book_prompt(prompts, "context_summary")
                .strip()
                .format(chapter_summary=chapter_summary)
            )
        if objectives:
            history_lines.append(get_book_prompt(prompts, "context_objectives").strip())
            for obj in objectives:
                history_lines.append(f"- {obj}")
        found = await optional_rag_lookup(query=ctx.about, ctx=ctx, room=SHORT_TOKENS)
        history_context = (
            ctx.wishes(brief=True) + told(found, ctx.language) + "\n".join(history_lines)
        )

        focus_clause = (
            get_book_prompt(prompts, "focus_clause").rstrip().format(focus=focus) if focus else ""
        )
        user_input = (
            get_book_prompt(prompts, "brief")
            .strip()
            .format(
                interaction=interaction,
                chapter_title=chapter_title,
                focus_clause=focus_clause,
            )
        )

        try:
            from deeptutor.agents.visualize.pipeline import VisualizePipeline
            from deeptutor.services.llm.config import get_llm_config

            llm_config = get_llm_config()
            pipeline = VisualizePipeline(
                api_key=primary_api_key(llm_config.api_key),
                base_url=llm_config.base_url,
                api_version=llm_config.api_version,
                language=ctx.language,
            )
            analysis, review = await pipeline.draw(
                user_input=user_input,
                history_context=history_context,
                render_mode="html",
            )
        except Exception as exc:
            logger.warning(f"InteractiveGenerator failed: {exc}", exc_info=True)
            raise GenerationFailure(f"interactive generation failed: {exc}") from exc

        return (
            {
                "render_type": "html",
                "code": {"language": "html", "content": review.optimized_code},
                "caption": analysis.caption,
                "description": analysis.description,
                "chart_type": analysis.chart_type,
            },
            came_from(ctx, [found]),
            {
                "used_rag": found.used,
                "review_changed": review.changed,
                "review_notes": review.review_notes,
            },
        )


__all__ = ["InteractiveGenerator"]
