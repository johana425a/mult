"""Timeline block – LLM-generated chronological events list.

Phase 2 implementation. Returns a structured list of events the frontend
renders as a vertical timeline.

Prompts live in ``deeptutor/book/prompts/{en,zh}/timeline.yaml``.
"""

from __future__ import annotations

from typing import Any

from deeptutor.utils.model_replies import first_value, passage, words

from ..models import BlockType, SourceAnchor
from ._llm_writer import llm_json, metadata_of
from ._prompts import get_book_prompt, load_book_prompts
from ._rag_helpers import SHORT_TOKENS, came_from, optional_rag_lookup, told
from .base import BlockContext, BlockGenerator, GenerationFailure

_DATE = ("date", "time", "year", "when", "period", "日期", "时间", "年份")
_TITLE = ("title", "event", "name", "headline", "标题", "事件")
_DESCRIPTION = ("description", "detail", "details", "summary", "text", "significance", "说明", "描述")


def read_event(item: Any) -> dict[str, str] | None:
    if isinstance(item, str):
        return {"date": "", "title": words(item, 160), "description": ""} if item.strip() else None
    if not isinstance(item, dict):
        return None
    title = words(first_value(item, _TITLE), 160)
    description = passage(first_value(item, _DESCRIPTION), 600)
    if not title and not description:
        return None
    return {"date": words(first_value(item, _DATE), 80), "title": title, "description": description}


class TimelineGenerator(BlockGenerator):
    block_type = BlockType.TIMELINE

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        params = ctx.block.params
        chapter_title = params.get("chapter_title", ctx.chapter.title)
        chapter_summary = params.get("chapter_summary", ctx.chapter.summary)

        prompts = load_book_prompts("timeline", ctx.language)
        none_label = "(无)" if ctx.language == "zh" else "(none)"
        user_prompt = get_book_prompt(prompts, "user_template").format(
            chapter_title=chapter_title,
            chapter_summary=chapter_summary or none_label,
        )
        found = await optional_rag_lookup(query=ctx.about, ctx=ctx, room=SHORT_TOKENS)
        data = await llm_json(
            user_prompt=told(found, ctx.language) + user_prompt + ctx.emphasis(),
            system_prompt=get_book_prompt(prompts, "system"),
            max_tokens=800,
            temperature=0.4,
            language=ctx.language,
            expected_key="events",
            reasoning_effort="none",
        )
        events_raw = data.get("events") if isinstance(data, dict) else None
        rows = events_raw if isinstance(events_raw, list) else []
        events = [event for event in map(read_event, rows) if event][:8]
        if not events:
            raise GenerationFailure("LLM did not return any timeline events.")
        return (
            {"events": events},
            came_from(ctx, [found]),
            {**metadata_of(data), "used_rag": found.used},
        )


__all__ = ["TimelineGenerator"]
