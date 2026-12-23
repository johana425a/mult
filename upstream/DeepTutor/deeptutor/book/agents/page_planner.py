"""
Section Architect (formerly PagePlanner)
========================================

Stage 3 of the BookEngine pipeline. Translate a ``Chapter`` into a concrete
ordered list of ``Block`` shells (type + params + dependencies) ready for the
``BookCompiler`` to fill in.

BookEngine v2 architecture
--------------------------

The architect runs in two layers:

1. **LLM layer (``SectionArchitect.plan_blocks_async``)** — best effort. Calls
   one LLM with the chapter spec and the notes on the pages of the materials that
   the chapter is written from. The LLM returns a JSON ``blocks`` list with
   ``type``, ``focus``, ``transition_in``, and free-form ``params``. We
   validate / clip / coerce, then return.

2. **Static layer (``SectionArchitect.plan_blocks``)** — always available.
   Deterministic templates keyed on ``ContentType`` that *already* include
   ``SECTION`` blocks for chapter-grade prose plus optional ``transition_in``
   strings that the compiler turns into a short ``payload['bridge_text']``
   on the target block. Used as fallback when the LLM call is disabled or
   fails.

The legacy class name ``PagePlanner`` is kept as an alias to avoid touching
every importer in the codebase.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from deeptutor.agents.math_animator.availability import manim_available
from deeptutor.utils.model_replies import first_value, passage, whole_number, words

from ..blocks._llm_writer import llm_json
from ..blocks._prompts import get_book_prompt, load_book_prompts
from ..blocks._rag_helpers import noted
from ..brief import BookBrief
from ..evidence import ChapterSources
from ..failures import model_failure
from ..lengths import Length, longest_in_one_go, says_a_number
from ..models import (
    Block,
    BlockStatus,
    BlockType,
    Chapter,
    ContentType,
    depth_scale,
)

logger = logging.getLogger(__name__)

#: What the notes on the pages of a chapter may take of the request.
_NOTES_TOKENS = 6_000

#: The plan of a dozen blocks, each with its title and all that it covers.
_PLAN_TOKENS = 4_000

#: What a block covers reaches its writer whole. Cut off after 240 characters, the
#: last concepts of a brief were never explained.
_FOCUS_CHARS = 1_200

#: What a reader reads in a row. Its length is the length of the chapter.
PROSE_BLOCKS = {BlockType.SECTION, BlockType.TEXT}
#: The share of a block of prose for which the plan names no length.
_USUAL_TARGET = {BlockType.SECTION: 1700, BlockType.TEXT: 300}
#: A piece of prose shorter than this is no block of its own.
SHORTEST_BLOCK = 200


# ─────────────────────────────────────────────────────────────────────────────
# Static templates (v2). Each entry is (BlockType, params overrides). SECTION
# blocks carry the long-form chapter content; supporting blocks may declare a
# ``transition_in`` so the compiler attaches a short ``bridge_text`` paragraph
# onto that block's payload.
# ─────────────────────────────────────────────────────────────────────────────


_PHASE1_TYPES = {
    BlockType.TEXT,
    BlockType.CALLOUT,
    BlockType.QUIZ,
    BlockType.SECTION,
    BlockType.FIGURE,
    BlockType.INTERACTIVE,
    BlockType.CODE,
    BlockType.FLASH_CARDS,
    BlockType.TIMELINE,
    BlockType.ANIMATION,
}


_TEMPLATES_V2: dict[ContentType, list[tuple[BlockType, dict[str, Any]]]] = {
    ContentType.THEORY: [
        (BlockType.SECTION, {"role": "introduction", "target_words": 1200}),
        (
            BlockType.FIGURE,
            {"variant": "diagram", "transition_in": "Visualising the core structure"},
        ),
        (BlockType.SECTION, {"role": "deep_dive", "target_words": 1600}),
        (BlockType.CALLOUT, {"variant": "key_idea", "transition_in": "A key idea to remember"}),
        (
            BlockType.CODE,
            {
                "language": "python",
                "intent": "example",
                "transition_in": "A concrete example in code",
            },
        ),
        (BlockType.SECTION, {"role": "synthesis", "target_words": 800}),
        (BlockType.QUIZ, {"num_questions": 3, "transition_in": "Check your understanding"}),
        (BlockType.FLASH_CARDS, {"count": 5, "transition_in": "Quick mental hooks"}),
    ],
    ContentType.DERIVATION: [
        (BlockType.SECTION, {"role": "setup", "target_words": 1400}),
        (
            BlockType.ANIMATION,
            {"focus": "core derivation", "transition_in": "Step through the derivation visually"},
        ),
        (BlockType.SECTION, {"role": "formal_proof", "target_words": 1200}),
        (
            BlockType.CODE,
            {
                "language": "python",
                "intent": "verify",
                "transition_in": "Verify the result numerically",
            },
        ),
        (
            BlockType.CALLOUT,
            {"variant": "insight", "transition_in": "What this result really means"},
        ),
        (BlockType.SECTION, {"role": "interpretation", "target_words": 1000}),
        (BlockType.QUIZ, {"num_questions": 2, "transition_in": "Test your derivation skills"}),
    ],
    ContentType.HISTORY: [
        (BlockType.SECTION, {"role": "context", "target_words": 1200}),
        (BlockType.TIMELINE, {"transition_in": "The key milestones"}),
        (BlockType.SECTION, {"role": "narrative", "target_words": 1500}),
        (BlockType.FIGURE, {"variant": "illustration", "transition_in": "A period illustration"}),
        (BlockType.CALLOUT, {"variant": "connection", "transition_in": "Why this matters today"}),
        (BlockType.SECTION, {"role": "analysis", "target_words": 1000}),
        (BlockType.QUIZ, {"num_questions": 2, "transition_in": "Quick recap quiz"}),
    ],
    ContentType.PRACTICE: [
        (BlockType.SECTION, {"role": "brief", "target_words": 1000}),
        (BlockType.QUIZ, {"num_questions": 3, "difficulty": "easy", "transition_in": "Warm up"}),
        (
            BlockType.CODE,
            {"language": "python", "intent": "scaffold", "transition_in": "Try it yourself"},
        ),
        (BlockType.SECTION, {"role": "walkthrough", "target_words": 1200}),
        (
            BlockType.INTERACTIVE,
            {"interaction": "guided exercise", "transition_in": "Practise interactively"},
        ),
        (
            BlockType.QUIZ,
            {"num_questions": 3, "difficulty": "hard", "transition_in": "Now push further"},
        ),
        (
            BlockType.CALLOUT,
            {"variant": "common_pitfall", "transition_in": "Watch out for these traps"},
        ),
    ],
    ContentType.CONCEPT: [
        (BlockType.SECTION, {"role": "definition", "target_words": 1400}),
        (BlockType.FIGURE, {"variant": "mindmap", "transition_in": "Map the related concepts"}),
        (BlockType.SECTION, {"role": "examples", "target_words": 1200}),
        (BlockType.FLASH_CARDS, {"count": 5, "transition_in": "Hooks for recall"}),
        (BlockType.CALLOUT, {"variant": "common_pitfall", "transition_in": "Watch out for these"}),
        (BlockType.FIGURE, {"variant": "comparison", "transition_in": "Side-by-side comparison"}),
        (BlockType.QUIZ, {"num_questions": 3, "transition_in": "Self-check"}),
    ],
}


def runnable_block(
    block_type: BlockType, params: dict[str, Any] | None = None
) -> tuple[BlockType, dict[str, Any]]:
    """The block this build can generate in place of *block_type*.

    DeepSteam (ADR-0034): the installed app has no Manim, so an animation
    becomes an interactive walkthrough of the same focus instead of a block
    that always fails.
    """
    kept = dict(params or {})
    if block_type != BlockType.ANIMATION or manim_available():
        return block_type, kept
    kept.pop("quality", None)
    kept.setdefault("interaction", "walkthrough")
    return BlockType.INTERACTIVE, kept


def _is_allowed(block_type: BlockType, allowed: set[BlockType] | None) -> bool:
    return (
        allowed is None
        or block_type == BlockType.SECTION
        or block_type in allowed
        or runnable_block(block_type)[0] in allowed
    )


# ─────────────────────────────────────────────────────────────────────────────
# Static fallback planner
# ─────────────────────────────────────────────────────────────────────────────


def _build_block(
    block_type: BlockType,
    params: dict[str, Any],
    chapter: Chapter,
    *,
    depth: str | None = None,
    title: str = "",
) -> Block:
    block_type, params = runnable_block(block_type, params)
    transition_in = params.pop("transition_in", "")
    # Every plan — static template or LLM-authored — funnels through here, so
    # this is the single place the reader's brief/standard/deep choice has to
    # be applied. Templates used to hard-code ~3,600 words per chapter for
    # everyone.
    if params.get("target_words"):
        target = whole_number(params["target_words"], 1700, 120, 6000)
        params["target_words"] = max(120, round(target * depth_scale(depth)))
    full_params: dict[str, Any] = {
        "chapter_title": chapter.title,
        "chapter_summary": chapter.summary,
        "objectives": chapter.learning_objectives,
        **params,
    }
    metadata: dict[str, Any] = {}
    if transition_in:
        metadata["transition_in"] = transition_in
    return Block(
        type=block_type,
        status=BlockStatus.PENDING,
        title=title,
        params=full_params,
        metadata=metadata,
    )


def _static_plan(
    chapter: Chapter,
    *,
    phase: int,
    depth: str | None = None,
    allowed: set[BlockType] | None = None,
) -> list[Block]:
    template = _TEMPLATES_V2.get(chapter.content_type) or _TEMPLATES_V2[ContentType.THEORY]
    blocks = [
        _build_block(bt, dict(params), chapter, depth=depth)
        for bt, params in template
        if _is_allowed(bt, allowed)
    ]
    if blocks or allowed is None:
        return blocks
    return [
        _build_block(
            BlockType.SECTION,
            {"role": "core", "target_words": 1700},
            chapter,
            depth=depth,
        )
    ]


# ─────────────────────────────────────────────────────────────────────────────
# What the learner asked for
# ─────────────────────────────────────────────────────────────────────────────


def _as_asked(
    blocks: list[Block], brief: BookBrief, *, wanted: Length | None, runs_on: bool = False
) -> list[Block]:
    """*blocks* in the length that the learner *wanted* for the chapter (ADR 0109).

    The parts share one length. Each of them used to have its own from the template,
    and a chapter of "600 to 800 characters" came out with 3,000.
    """
    if not wanted and not runs_on:
        return blocks
    for block in blocks:
        # The sentences between the blocks are text too, and a story has none.
        block.metadata.pop("transition_in", None)
        if runs_on and not _is_heading_of(brief.request, block):
            block.title = ""
    if wanted:
        blocks = _with_few_texts(blocks, max(1, wanted.goal // SHORTEST_BLOCK))
    prose = [block for block in blocks if block.type in PROSE_BLOCKS]
    whole = sum(_target_of(block) for block in prose)
    for block in prose:
        if runs_on:
            block.params["runs_on"] = True
        if not wanted:
            continue
        share = wanted.share(wanted.goal * _target_of(block) / whole)
        block.params.update(length=share.row, target_words=share.goal)
        if share.goal > longest_in_one_go(brief.language, runs_on=runs_on):
            # Only a section can be written in several parts.
            block.type = BlockType.SECTION
    return blocks


def _is_heading_of(request: str, block: Block) -> bool:
    """Whether the learner wrote the title of *block* as a heading inside the chapter.

    A story gets no other headings. Words of the running text do not count: only a
    line of its own, with or without a number, or words in quotation marks.
    """
    title = block.title.strip()
    if not title or title in str(block.params.get("chapter_title") or ""):
        return False
    words_of_it = re.escape(title)
    line = rf"^\W*(?:\w{{1,5}}[\s.,:、．：)）]+)?{words_of_it}\W*$"
    quoted = rf"[「『“\"《]{words_of_it}[」』”\"》]"
    return re.search(f"{line}|{quoted}", request, re.MULTILINE) is not None


def _target_of(block: Block) -> int:
    return block.params.get("target_words") or _USUAL_TARGET[block.type]


def _with_few_texts(blocks: list[Block], most: int) -> list[Block]:
    """*blocks* with at most *most* pieces of prose. Nothing that was planned gets lost."""
    kept: list[Block] = []
    prose: list[Block] = []
    for block in blocks:
        if block.type not in PROSE_BLOCKS:
            kept.append(block)
        elif len(prose) < most:
            kept.append(block)
            prose.append(block)
        else:
            last = prose[-1]
            both = (last.params.get("focus"), block.params.get("focus"))
            last.params["focus"] = "\n".join(filter(None, both))
            last.params["target_words"] = _target_of(last) + _target_of(block)
    return kept


# ─────────────────────────────────────────────────────────────────────────────
# LLM layer
# ─────────────────────────────────────────────────────────────────────────────


PLANNABLE_BLOCK_TYPES = frozenset(
    {
        BlockType.SECTION,
        BlockType.TEXT,
        BlockType.CALLOUT,
        BlockType.QUIZ,
        BlockType.FLASH_CARDS,
        BlockType.FIGURE,
        BlockType.INTERACTIVE,
        BlockType.ANIMATION,
        BlockType.CODE,
        BlockType.TIMELINE,
    }
)


#: What a chapter may contain unless the reader leaves something out. The templates
#: have no short text, but the model plans one where it fits: without it here, the
#: page offered every kind but that one and what the text was to explain was lost.
PLANNER_DEFAULT_BLOCK_TYPES = frozenset(
    block_type for template in _TEMPLATES_V2.values() for block_type, _params in template
) | {BlockType.TEXT}


_ALLOWED_LLM_TYPES = PLANNABLE_BLOCK_TYPES

#: A section that stands in for a short text.
_SHORT_SECTION_WORDS = 350


def _architect_prompts(language: str, allowed: set[BlockType] | None = None) -> tuple[str, str]:
    """Return (system_prompt, user_template) for the SectionArchitect.

    The catalog block list and design principles live in
    ``deeptutor/book/prompts/{en,zh}/page_planner.yaml`` so they can be
    iterated on without touching python. Kinds that the reader left out are not
    offered: a plan that uses them would lose what it put there.
    """
    bundle = load_book_prompts("page_planner", language)
    catalog = get_book_prompt(bundle, "block_catalog")
    offered = _offered(catalog, allowed)
    if offered != catalog:
        offered += get_book_prompt(bundle, "only_these")
    system_prompt = get_book_prompt(bundle, "architect_system").replace("{block_catalog}", offered)
    user_template = get_book_prompt(bundle, "architect_user")
    return system_prompt, user_template


_CATALOG_ENTRY = re.compile(r"^- \*\*(\w+)\*\*.*\n(?:[ \t]+\S.*\n)*", re.MULTILINE)


def _offered(catalog: str, allowed: set[BlockType] | None) -> str:
    """*catalog* without the kinds of blocks that the reader left out."""
    return _CATALOG_ENTRY.sub(
        lambda entry: entry[0] if _is_allowed(BlockType(entry[1]), allowed) else "", catalog
    )


def _architect_user_prompt(*, chapter: Chapter, language: str, user_template: str) -> str:
    none_label = "(无)" if language == "zh" else "(none)"
    objs = "\n".join(f"- {o}" for o in chapter.learning_objectives) or none_label
    return user_template.format(
        chapter_title=chapter.title,
        chapter_summary=chapter.summary or none_label,
        author_notes=chapter.author_notes or none_label,
        content_type=chapter.content_type.value,
        objectives_block=objs,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Public class
# ─────────────────────────────────────────────────────────────────────────────


class SectionArchitect:
    """Pick block sequence for a chapter / page (LLM-aware, with fallback)."""

    def __init__(self, *, phase: int = 1, llm_enabled: bool = True) -> None:
        """
        Args:
            phase: 1 → only emit text/callout/quiz/section blocks; 2+ → use the
                   full template (includes figure/interactive/animation/etc.).
            llm_enabled: When True, ``plan_blocks_async`` will try the LLM
                   layer first and only fall back on failure. ``plan_blocks``
                   (sync) always uses the static layer.
        """
        self.phase = phase
        self.llm_enabled = llm_enabled

    # ── Sync (legacy) ────────────────────────────────────────────────
    def plan_blocks(
        self,
        chapter: Chapter,
        *,
        depth: str | None = None,
        allowed: set[BlockType] | None = None,
        brief: BookBrief | None = None,
    ) -> list[Block]:
        """Static-template plan. Always succeeds."""
        blocks = _static_plan(chapter, phase=self.phase, depth=depth, allowed=allowed)
        return _as_asked(blocks, brief, wanted=brief.length) if brief else blocks

    # ── Async (LLM-first) ────────────────────────────────────────────
    async def plan_blocks_async(
        self,
        chapter: Chapter,
        *,
        sources: ChapterSources | None = None,
        language: str = "en",
        depth: str | None = None,
        allowed: set[BlockType] | None = None,
        brief: BookBrief | None = None,
    ) -> list[Block]:
        brief = brief or BookBrief(language=language)
        if not self.llm_enabled:
            return self.plan_blocks(chapter, depth=depth, allowed=allowed, brief=brief)

        try:
            system_prompt, user_template = _architect_prompts(language, allowed)
            notes = await noted(sources, room=_NOTES_TOKENS, language=language)
            # ``llm_json`` rather than ``llm_text`` + a parse: it retries once
            # with thinking turned down when the first response is all hidden
            # tokens and no JSON, which is what silently dropped whole chapter
            # plans back to the static planner (#1316).
            payload = await llm_json(
                user_prompt=brief.for_plan()
                + notes
                + _architect_user_prompt(
                    chapter=chapter, language=language, user_template=user_template
                ),
                system_prompt=system_prompt,
                max_tokens=_PLAN_TOKENS,
                temperature=0.6,
                language=language,
                expected_key="blocks",
            )
        except Exception as exc:
            if (failure := model_failure(exc)) and failure.lasting:
                # The chapter cannot be written now either. With the fixed plan it
                # would keep that plan once the reader has paid or changed the key.
                raise
            logger.warning(f"SectionArchitect LLM failed → fallback static: {exc}")
            return self.plan_blocks(chapter, depth=depth, allowed=allowed, brief=brief)

        items = payload.get("blocks")
        if not isinstance(items, list) or not items:
            return self.plan_blocks(chapter, depth=depth, allowed=allowed, brief=brief)

        # This chapter alone may be wanted longer or shorter than the others.
        runs_on = bool(brief.request) and payload.get("runs_on") in (True, "true", "True")
        wanted = brief.length
        if says_a_number(brief.request):
            wanted = Length.read(payload.get("chapter_length")) or wanted

        blocks: list[Block] = []
        for raw_item in items[:12]:
            if not isinstance(raw_item, dict):
                raw_item = {"type": raw_item}
            block_type = _named_block_type(
                first_value(raw_item, ("type", "block_type", "kind", "block"))
            )
            if block_type is None or block_type not in _ALLOWED_LLM_TYPES:
                continue
            params = _safe_dict(raw_item.get("params"))
            if block_type == BlockType.TEXT and not _is_allowed(block_type, allowed):
                # Prose is always welcome, and nothing else explains this part.
                block_type = BlockType.SECTION
                params.setdefault("target_words", _SHORT_SECTION_WORDS)
            if not _is_allowed(block_type, allowed):
                continue

            if transition := passage(raw_item.get("transition_in"), 400):
                params["transition_in"] = transition
            if focus := _whole_focus(raw_item.get("focus"), params.get("focus")):
                params["focus"] = focus
            title = words(first_value(raw_item, ("title", "heading", "标题")), 80)
            blocks.append(_build_block(block_type, params, chapter, depth=depth, title=title))

        if not blocks and allowed is None:
            return self.plan_blocks(chapter, depth=depth, brief=brief)

        # Coverage guarantee: ensure at least one SECTION block, otherwise we
        # silently lose chapter prose. Inject one at the front if missing. A chapter
        # that is to be short, or one running text, may consist of a TEXT alone.
        enough = PROSE_BLOCKS if wanted or runs_on else {BlockType.SECTION}
        if not any(b.type in enough for b in blocks):
            blocks.insert(
                0,
                _build_block(
                    BlockType.SECTION,
                    {"role": "core", "target_words": 1700},
                    chapter,
                    depth=depth,
                ),
            )

        return _as_asked(blocks, brief, wanted=wanted, runs_on=runs_on)


def _whole_focus(focus: Any, highlight: Any) -> str:
    """What a block covers, with what a picture is to bring out if that is said apart."""
    focus, highlight = passage(focus, _FOCUS_CHARS), passage(highlight, _FOCUS_CHARS)
    if not focus or not highlight or highlight in focus:
        return focus or highlight
    return f"{focus}\n{highlight}"


_BLOCK_TYPE_NAMES = {
    "prose": BlockType.SECTION,
    "flashcard": BlockType.FLASH_CARDS,
    "flashcards": BlockType.FLASH_CARDS,
    "flash_card": BlockType.FLASH_CARDS,
    "cards": BlockType.FLASH_CARDS,
    "chart": BlockType.FIGURE,
    "diagram": BlockType.FIGURE,
    "graph": BlockType.FIGURE,
    "image": BlockType.FIGURE,
    "mindmap": BlockType.FIGURE,
    "exercise": BlockType.QUIZ,
    "exercises": BlockType.QUIZ,
    "questions": BlockType.QUIZ,
    "tip": BlockType.CALLOUT,
    "warning": BlockType.CALLOUT,
    "code_example": BlockType.CODE,
    "simulation": BlockType.INTERACTIVE,
}


def _named_block_type(value: Any) -> BlockType | None:
    """The block a plan names, also as "Flash Cards", "flashcards" or "diagram"."""
    name = "_".join(words(value, 40).lower().replace("-", " ").replace("_", " ").split())
    try:
        return BlockType(name)
    except ValueError:
        return _BLOCK_TYPE_NAMES.get(name)


def _safe_dict(value: Any) -> dict[str, Any]:
    return value.copy() if isinstance(value, dict) else {}


# Legacy alias used by existing callers (``compiler.py`` historically imported
# ``PagePlanner``). Calling ``.plan_blocks(chapter)`` keeps the old contract.
class PagePlanner(SectionArchitect):
    """Backward-compatible alias for :class:`SectionArchitect`."""

    def __init__(self, *, phase: int = 1) -> None:
        super().__init__(phase=phase, llm_enabled=False)


__all__ = [
    "PLANNABLE_BLOCK_TYPES",
    "PLANNER_DEFAULT_BLOCK_TYPES",
    "PagePlanner",
    "SectionArchitect",
    "runnable_block",
]
