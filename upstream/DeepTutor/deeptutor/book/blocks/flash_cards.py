"""Flash-cards block – LLM-generated study cards.

Returns ``cards: [{front, back, hint}]`` ready for the frontend
``FlashCardsBlock`` component.

Prompts live in ``deeptutor/book/prompts/{en,zh}/flash_cards.yaml``.
"""

from __future__ import annotations

from typing import Any

from deeptutor.utils.model_replies import first_value, passage, whole_number

from ..models import BlockType, SourceAnchor
from ._llm_writer import llm_json, metadata_of
from ._prompts import get_book_prompt, load_book_prompts
from ._rag_helpers import SHORT_TOKENS, came_from, optional_rag_lookup, told
from .base import BlockContext, BlockGenerator, GenerationFailure

_FRONT = ("front", "question", "q", "term", "concept", "prompt", "title", "正面", "问题", "概念")
_BACK = ("back", "answer", "a", "definition", "explanation", "content", "背面", "答案", "解释")


def read_card(item: Any) -> dict[str, str] | None:
    """One card with two sides, in any of the forms models write them."""
    if isinstance(item, (list, tuple)) and len(item) >= 2:
        item = {"front": item[0], "back": item[1]}
    if not isinstance(item, dict):
        return None
    front = passage(first_value(item, _FRONT), 300)
    back = passage(first_value(item, _BACK), 600)
    if not (front or back) and len(item) == 1:
        # {"酶": "降低反应的活化能"}
        ((name, value),) = item.items()
        front, back = passage(name, 300), passage(value, 600)
    if not front or not back:
        return None
    return {"front": front, "back": back, "hint": passage(first_value(item, ("hint", "提示")), 200)}


class FlashCardsGenerator(BlockGenerator):
    block_type = BlockType.FLASH_CARDS

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        params = ctx.block.params
        chapter_title = params.get("chapter_title", ctx.chapter.title)
        chapter_summary = params.get("chapter_summary", ctx.chapter.summary)
        objectives = params.get("objectives") or ctx.chapter.learning_objectives
        count = whole_number(params.get("count"), 5, 3, 8)

        prompts = load_book_prompts("flash_cards", ctx.language)
        none_label = "(无)" if ctx.language == "zh" else "(none)"
        system_prompt = get_book_prompt(prompts, "system_template").format(count=count)
        user_prompt = get_book_prompt(prompts, "user_template").format(
            chapter_title=chapter_title,
            chapter_summary=chapter_summary or none_label,
            objectives_inline="; ".join(objectives) or none_label,
        )
        found = await optional_rag_lookup(query=ctx.about, ctx=ctx, room=SHORT_TOKENS)
        data = await llm_json(
            user_prompt=ctx.request(user_prompt, told=told(found, ctx.language)),
            system_prompt=system_prompt,
            max_tokens=900,
            temperature=0.4,
            language=ctx.language,
            expected_key="cards",
            reasoning_effort="none",
        )
        cards_raw = data.get("cards") if isinstance(data, dict) else None
        rows = cards_raw if isinstance(cards_raw, list) else []
        cards = [card for card in map(read_card, rows) if card][:count]
        if not cards:
            raise GenerationFailure("LLM did not return any flashcards.")
        return (
            {"cards": cards},
            came_from(ctx, [found]),
            {**metadata_of(data), "used_rag": found.used},
        )


__all__ = ["FlashCardsGenerator"]
