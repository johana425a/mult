"""
Section block generator
=======================

Long-form section block (1500-2500 words) introduced in BookEngine v2.

Generation is a *two-pass* pipeline:

1. **Outline pass** — single LLM call returns a JSON ``{intro, subsections,
   key_takeaway}`` plan. ``subsections`` is a list of
   ``{heading, role, focus, target_words}`` items. The pass is grounded by
   ``ExplorationReport`` chunks (no extra RAG round-trip when chunks are
   already cached).
2. **Fill pass** — every subsection is materialised in parallel with
   ``asyncio.gather`` using ``llm_text``. Each subsection LLM call sees only
   its own slot prompt + the relevant local chunks.

The final payload combines intro + filled subsections + key takeaway, ready
for ``SectionBlock.tsx`` on the frontend (see Phase 4.d).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from deeptutor.utils.model_replies import first_value, passage, whole_number, words

from ..evidence import excerpt_of
from ..models import BlockType, SourceAnchor, SourceChunk
from ._llm_writer import llm_json, llm_prose
from ._prompts import get_book_prompt, load_book_prompts
from ._rag_helpers import optional_rag_lookup
from .base import BlockContext, BlockGenerator, GenerationFailure, overlapping_chunks

logger = logging.getLogger(__name__)


def _subsection_token_budget(target_words: int) -> int:
    """Token ceiling that actually fits *target_words*.

    A flat cap silently truncated the deeper settings: asking for 1.6x the prose
    and leaving the ceiling at 1200 tokens produced a section that stops
    mid-sentence. Budget generously — the model stops when it is done, so a
    high ceiling costs nothing on shorter sections, while too low a one is
    unrecoverable. CJK needs more tokens per word than English, hence the
    deliberately loose ratio.
    """
    words = max(1, int(target_words or 0))
    return max(1200, min(8000, int(words * 3.0) + 400))


_DEFAULT_SUBSECTION_WORDS = 320


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def _none_label(language: str) -> str:
    return "(无)" if language == "zh" else "(none)"


# ─────────────────────────────────────────────────────────────────────────────
# Generator
# ─────────────────────────────────────────────────────────────────────────────


class SectionGenerator(BlockGenerator):
    block_type = BlockType.SECTION

    async def _generate(
        self, ctx: BlockContext
    ) -> tuple[dict[str, Any], list[SourceAnchor], dict[str, Any]]:
        params = ctx.block.params
        chapter_title = params.get("chapter_title", ctx.chapter.title)
        chapter_summary = params.get("chapter_summary", ctx.chapter.summary)
        objectives: list[str] = params.get("objectives") or ctx.chapter.learning_objectives or []
        focus_topic: str = str(params.get("focus") or params.get("topic") or chapter_title)
        section_role: str = str(params.get("role") or "core")
        target_words: int = whole_number(params.get("target_words"), 1800, 120, 6000)

        # Pull local evidence first; fall back to a single live RAG call only
        # when the cached sweep returned nothing.
        rag = await optional_rag_lookup(
            query=f"{chapter_title}: {focus_topic}",
            ctx=ctx,
        )

        # ── Pass 1: outline ───────────────────────────────────────────
        outline = await self._make_outline(
            ctx=ctx,
            chapter_title=chapter_title,
            chapter_summary=chapter_summary,
            objectives=objectives,
            focus_topic=focus_topic,
            section_role=section_role,
            target_words=target_words,
            rag_context=rag.text,
        )
        if not outline.get("subsections"):
            raise GenerationFailure("SectionArchitect produced no subsections in outline pass.")

        # ── Pass 2: fill subsections in parallel ─────────────────────
        relevant_chunks: list[SourceChunk] = []
        try:
            relevant_chunks = ctx.relevant_chunks(focus_topic, limit=8)
        except Exception:  # noqa: BLE001
            relevant_chunks = []

        subs = outline["subsections"]
        coros = [
            self._fill_subsection(
                ctx=ctx,
                chapter_title=chapter_title,
                section_focus=focus_topic,
                outline_intro=outline.get("intro", ""),
                sub=sub,
                chunks=relevant_chunks,
            )
            for sub in subs
        ]
        bodies = await asyncio.gather(*coros, return_exceptions=True)
        failures = [body for body in bodies if isinstance(body, BaseException)]
        for failure in failures:
            if not isinstance(failure, Exception):
                raise failure
        if len(failures) * 2 > len(bodies):
            raise failures[0]
        # One part that could not be written does not cost the reader the others.
        bodies = [
            _unwritten(sub["heading"], ctx.language) if isinstance(body, Exception) else body
            for sub, body in zip(subs, bodies)
        ]

        filled: list[dict[str, Any]] = []
        for sub, body in zip(subs, bodies):
            filled.append(
                {
                    "heading": sub.get("heading") or "",
                    "role": sub.get("role") or "core",
                    "focus": sub.get("focus") or "",
                    "body": body or "",
                    "target_words": sub.get("target_words") or _DEFAULT_SUBSECTION_WORDS,
                }
            )

        payload = {
            "format": "section",
            "intro": outline.get("intro") or "",
            "subsections": filled,
            "key_takeaway": outline.get("key_takeaway") or "",
            "focus": focus_topic,
            "role": section_role,
        }

        anchors = list(rag.anchors)
        # Add anchors for any per-subsection chunks not yet covered.
        seen_refs = {(a.kind, a.ref) for a in anchors}
        for ch in relevant_chunks:
            key = (ch.source or "kb", str(ch.ref or ch.chunk_id or ""))
            if key in seen_refs:
                continue
            seen_refs.add(key)
            anchors.append(
                SourceAnchor(
                    kind=ch.source or "kb",
                    kb_name=str(ch.kb_name or ctx.primary_kb or "")[:120],
                    ref=str(ch.ref or ch.chunk_id or "")[:200],
                    snippet=excerpt_of(ch, limit=300, query=focus_topic),
                )
            )

        metadata = {
            "subsection_count": len(filled),
            "unwritten_subsections": len(failures),
            "outline_target_words": target_words,
            "used_rag": rag.used,
            "kb": ctx.primary_kb,
        }
        return payload, anchors[:8], metadata

    # ------------------------------------------------------------------ #
    # Pass 1
    # ------------------------------------------------------------------ #

    async def _make_outline(
        self,
        *,
        ctx: BlockContext,
        chapter_title: str,
        chapter_summary: str,
        objectives: list[str],
        focus_topic: str,
        section_role: str,
        target_words: int,
        rag_context: str,
    ) -> dict[str, Any]:
        prompts = load_book_prompts("section", ctx.language)
        none_label = _none_label(ctx.language)
        obj_block = "\n".join(f"- {o}" for o in objectives) or none_label
        rag_section = (
            f"\n[Relevant source evidence]\n{_clip(rag_context, 3600)}\n" if rag_context else ""
        )
        user_prompt = get_book_prompt(prompts, "outline_user").format(
            chapter_title=chapter_title,
            chapter_summary=chapter_summary or none_label,
            objectives_block=obj_block,
            focus_topic=focus_topic,
            section_role=section_role,
            target_words=target_words,
            rag_section=rag_section,
        )
        try:
            payload = await llm_json(
                user_prompt=user_prompt,
                system_prompt=get_book_prompt(prompts, "outline_system"),
                max_tokens=900,
                temperature=0.4,
                language=ctx.language,
                expected_key="subsections",
                reasoning_effort="none",
            )
        except Exception as exc:
            logger.warning(f"SectionGenerator outline LLM failed: {exc}")
            return _fallback_outline(focus_topic, objectives, target_words, ctx.language)

        if not isinstance(payload, dict):
            return _fallback_outline(focus_topic, objectives, target_words, ctx.language)

        subs_raw = payload.get("subsections")
        if not isinstance(subs_raw, list) or not subs_raw:
            return _fallback_outline(focus_topic, objectives, target_words, ctx.language)

        subs: list[dict[str, Any]] = []
        for item in subs_raw[:6]:
            if not isinstance(item, dict):
                item = {"heading": item}
            heading = words(first_value(item, ("heading", "title", "name", "标题")), 80)
            if not heading:
                continue
            subs.append(
                {
                    "heading": heading.lstrip("# ").strip() or heading,
                    "role": str(item.get("role") or "core").strip().lower(),
                    "focus": words(first_value(item, ("focus", "summary", "聚焦点")), 240),
                    "target_words": whole_number(
                        item.get("target_words"), _DEFAULT_SUBSECTION_WORDS, 160, 520
                    ),
                }
            )
        if not subs:
            return _fallback_outline(focus_topic, objectives, target_words, ctx.language)

        return {
            "intro": passage(payload.get("intro"), 600),
            "subsections": subs,
            "key_takeaway": words(payload.get("key_takeaway"), 400),
        }

    # ------------------------------------------------------------------ #
    # Pass 2
    # ------------------------------------------------------------------ #

    async def _fill_subsection(
        self,
        *,
        ctx: BlockContext,
        chapter_title: str,
        section_focus: str,
        outline_intro: str,
        sub: dict[str, Any],
        chunks: list[SourceChunk],
    ) -> str:
        heading = sub.get("heading") or ""
        role = sub.get("role") or "core"
        focus = sub.get("focus") or ""
        target_words = int(sub.get("target_words") or _DEFAULT_SUBSECTION_WORDS)

        # Pick chunks whose query / text overlaps the heading or focus.
        slice_chunks: list[SourceChunk] = (
            overlapping_chunks(chunks, f"{heading} {focus}", limit=3) or chunks[:2]
        )

        evidence_block = ""
        if slice_chunks:
            evidence_block = "\n".join(
                f"- {excerpt_of(c, limit=900, query=f'{heading} {focus}')}" for c in slice_chunks
            )

        prompts = load_book_prompts("section", ctx.language)
        none_label = _none_label(ctx.language)
        same_as_heading = "(同标题)" if ctx.language == "zh" else "(same as heading)"
        evidence_section = f"\nReference evidence:\n{evidence_block}\n" if evidence_block else ""
        user_prompt = get_book_prompt(prompts, "subsection_user").format(
            chapter_title=chapter_title,
            section_focus=section_focus,
            outline_intro=outline_intro or none_label,
            heading=heading,
            role=role,
            focus=focus or same_as_heading,
            target_words=target_words,
            evidence_section=evidence_section,
        )
        try:
            body = await llm_prose(
                user_prompt=user_prompt,
                system_prompt=get_book_prompt(prompts, "subsection_system"),
                max_tokens=_subsection_token_budget(target_words),
                temperature=0.5,
                language=ctx.language,
            )
        except Exception as exc:
            logger.warning(f"SectionGenerator subsection LLM failed: {exc}")
            raise GenerationFailure(f"subsection could not be written: {exc}") from exc
        body = _with_heading(body.strip(), heading)
        if not body:
            raise GenerationFailure("LLM returned no visible subsection content.")
        return body


_FIRST_LINE_HEADING = re.compile(
    r"\A(?:#{1,6}[ \t]*(?P<marked>[^\n]+?)[ \t]*#*|\*\*(?P<bold>[^*\n]+)\*\*)[ \t]*(?:\n|\Z)"
)


def _with_heading(body: str, heading: str) -> str:
    """*body* below its own heading, at the one level a section uses.

    Models open with "# 米氏方程" or "**米氏方程**" as often as with "###". The
    page then showed the heading twice, once as large as the chapter's title.
    """
    match = _FIRST_LINE_HEADING.match(body)
    if match:
        first = (match["marked"] or match["bold"]).strip()
        rest = body[match.end() :].strip()
        if match["marked"] or _letters_only(first) == _letters_only(heading):
            return f"### {first}\n\n{rest}" if rest else ""
    return f"### {heading}\n\n{body}" if body else ""


def _letters_only(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _unwritten(heading: str, language: str) -> str:
    note = (
        "这一小节这次没有写成。重新生成这一块就能补上。"
        if str(language or "").lower().startswith("zh")
        else "This part could not be written this time. Regenerate the block to add it."
    )
    return f"### {heading}\n\n*{note}*"


# ─────────────────────────────────────────────────────────────────────────────
# Fallback outline when the LLM call fails
# ─────────────────────────────────────────────────────────────────────────────


def _fallback_outline(
    focus_topic: str,
    objectives: list[str],
    target_words: int,
    language: str,
) -> dict[str, Any]:
    if language == "zh":
        roles = [
            ("核心定义", "core"),
            ("典型例子", "example"),
            ("应用 / 比较", "application"),
        ]
        intro = f"本节围绕“{focus_topic}”展开。"
        takeaway = "记住核心定义，并能在例子中识别其应用。"
    else:
        roles = [
            ("Core idea", "core"),
            ("Worked example", "example"),
            ("Applications & contrasts", "application"),
        ]
        intro = f"This section unpacks **{focus_topic}** in three steps."
        takeaway = "Hold on to the definition, then recognise it in real cases."

    per = max(220, target_words // len(roles))
    subs = [
        {
            "heading": h,
            "role": r,
            "focus": (objectives[i] if i < len(objectives) else focus_topic),
            "target_words": per,
        }
        for i, (h, r) in enumerate(roles)
    ]
    return {
        "intro": intro,
        "subsections": subs,
        "key_takeaway": takeaway,
    }


__all__ = ["SectionGenerator"]
